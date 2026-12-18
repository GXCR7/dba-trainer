# -*- coding: utf-8 -*-
"""AI 诊断顾问 RAG 服务（阶段3）

职责：
    1) 知识文档切分入库（knowledge_docs / knowledge_chunks）
    2) Top-K 片段检索（BM25，纯标准库实现，无需向量库与外部依赖）
    3) Prompt 拼装 + 大模型调用（httpx，OpenAI 兼容协议）
    4) 未配置 API Key 时降级为关键词匹配抽取式回答
    5) 依据工单 + 检索结果生成可回填「优化决策工坊」的建议参数

说明：阶段2已约定不引入 SQLAlchemy / ChromaDB，本模块只依赖 sqlite3 + 标准库 + httpx。
"""

import datetime
import json
import math
import os
import re
import time
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

import config
import db

# ---------------------------------------------------------------- 常量

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_SENT_RE = re.compile(r"(?<=[。！？；!?;])")

# 极简停用词（仅用于过滤无区分度的中文 token）
# 文档自我描述句（"本文用于指导…"），对回答无信息量，抽取式回答中过滤
_META_SENT_RE = re.compile(r"^(本文|本手册|本指南|本案例集|本章|本节).{0,20}(用于|来自|整理|介绍|汇总)")

_STOP_WORDS = {
    "的", "了", "是", "在", "和", "与", "及", "或", "我", "你", "他", "她", "它",
    "吗", "呢", "吧", "啊", "呀", "这", "那", "有", "没", "不", "就", "都", "也",
    "要", "会", "能", "可以", "请", "帮", "一下", "怎么", "如何", "为什么", "什么",
    "哪些", "应该", "需要", "一个", "这个", "那个", "以及", "但是", "因为", "所以",
}

# 检索最低相关度门槛：低于该分数视为知识库无相关内容，拒绝编造
MIN_SCORE = 1.2

# 模式
MODE_LLM = "llm"
MODE_KEYWORD = "keyword"

MODE_LABEL = {
    MODE_LLM: "大模型生成",
    MODE_KEYWORD: "关键词匹配（降级）",
}


# ---------------------------------------------------------------- 1. 文档切分

def _read_text(path: str) -> str:
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        return f.read()


def _doc_title(text: str, fallback: str) -> str:
    for line in text.splitlines():
        m = _HEADING_RE.match(line)
        if m:
            return m.group(2).strip()
    return os.path.splitext(fallback)[0]


def parse_sections(text: str) -> List[Tuple[str, str]]:
    """按 Markdown 标题切分为 [(小节标题, 正文)]。"""
    sections: List[Tuple[str, str]] = []
    title = ""
    buf: List[str] = []
    for line in text.splitlines():
        m = _HEADING_RE.match(line)
        if m:
            if buf:
                sections.append((title, "\n".join(buf).strip()))
                buf = []
            title = m.group(2).strip()
        else:
            buf.append(line)
    if buf:
        sections.append((title, "\n".join(buf).strip()))
    return [(t, c) for t, c in sections if c]


def _split_long_paragraph(paragraph: str, size: int) -> List[str]:
    """超长段落按句切分，保证单片不超过 size 太多。"""
    sents = [s for s in _SENT_RE.split(paragraph) if s and s.strip()]
    parts: List[str] = []
    cur = ""
    for s in sents:
        if cur and len(cur) + len(s) > size:
            parts.append(cur.strip())
            cur = s
        else:
            cur += s
    if cur.strip():
        parts.append(cur.strip())
    return parts


def split_section(content: str, size: int, min_size: int, overlap: int) -> List[str]:
    """把一个小节切为 300-500 字左右的片段，片段间保留 overlap 字重叠以维持上下文。"""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", content) if p.strip()]
    units: List[str] = []
    for p in paragraphs:
        if len(p) > size * 1.5:
            units.extend(_split_long_paragraph(p, size))
        else:
            units.append(p)

    chunks: List[str] = []
    cur = ""
    for u in units:
        if not cur:
            cur = u
        elif len(cur) + len(u) + 1 <= size:
            cur = cur + "\n" + u
        else:
            chunks.append(cur)
            tail = cur[-overlap:] if overlap and len(cur) > overlap else ""
            cur = (tail + "\n" + u) if tail else u
    if cur.strip():
        chunks.append(cur)

    # 过短片段向前合并，避免出现一句话的碎块
    merged: List[str] = []
    for c in chunks:
        if merged and len(c) < min_size and len(merged[-1]) + len(c) <= int(size * 1.6):
            merged[-1] = merged[-1] + "\n" + c
        else:
            merged.append(c)

    # 首块若过短（如文档首句导语），并入后一块，避免碎片片段拉低检索精度
    if len(merged) > 1 and len(merged[0]) < min_size:
        merged[1] = merged[0] + "\n" + merged[1]
        merged.pop(0)
    return merged


