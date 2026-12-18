# -*- coding: utf-8 -*-
"""AI 诊断顾问路由（阶段3）

接口：
    GET  /api/advisor/knowledge   知识库状态（文档数 / 片段数 / 当前模式）
    POST /api/advisor/index       重建知识索引（幂等）
    POST /api/advisor/ask         提问（Top-3 检索 + 带引用回答 + 建议回填参数）
    GET  /api/advisor/history     最近问答记录
    GET  /api/advisor/suggestions 针对某工单的推荐提问
"""

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

import config
import db
from services import rag_service


router = APIRouter(prefix="/advisor", tags=["advisor"])


class AskRequest(BaseModel):
    question: str = Field(default="", description="DBA 的问题")
    order_id: Optional[int] = Field(default=None, description="关联工单 ID，可为空")
    user_id: Optional[int] = Field(default=None, description="提问用户")
    top_k: Optional[int] = Field(default=None, description="检索片段数，默认取 config.TOP_K")


@router.get("/knowledge")
def knowledge_status():
    """知识库快照：用于前端展示文档清单与当前运行模式。"""
    return rag_service.knowledge_snapshot()


@router.post("/index")
def rebuild_index():
    """重建索引：切分入库，返回每篇文档的片段数。"""
    result = rag_service.build_index(force=True)
    if not result.get("ok"):
        raise HTTPException(status_code=500, detail=result.get("message") or "索引重建失败")
    return result


@router.post("/ask")
def ask(payload: AskRequest):
    question = (payload.question or "").strip()
    if not question:
        raise HTTPException(status_code=400, detail="问题不能为空")
    if len(question) > 500:
        question = question[:500]
    if payload.order_id is not None and payload.order_id <= 0:
        raise HTTPException(status_code=400, detail="order_id 不合法")
    top_k = payload.top_k if payload.top_k else config.TOP_K
    if top_k < 1 or top_k > 10:
        raise HTTPException(status_code=400, detail="top_k 需在 1-10 之间")

    return rag_service.ask(
        question=question,
        order_id=payload.order_id,
        user_id=payload.user_id,
        top_k=top_k,
    )


@router.get("/history")
def history(limit: int = 10, order_id: Optional[int] = None):
    limit = max(1, min(int(limit or 10), 50))
    sql = ("SELECT q.id, q.order_id, q.question, q.answer, q.mode, q.latency_ms, q.created_at,"
           " o.order_no FROM qa_logs q LEFT JOIN work_orders o ON o.id = q.order_id")
    args: List[Any] = []
    if order_id:
        sql += " WHERE q.order_id = ?"
        args.append(int(order_id))
    sql += " ORDER BY q.id DESC LIMIT ?"
    args.append(limit)
    with db.get_conn() as conn:
        rows = db.query_all(conn, sql, tuple(args))
    items = []
    for r in rows or []:
        items.append({
            "id": r.get("id"),
            "order_id": r.get("order_id"),
            "order_no": r.get("order_no"),
            "question": r.get("question"),
            "answer": (r.get("answer") or "")[:200],
            "mode": r.get("mode"),
            "mode_label": rag_service.MODE_LABEL.get(r.get("mode"), r.get("mode")),
            "latency_ms": r.get("latency_ms"),
            "created_at": r.get("created_at"),
        })
    return {"total": len(items), "items": items}


@router.get("/suggestions")
def suggestions(order_id: Optional[int] = None):
    """按工单特征生成可选提问（前端快捷提问 chips）。"""
    base: List[str] = []
    ctx = rag_service.load_order_context(order_id)
    if ctx:
        o = ctx["order"]
        plan = (ctx.get("plans") or [{}])[0]
        if plan.get("table_name"):
            base.append("表 %s 的执行计划 type=%s，说明什么问题？" % (
                plan.get("table_name"), plan.get("type")))
        if "using filesort" in str(plan.get("extra") or "").lower():
            base.append("Extra 出现 Using filesort 该如何优化？")
        if str(plan.get("type") or "").upper() == "ALL":
            base.append("这条 SQL 为什么没走索引？")
        if "update" in (o.get("sql_text") or "").lower():
            base.append("一条 UPDATE 影响百万行会锁表吗，怎么拆批？")
        if "limit" in (o.get("sql_text") or "").lower():
            base.append("深分页 LIMIT 1000000, 20 怎么改写？")
        base.append("针对这条慢查询，应该建什么联合索引？")
    base.extend([
        "联合索引的最左前缀原则是什么？",
        "EXPLAIN 的 type 字段取值怎么判断好坏？",
        "索引列上写了函数为什么会导致索引失效？",
        "子查询 IN 改写成 JOIN 有什么收益？",
    ])
    seen: List[str] = []
    for q in base:
        if q not in seen:
            seen.append(q)
    return {"order_id": order_id, "items": seen[:8]}