def build_index(force: bool = True) -> Dict[str, Any]:
    """扫描 data/knowledge 下的文档，切分并写入 knowledge_docs / knowledge_chunks。"""
    if not os.path.isdir(config.KNOWLEDGE_DIR):
        return {"ok": False, "message": "知识目录不存在：%s" % config.KNOWLEDGE_DIR,
                "doc_count": 0, "chunk_count": 0, "docs": []}

    files = sorted(f for f in os.listdir(config.KNOWLEDGE_DIR)
                   if f.lower().endswith((".md", ".txt")))
    if not files:
        return {"ok": False, "message": "知识目录下没有可入库的 .md / .txt 文档",
                "doc_count": 0, "chunk_count": 0, "docs": []}

    now = time.strftime("%Y-%m-%d %H:%M:%S")
    doc_infos: List[Dict[str, Any]] = []
    total_chunks = 0

    with db.get_conn() as conn:
        if force:
            db.execute(conn, "DELETE FROM knowledge_chunks")
            db.execute(conn, "DELETE FROM knowledge_docs")

        for fn in files:
            path = os.path.join(config.KNOWLEDGE_DIR, fn)
            text = _read_text(path)
            title = _doc_title(text, fn)
            cur = db.execute(
                conn,
                "INSERT INTO knowledge_docs (title, source_path, doc_type, chunk_count, indexed_at, created_at)"
                " VALUES (?, ?, ?, 0, ?, ?)",
                (title, path, "md", now, now),
            )
            doc_id = cur.lastrowid

            idx = 0
            for sec_title, sec_content in parse_sections(text):
                for chunk in split_section(
                    sec_content, config.CHUNK_SIZE, config.CHUNK_MIN_SIZE, config.CHUNK_OVERLAP
                ):
                    # 纯文档前言片段（"本文用于…"）对检索无贡献，不入库
                    if len(chunk) < 100 and _META_SENT_RE.match(chunk.strip()):
                        continue
                    db.execute(
                        conn,
                        "INSERT INTO knowledge_chunks (doc_id, chunk_index, content, char_len,"
                        " section_title, vector_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (doc_id, idx, chunk, len(chunk), sec_title, "kw-%d-%d" % (doc_id, idx), now),
                    )
                    idx += 1

            db.execute(conn, "UPDATE knowledge_docs SET chunk_count = ? WHERE id = ?", (idx, doc_id))
            total_chunks += idx
            doc_infos.append({
                "doc_id": doc_id,
                "title": title,
                "file": fn,
                "chunk_count": idx,
            })

    return {
        "ok": True,
        "message": "知识库已重建：%d 篇文档 / %d 个片段" % (len(doc_infos), total_chunks),
        "doc_count": len(doc_infos),
        "chunk_count": total_chunks,
        "chunk_size": config.CHUNK_SIZE,
        "overlap": config.CHUNK_OVERLAP,
        "docs": doc_infos,
        "indexed_at": now,
    }


def ensure_index() -> Dict[str, Any]:
    """表为空时自动建索引，保证首次提问即可检索。"""
    with db.get_conn() as conn:
        row = db.query_one(conn, "SELECT COUNT(*) AS c FROM knowledge_chunks")
    if not row or not row.get("c"):
        return build_index(force=True)
    return {"ok": True, "message": "索引已存在，跳过重建"}


# ---------------------------------------------------------------- 2. 检索（BM25）

def tokenize(text: str) -> List[str]:
    """中英混合分词：英文/数字按词，中文按二元与三元字组。"""
    text = (text or "").lower()
    tokens: List[str] = []
    tokens.extend(re.findall(r"[a-z_][a-z0-9_.]{1,40}", text))
    tokens.extend(re.findall(r"\d{2,}", text))
    for seg in re.findall(r"[\u4e00-\u9fff]+", text):
        n = len(seg)
        if n == 1:
            tokens.append(seg)
            continue
        for i in range(n - 1):
            tokens.append(seg[i:i + 2])
        for i in range(n - 2):
            tokens.append(seg[i:i + 3])
    return [t for t in tokens if t and t not in _STOP_WORDS]


def _load_chunks() -> List[Dict[str, Any]]:
    with db.get_conn() as conn:
        rows = db.query_all(
            conn,
            "SELECT c.id AS chunk_id, c.doc_id, c.chunk_index, c.content, c.char_len,"
            " c.section_title, d.title AS doc_title, d.source_path"
            " FROM knowledge_chunks c JOIN knowledge_docs d ON d.id = c.doc_id"
            " ORDER BY c.doc_id, c.chunk_index",
        )
    return rows or []


def search(question: str, top_k: Optional[int] = None) -> List[Dict[str, Any]]:
    """BM25 检索 Top-K 片段；标题命中有额外加权，并叠加原句片段命中加成。"""
    top_k = int(top_k or config.TOP_K)
    q_tokens = list(dict.fromkeys(tokenize(question)))
    if not q_tokens:
        return []

    rows = _load_chunks()
    if not rows:
        return []

    n_docs = len(rows)
    df: Counter = Counter()
    body_tf: List[Counter] = []
    title_tf: List[Counter] = []
    body_len: List[int] = []

    for r in rows:
        bt = tokenize(r.get("content") or "")
        tt = tokenize("%s %s" % (r.get("doc_title") or "", r.get("section_title") or ""))
        btf, ttf = Counter(bt), Counter(tt)
        body_tf.append(btf)
        title_tf.append(ttf)
        body_len.append(max(len(bt), 1))
        for t in set(btf) | set(ttf):
            df[t] += 1

    avgdl = sum(body_len) / float(n_docs) if n_docs else 1.0
    k1, b = 1.5, 0.75

    # 问题中连续中文片段（3-6 字，去标点）用于短语命中加成
    plain_q = re.sub(r"[^\u4e00-\u9fff a-z0-9]", " ", (question or "").lower())
    phrases = set()
    for seg in re.findall(r"[\u4e00-\u9fff a-z0-9]+", plain_q):
        for n in (6, 5, 4, 3):
            if len(seg) >= n:
                phrases.add(seg[:n])
    phrases = {p for p in phrases if len(p) >= 3}

    scored: List[Tuple[float, Dict[str, Any]]] = []
    for i, r in enumerate(rows):
        score = 0.0
        for t in q_tokens:
            idf = math.log(1 + (n_docs - df.get(t, 0) + 0.5) / (df.get(t, 0) + 0.5))
            tf = body_tf[i].get(t, 0)
            if tf:
                score += idf * (tf * (k1 + 1)) / (tf + k1 * (1 - b + b * body_len[i] / avgdl))
            tf2 = title_tf[i].get(t, 0)
            if tf2:
                score += 0.9 * idf * (tf2 * (k1 + 1)) / (tf2 + k1)
        if score <= 0:
            continue
        content = r.get("content") or ""
        for p in phrases:
            if p in content:
                score += 1.5
                break
        # 极短片段（如只有一句导语）信息量低，轻微降权避免挤占 Top-K
        if len(content) < 100:
            score *= 0.8
        # 文档前言类片段对具体问题帮助有限，降权
        if _META_SENT_RE.match(content.strip()):
            score *= 0.6
        scored.append((score, r))

    if not scored:
        return []

    scored.sort(key=lambda x: -x[0])
    top = scored[:top_k]
    best = top[0][0] or 1.0
    hits: List[Dict[str, Any]] = []
    for no, (score, r) in enumerate(top, start=1):
        hits.append({
            "no": no,
            "chunk_id": r.get("chunk_id"),
            "doc_id": r.get("doc_id"),
            "doc_title": r.get("doc_title"),
            "section_title": r.get("section_title"),
            "chunk_index": r.get("chunk_index"),
            "char_len": r.get("char_len"),
            "content": r.get("content"),
            "score": round(score, 2),
            "score_norm": round(score / best, 3),
        })
    return hits


# ---------------------------------------------------------------- 3. 工单上下文

def load_order_context(order_id: Optional[int]) -> Optional[Dict[str, Any]]:
    """取工单与 EXPLAIN 摘要，用于把问题绑定到具体慢查询。"""
    if not order_id:
        return None
    with db.get_conn() as conn:
        order = db.query_one(
            conn,
            "SELECT id, order_no, title, scene_desc, sql_text, affected_users, cost_ms,"
            " db_version, status, created_at FROM work_orders WHERE id = ?",
            (int(order_id),),
        )
        if not order:
            return None
        plans = db.query_all(
            conn,
            "SELECT table_name, type, possible_keys, key_used, rows_examined, filtered, extra"
            " FROM explain_results WHERE order_id = ? ORDER BY row_seq",
            (int(order_id),),
        )
    order["status_label"] = config.STATUS_LABEL.get(order.get("status"), order.get("status"))
    return {
        "order": order,
        "plans": plans or [],
        "full_scan_tables": [p.get("table_name") for p in (plans or [])
                             if str(p.get("type") or "").upper() == "ALL"],
    }


def _context_text(ctx: Optional[Dict[str, Any]]) -> str:
    """把工单上下文压成一段可拼进 Prompt 的文本。"""
    if not ctx:
        return ""
    o = ctx["order"]
    lines = [
        "工单编号：%s" % o.get("order_no"),
        "工单标题：%s" % o.get("title"),
        "慢 SQL：%s" % (o.get("sql_text") or "").strip(),
        "影响用户数：%s，平均耗时：%sms" % (o.get("affected_users"), o.get("cost_ms")),
    ]
    plans = ctx.get("plans") or []
    if plans:
        parts = []
        for p in plans[:4]:
            parts.append("表 %s(type=%s, key=%s, rows=%s, extra=%s)" % (
                p.get("table_name"), p.get("type"), p.get("key_used"),
                p.get("rows_examined"), p.get("extra")))
        lines.append("执行计划：" + "；".join(parts))
    return "\n".join(lines)


# ---------------------------------------------------------------- 4. 回答生成

def llm_mode() -> str:
    return MODE_LLM if (config.LLM_API_KEY and config.LLM_MODEL) else MODE_KEYWORD


def _format_chunks(hits: List[Dict[str, Any]]) -> str:
    blocks = []
    for h in hits:
        blocks.append("[%d] 《%s》· %s\n%s" % (
            h["no"], h["doc_title"], h["section_title"] or "正文", h["content"]))
    return "\n\n".join(blocks)


def build_prompt(question: str, hits: List[Dict[str, Any]], ctx: Optional[Dict[str, Any]]) -> List[Dict[str, str]]:
    system = (
        "你是云集商城的资深 DBA 顾问。回答必须严格基于给定的知识片段，禁止使用片段之外的知识，"
        "禁止编造数字、索引名或执行计划。要求：先用一到两句话给出结论，再分点说明，"
        "每条结论后用片段编号标注来源，例如 [1]；如果片段不足以回答，明确说明"
        "「知识库暂无相关内容」并建议查阅方向。全文不超过 400 字，使用简体中文。"
    )
    user_parts = ["【知识片段】", _format_chunks(hits)]
    ctx_text = _context_text(ctx)
    if ctx_text:
        user_parts += ["", "【当前工单背景（仅作上下文，不作为知识来源）】", ctx_text]
    user_parts += ["", "【DBA 的问题】", question]
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": "\n".join(user_parts)},
    ]


def _call_llm(messages: List[Dict[str, str]]) -> Tuple[Optional[str], Optional[str]]:
    """调用 OpenAI 兼容接口；未配置或失败返回 (None, 原因)。"""
    if not (config.LLM_API_KEY and config.LLM_MODEL):
        return None, "未配置 LLM_API_KEY / LLM_MODEL，已降级为关键词匹配"
    try:
        import httpx

        url = (config.LLM_BASE_URL or "https://api.siliconflow.cn/v1").rstrip("/") + "/chat/completions"
        payload = {
            "model": config.LLM_MODEL,
            "messages": messages,
            "temperature": 0.2,
            "max_tokens": 900,
            "stream": False,
        }
        headers = {"Authorization": "Bearer %s" % config.LLM_API_KEY,
                   "Content-Type": "application/json"}
        with httpx.Client(timeout=config.LLM_TIMEOUT) as client:
            resp = client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()
        content = (data.get("choices") or [{}])[0].get("message", {}).get("content", "")
        content = (content or "").strip()
        if not content:
            return None, "大模型返回空内容，已降级为关键词匹配"
        return content, None
    except Exception as exc:  # 网络、鉴权、超时统一降级
        return None, "大模型调用失败（%s），已降级为关键词匹配" % type(exc).__name__


_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_SQL_LEAD_RE = re.compile(r"^\s*(SELECT|UPDATE|DELETE|INSERT|REPLACE|ORDER\s+BY|GROUP\s+BY|WHERE|FROM|JOIN|LIMIT|AND|OR|SET)\b", re.I)


def _is_prose(sent: str) -> bool:
    """判断句子是否为可读的说明性文字，排除纯 SQL 语句与代码残句。"""
    if not sent or not _CJK_RE.search(sent):
        return False
    if _SQL_LEAD_RE.match(sent):
        return False
    return True


def _key_sentences(question: str, content: str, limit: int = 2, min_hit: int = 1) -> List[str]:
    """从片段中抽取与问题最相关的句子（抽取式降级回答的原子单位）。"""
    q_tokens = set(tokenize(question))
    if not q_tokens:
        return []
    sents = [s.strip() for s in _SENT_RE.split(content or "")
             if len(s.strip()) >= 14 and not _META_SENT_RE.match(s.strip()) and _is_prose(s.strip())]
    scored: List[Tuple[float, str]] = []
    for s in sents:
        st = set(tokenize(s))
        if not st:
            continue
        hit = len(q_tokens & st)
        if hit < min_hit:
            continue
        scored.append((hit / math.sqrt(len(st)), s))
    if not scored and min_hit > 1:
        return _key_sentences(question, content, limit=limit, min_hit=1)
    scored.sort(key=lambda x: -x[0])
    return [s for _, s in scored[:limit]]


def keyword_answer(question: str, hits: List[Dict[str, Any]], ctx: Optional[Dict[str, Any]]) -> str:
    """无大模型时的抽取式回答：只拼接片段原文句子，保证不编造。"""
    lines: List[str] = []
    body_points: List[str] = []
    q_len = len(set(tokenize(question)))
    min_hit = 2 if q_len >= 4 else 1

    def _first_sentence(content: str) -> str:
        """取片段首个有效句子，跳过文档自我描述句。"""
        for cand in _SENT_RE.split(content or ""):
            cand = cand.strip()
            if len(cand) >= 14 and not _META_SENT_RE.match(cand) and _is_prose(cand):
                return cand
        return ""

    def _emit(sent: str, h: Dict[str, Any]) -> None:
        body_points.append("%s（[%d]《%s》· %s）" % (
            sent, h["no"], h["doc_title"], h["section_title"] or "正文"))

    top_score = hits[0].get("score") or 0.0
    cut = max(top_score * 0.6, MIN_SCORE)
    usable = [h for h in hits if (h.get("score") or 0.0) >= cut]
    if not usable:
        usable = hits[:1]

    for pos, h in enumerate(usable):
        # Top-1 片段允许 2 句，其余只取 1 句，避免答非所问的句子堆积
        limit = 2 if pos == 0 else 1
        picked = _key_sentences(question, h.get("content") or "", limit=limit, min_hit=min_hit)
        if not picked:
            only = _first_sentence(h.get("content") or "")
            picked = [only] if only else []
        for sent in picked:
            _emit(sent, h)

    # 要点不足 3 条时放宽门槛补齐，保证回答有可用信息
    if len(body_points) < 3:
        for h in usable:
            if len(body_points) >= 3:
                break
            for sent in _key_sentences(question, h.get("content") or "", limit=1, min_hit=1):
                if any(sent[:20] in b for b in body_points):
                    continue
                _emit(sent, h)
                break

    if not body_points:
        return "知识库中未检索到与问题相关的片段，建议换用更具体的术语（如索引名、字段名、EXPLAIN 字段）再问一次。"

    lines.append("根据知识库中命中的 %d 个片段，与「%s」相关的要点如下（抽取自片段原文）：" % (len(usable), question))
    if len(usable) < len(hits):
        lines.append("（另有 %d 个片段相关度较低，未纳入要点，可查看下方引用片段）" % (len(hits) - len(usable)))
    lines.append("")
    for i, p in enumerate(body_points[:4], start=1):
        lines.append("%d. %s" % (i, p))
    lines.append("")

    if ctx:
        o = ctx["order"]
        tables = ctx.get("full_scan_tables") or []
        sql_head = (o.get("sql_text") or "").strip().upper()
        is_write = sql_head.startswith(("UPDATE", "DELETE", "INSERT", "REPLACE"))
        tail = "工单 %s 是%s语句" % (o.get("order_no"), "写入/更新" if is_write else "查询")
        if tables:
            tail += "，执行计划中 %s 为全表扫描（type=ALL）" % "、".join(tables)
        if is_write:
            tail += "。重点不是加索引，而是缩小单次影响行数：按主键或时间范围分批提交，控制每批事务大小，避开业务高峰。"
        else:
            tail += "。可按上述片段逐项核对索引与 SQL 写法，先确认执行计划再改索引。"
        lines.append("结合工单：" + tail)
    else:
        lines.append("以上要点均引自知识库片段；如需结合具体工单的执行计划，可在上方关联工单后再提问。")
    return "\n".join(lines)


def generate_answer(question: str, hits: List[Dict[str, Any]], ctx: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """优先大模型生成，未配置或失败时降级为关键词抽取。"""
    if not hits:
        return {
            "answer": "知识库暂无相关内容。当前知识库只覆盖慢查询相关的索引、执行计划、改写与案例资料，"
                      "请补充具体字段名、SQL 片段或 EXPLAIN 字段后再提问。",
            "mode": MODE_KEYWORD,
            "mode_label": MODE_LABEL[MODE_KEYWORD],
            "llm_error": None,
            "fallback": False,
        }

    if llm_mode() == MODE_LLM:
        text, err = _call_llm(build_prompt(question, hits, ctx))
        if text:
            return {"answer": text, "mode": MODE_LLM, "mode_label": MODE_LABEL[MODE_LLM],
                    "llm_error": None, "fallback": False}
        return {"answer": keyword_answer(question, hits, ctx), "mode": MODE_KEYWORD,
                "mode_label": MODE_LABEL[MODE_KEYWORD], "llm_error": err, "fallback": True}

    return {"answer": keyword_answer(question, hits, ctx), "mode": MODE_KEYWORD,
            "mode_label": MODE_LABEL[MODE_KEYWORD],
            "llm_error": "未配置 LLM_API_KEY / LLM_MODEL，已降级为关键词匹配",
            "fallback": False}


# ---------------------------------------------------------------- 5. 建议回填工坊

_COMPARE_RE = re.compile(
    r"([a-z_][a-z0-9_]*)\s*(=|>=|<=|>|<|\bin\b|\blike\b|\bbetween\b)", re.I)
_FUNC_WRAP_RE = re.compile(
    r"(date|year|month|day|substr|substring|ifnull|coalesce|concat|upper|lower|cast)\s*\(\s*([a-z_][a-z0-9_]*)\s*\)", re.I)


def _norm_index_type(cols) -> str:
    """把索引列数映射为前端选项：单列 normal、多列 composite。"""
    n = len(list(cols or []))
    return "composite" if n > 1 else "normal"


def _sql_brief(sql: str) -> Dict[str, Any]:
    """粗解析 SQL：表名、等值列、范围列、排序列、深分页、函数包裹、前导模糊。"""
    low = (sql or "").lower()
    tables = re.findall(r"(?:from|join|update|into)\s+([a-z_][a-z0-9_]*)", low)

    where = ""
    m = re.search(r"\bwhere\b(.*?)(?:\border\s+by\b|\bgroup\s+by\b|\blimit\b|$)", low, re.S)
    if m:
        where = m.group(1)

    eq_cols: List[str] = []
    range_cols: List[str] = []
    for col, op in _COMPARE_RE.findall(where):
        op = op.lower()
        if op == "=":
            if col not in eq_cols:
                eq_cols.append(col)
        else:
            if col not in range_cols:
                range_cols.append(col)

    order_cols: List[str] = []
    m = re.search(r"\border\s+by\s+([a-z0-9_,\s\.]+?)(?:\blimit\b|$)", low)
    if m:
        for piece in m.group(1).split(","):
            col = piece.strip().split()[0].strip() if piece.strip() else ""
            col = col.split(".")[-1]
            if col and col not in order_cols:
                order_cols.append(col)

    deep_page = bool(re.search(r"\blimit\s+(\d{4,})\s*,", low))
    limit_only = bool(re.search(r"\blimit\s+\d+", low))
    func_wrap = [g[1] for g in _FUNC_WRAP_RE.findall(sql or "")]
    leading_like = bool(re.search(r"like\s+'%", low))
    select_star = bool(re.search(r"select\s+\*", low))
    is_write = low.strip().startswith(("update", "delete"))
    no_where = not where.strip()

    return {
        "tables": tables,
        "eq_cols": eq_cols,
        "range_cols": range_cols,
        "order_cols": order_cols,
        "deep_page": deep_page,
        "limit_only": limit_only,
        "func_wrap": func_wrap,
        "leading_like": leading_like,
        "select_star": select_star,
        "is_write": is_write,
        "no_where": no_where,
        "where_text": where.strip(),
    }


def _rewrite_sql(sql: str, brief: Dict[str, Any]) -> str:
    """能确定语义安全时给出改写后的 SQL，否则返回空串（不硬凑）。"""
    if not sql:
        return ""
    out = sql
    changed = False

    # 1) 函数包裹索引列 -> 区间条件
    m = re.search(
        r"(date|year|month|day)\s*\(\s*([a-z_][a-z0-9_]*)\s*\)\s*=\s*'(\d{4}-\d{2}-\d{2})'",
        out, re.I)
    if m:
        col, day = m.group(2), m.group(3)
        try:
            d = datetime.datetime.strptime(day, "%Y-%m-%d").date()
            nxt = (d + datetime.timedelta(days=1)).isoformat()
            out = re.sub(
                r"(date|year|month|day)\s*\(\s*%s\s*\)\s*=\s*'%s'" % (col, day),
                "%s >= '%s' AND %s < '%s'" % (col, day, col, nxt),
                out, flags=re.I)
            changed = True
        except ValueError:
            pass

    # 2) varchar 列与数字比较的隐式转换 -> 补引号
    if not changed:
        for col in ("phone", "order_no", "id_card", "sku_code"):
            m = re.search(r"\b%s\s*=\s*(\d{6,})\b" % col, out, re.I)
            if m:
                out = re.sub(r"\b%s\s*=\s*(\d{6,})\b" % col,
                             "%s = '%s'" % (col, m.group(1)), out, flags=re.I)
                changed = True
                break

    # 3) 深分页 -> 延迟关联（仅 SELECT ... LIMIT big, n 形态）
    if not changed and brief.get("deep_page"):
        m = re.search(r"limit\s+(\d+)\s*,\s*(\d+)", out, re.I)
        if m:
            offset, size = m.group(1), m.group(2)
            core = re.sub(r"\s*limit\s+\d+\s*,\s*\d+\s*$", "", out, flags=re.I).strip().rstrip(";")
            table = brief["tables"][0] if brief.get("tables") else ""
            if table and re.search(r"\bfrom\s+%s\b" % table, core, re.I):
                out = ("%s\n-- 延迟关联：先只在二级索引上翻页取主键，再回表取整行\n"
                       "SELECT t.* FROM %s t JOIN (SELECT id FROM %s %s LIMIT %s, %s) p ON t.id = p.id;"
                       % (core + ";", table, table,
                          ("WHERE " + brief["where_text"]) if brief.get("where_text") else "",
                          offset, size))
                changed = True

    # 4) 前导模糊检索 -> 前缀匹配（不改变业务含义时）
    if not changed and brief.get("leading_like"):
        m = re.search(r"like\s+'%([^%']+)%'", out, re.I)
        if m:
            out = re.sub(r"like\s+'%[^%']+%'", "like '%s%%'" % m.group(1), out, flags=re.I)
            changed = True

    return out if changed else ""


def infer_fill(question: str, hits: List[Dict[str, Any]],
               ctx: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """依据工单执行计划 + 检索片段，生成可回填决策工坊的干预参数。"""
    order = (ctx or {}).get("order") or {}
    sql = (order.get("sql_text") or "").strip()
    brief = _sql_brief(sql)
    plans = (ctx or {}).get("plans") or []

    full_scan_tables = [p.get("table_name") for p in plans
                        if str(p.get("type") or "").upper() == "ALL"]
    filesort = any("filesort" in str(p.get("extra") or "").lower() for p in plans)
    temporary = any("temporary" in str(p.get("extra") or "").lower() for p in plans)
    big_rows = any((p.get("rows_examined") or 0) >= 100000 for p in plans)

    main_table = (full_scan_tables[0] if full_scan_tables
                  else (brief["tables"][0] if brief["tables"] else "orders"))

    # 索引列顺序：等值列 -> 排序列 -> 范围列。
    # 等值列在前保证最左前缀可定位；排序列紧随其后可让 ORDER BY 复用索引顺序；
    # 范围列只能放最后，否则其后的列无法用于定位（最左前缀被范围截断）。
    index_cols: List[str] = []
    if brief["eq_cols"]:
        for col in brief["eq_cols"]:
            if col not in index_cols and col != "id":
                index_cols.append(col)
        for col in brief["order_cols"]:
            if col not in index_cols and col != "id":
                index_cols.append(col)
    elif brief["order_cols"]:
        # 无等值条件时只能让排序利用索引，范围列不再追加
        for col in brief["order_cols"]:
            if col not in index_cols and col != "id":
                index_cols.append(col)
    else:
        for col in brief["range_cols"]:
            if col not in index_cols and col != "id":
                index_cols.append(col)
    index_cols = [c for c in index_cols if c][:4]

    index_type = _norm_index_type(index_cols)

    codes: List[str] = []
    params: Dict[str, Any] = {}
    notes: List[str] = []

    # 写入语句若只有范围条件（如 created_at < '2025-01-01' 覆盖大部分数据），
    # 加索引收益低且拖慢写入，此场景只做分批，不建索引。
    if brief["is_write"] and not brief["eq_cols"]:
        index_cols = []

    if index_cols:
        codes.append("add_index")
        params["add_index"] = {
            "table": main_table,
            "index_columns": index_cols,
            "index_type": index_type,
        }
        if brief["eq_cols"] and brief["order_cols"]:
            why = "等值列在前、排序列在后，既满足最左前缀又能让 ORDER BY 复用索引顺序"
        elif brief["eq_cols"]:
            why = "等值列全部放在最前面，命中片段 [1] 的最左前缀规则"
        elif brief["order_cols"]:
            why = "无等值条件，只能让排序列走索引以避免 filesort"
        else:
            why = "范围列放在索引末尾，范围之后不再跟列，避免最左前缀被范围截断"
        notes.append("为 %s 建索引 (%s)：%s。" % (main_table, ", ".join(index_cols), why))

    new_sql = _rewrite_sql(sql, brief)
    if new_sql:
        codes.append("rewrite_sql")
        params["rewrite_sql"] = {"new_sql": new_sql}
        if brief["func_wrap"]:
            notes.append("索引列 %s 被函数包裹导致索引失效，改写为等值区间条件。" % "、".join(brief["func_wrap"]))
        elif brief["deep_page"]:
            notes.append("深分页改写为延迟关联，先走覆盖索引取主键再回表，扫描行数从百万级降到页大小。")
        elif brief["leading_like"]:
            notes.append("前导通配符 LIKE '%x%' 改为前缀匹配，使索引可用于范围扫描。")
        else:
            notes.append("消隐式类型转换，保证索引列不被转换后失去定位能力。")

    if brief["is_write"] and (brief["no_where"] or brief["range_cols"] or (order.get("affected_users") or 0) >= 100000):
        codes.append("split_query")
        params["split_query"] = {"split_dimension": "time_range"}
        notes.append("写入/DELETE 影响面过大，按时间区间分批执行（每批 1000-5000 行），避免长事务与大面积锁表。")

    if (not brief["is_write"]) and (order.get("affected_users") or 0) >= 100000 and len(codes) < config.MAX_INTERVENTIONS:
        codes.append("add_cache")
        cache_key = "%s:query:{user_id}" % main_table
        params["add_cache"] = {"cache_key": cache_key, "ttl": 300}
        notes.append("该查询影响面大且形态固定，可加接口层缓存（TTL 300s）削峰，命中片段 [%d]。"
                     % (min(2, len(hits)) or 1))

    if not index_cols and brief["func_wrap"]:
        # 函数包裹列改写为区间条件后，必须补该列索引才能生效
        index_cols = [brief["func_wrap"][0]]
        codes.insert(0, "add_index")
        params["add_index"] = {"table": main_table, "index_columns": index_cols, "index_type": _norm_index_type(index_cols)}
        notes.insert(0, "改用区间条件后，需要 %s 上的索引配合，否则改写不会带来收益。" % index_cols[0])
        index_type = "normal"

    codes = codes[:config.MAX_INTERVENTIONS]
    params = {k: v for k, v in params.items() if k in codes}

    return {
        "intervention_codes": codes,
        "params": params,
        "index_table": main_table,
        "index_columns": index_cols,
        "index_type": index_type,
        "new_sql": new_sql,
        "signals": {
            "full_scan_tables": full_scan_tables,
            "filesort": filesort,
            "temporary": temporary,
            "big_rows": big_rows,
            "func_wrap": brief["func_wrap"],
            "deep_page": brief["deep_page"],
            "leading_like": brief["leading_like"],
            "select_star": brief["select_star"],
            "is_write": brief["is_write"],
        },
        "notes": notes,
        "citation_nos": [h["no"] for h in hits],
    }


# ---------------------------------------------------------------- 6. 知识库快照

def knowledge_snapshot() -> Dict[str, Any]:
    with db.get_conn() as conn:
        docs = db.query_all(
            conn,
            "SELECT id, title, source_path, doc_type, chunk_count, indexed_at"
            " FROM knowledge_docs ORDER BY id",
        )
        agg = db.query_one(
            conn,
            "SELECT COUNT(*) AS chunk_count, COALESCE(SUM(char_len), 0) AS total_chars,"
            " COALESCE(MIN(char_len), 0) AS min_len, COALESCE(MAX(char_len), 0) AS max_len"
            " FROM knowledge_chunks",
        ) or {}
    for d in docs or []:
        d["file"] = os.path.basename(d.get("source_path") or "")
    return {
        "doc_count": len(docs or []),
        "chunk_count": agg.get("chunk_count", 0),
        "total_chars": agg.get("total_chars", 0),
        "min_chunk_len": agg.get("min_len", 0),
        "max_chunk_len": agg.get("max_len", 0),
        "chunk_size": config.CHUNK_SIZE,
        "chunk_overlap": config.CHUNK_OVERLAP,
        "top_k": config.TOP_K,
        "mode": llm_mode(),
        "mode_label": MODE_LABEL[llm_mode()],
        "model": config.LLM_MODEL or "",
        "docs": docs or [],
    }


# ---------------------------------------------------------------- 7. 主流程

def _valid_user(user_id: Optional[int]) -> Optional[int]:
    if not user_id:
        return None
    with db.get_conn() as conn:
        row = db.query_one(conn, "SELECT id FROM users WHERE id = ?", (int(user_id),))
    return int(user_id) if row else None


def ask(question: str, order_id: Optional[int] = None,
        user_id: Optional[int] = None, top_k: Optional[int] = None) -> Dict[str, Any]:
    """一次完整问答：检索 -> 生成 -> 建议 -> 落 qa_logs。"""
    started = time.time()
    q = (question or "").strip()
    if len(q) > 500:
        q = q[:500]

    ensure_index()
    ctx = load_order_context(order_id)
    hits = search(q, top_k=top_k)
    if hits and hits[0]["score"] < MIN_SCORE:
        hits = []

    generated = generate_answer(q, hits, ctx)
    fill = infer_fill(q, hits, ctx)

    citations = [{
        "no": h["no"],
        "doc_id": h["doc_id"],
        "doc_title": h["doc_title"],
        "section_title": h["section_title"],
        "chunk_index": h["chunk_index"],
        "chunk_id": h["chunk_id"],
        "score": h["score"],
        "score_norm": h["score_norm"],
        "char_len": h["char_len"],
        "snippet": (h["content"] or "")[:220],
        "content": h["content"],
    } for h in hits]

    latency_ms = int((time.time() - started) * 1000)
    uid = _valid_user(user_id)
    oid = ctx["order"]["id"] if ctx else None
    created_at = time.strftime("%Y-%m-%d %H:%M:%S")
    qa_log_id = None

    try:
        with db.get_conn() as conn:
            cur = db.execute(
                conn,
                "INSERT INTO qa_logs (user_id, order_id, question, answer, citations_json,"
                " mode, latency_ms, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (uid, oid, q, generated["answer"],
                 json.dumps(citations, ensure_ascii=False), generated["mode"], latency_ms, created_at),
            )
            qa_log_id = cur.lastrowid
    except Exception:
        # 落库失败不影响问答主流程
        qa_log_id = None

    return {
        "qa_log_id": qa_log_id,
        "question": q,
        "answer": generated["answer"],
        "mode": generated["mode"],
        "mode_label": generated["mode_label"],
        "llm_error": generated.get("llm_error"),
        "fallback": generated.get("fallback", False),
        "citations": citations,
        "fill": fill,
        "order": ctx["order"] if ctx else None,
        "plans": ctx["plans"] if ctx else [],
        "latency_ms": latency_ms,
        "top_k": int(top_k or config.TOP_K),
        "min_score": MIN_SCORE,
        "created_at": created_at,
    }