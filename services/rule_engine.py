# -*- coding: utf-8 -*-
"""规则引擎：对学习者的优化方案做 0-100 评分，输出逐条评语与扫描行数对比。

设计口径（与设计文档 3.2 一致）：
    基础分 100，命中问题按权重扣分，最终 score = max(0, 100 - 总扣分)。
每条评语结构：{rule, name, hit, message, deduction}
    hit=True  -> 该规则校验通过（不扣分）
    hit=False -> 该规则未通过（扣 deduction 分）
"""

import json
import re

import config


# ------------------------------------------------------------------ 基础工具
def _norm_cols(cols):
    """列名归一化：去空、转小写、去掉表别名前缀。"""
    result = []
    for col in cols or []:
        text = str(col).strip()
        if not text:
            continue
        result.append(text.lower().split(".")[-1].strip())
    return result


def _is_prefix(user_cols, expected_cols):
    """user_cols 是否为 expected_cols 的前缀（顺序完全一致）。"""
    if not user_cols or not expected_cols:
        return False
    if len(user_cols) > len(expected_cols):
        return False
    return user_cols == expected_cols[: len(user_cols)]


def _contains_in_order(haystack, needle):
    """needle 是否作为连续子序列出现在 haystack 中。"""
    if not needle or not haystack:
        return False
    size = len(needle)
    for start in range(0, len(haystack) - size + 1):
        if haystack[start: start + size] == needle:
            return True
    return False


def _split_select_columns(cols):
    """拆分 SELECT 列：返回 (普通列, 是否含*, 是否含聚合函数)。"""
    plain, has_star, has_agg = [], False, False
    for col in cols or []:
        text = str(col).strip().lower()
        if not text:
            continue
        if text == "*" or text.endswith(".*"):
            has_star = True
            continue
        if "(" in text:
            has_agg = True
            continue
        plain.append(text.split(".")[-1].strip())
    return plain, has_star, has_agg


def _split_from_tables(from_clause):
    """从 FROM 子句中拆出参与连接的物理表名（同时兼容逗号连接与 JOIN 写法）。"""
    if not from_clause:
        return []
    clause = re.sub(r"\b(?:INNER|LEFT|RIGHT|FULL|OUTER|CROSS)?\s*JOIN\b", ",", from_clause, flags=re.I)
    names = []
    for part in clause.split(","):
        token = part.strip().split()
        if not token:
            continue
        name = token[0].strip("`() ").strip()
        if not name or "." in name or "=" in name:
            continue
        if name.upper() in ("ON", "USING", "SELECT", "WHERE"):
            continue
        names.append(name)
    return names


_CROSS_PRED = re.compile(
    r"\b([A-Za-z_]\w*)\.([A-Za-z_]\w*)\s*=\s*([A-Za-z_]\w*)\.([A-Za-z_]\w*)", re.I)


def _has_join_predicate(sql):
    """是否存在跨表等值连接谓词（a.col = b.col 且两侧表不同）。"""
    for t1, _c1, t2, _c2 in _CROSS_PRED.findall(sql or ""):
        if t1.lower() != t2.lower():
            return True
    return False


def _check_cartesian(sql):
    """检查改写后的 SQL 是否存在笛卡尔积风险。返回 (是否风险, 说明)。"""
    if not sql or not sql.strip():
        return True, "改写后的 SQL 为空"
    upper = sql.upper()
    if "CROSS JOIN" in upper:
        return True, "改写后出现 CROSS JOIN，会产生笛卡尔积"
    join_count = len(re.findall(r"\bJOIN\b", upper))
    on_count = len(re.findall(r"\bON\b", upper))
    using_count = len(re.findall(r"\bUSING\b", upper))
    if join_count > 0 and (on_count + using_count) < join_count:
        return True, "存在 JOIN 未给出 ON/USING 连接条件，会退化为笛卡尔积"

    # 逗号连接多表时，WHERE / ON 中必须存在跨表等值谓词，否则同样退化为笛卡尔积
    m = re.search(
        r"\bFROM\b(.*?)(?:\bWHERE\b|\bGROUP\s+BY\b|\bORDER\s+BY\b|\bLIMIT\b|\bHAVING\b|$)",
        sql, re.I | re.S)
    tables = _split_from_tables(m.group(1) if m else "")
    if len(tables) >= 2 and not _has_join_predicate(sql):
        return True, "FROM 中出现 %d 张表（%s）但没有跨表等值连接谓词，会退化为笛卡尔积" % (
            len(tables), "、".join(tables))
    if "WHERE" not in upper and join_count == 0 and len(tables) >= 2:
        return True, "FROM 使用逗号连接且无 WHERE 连接谓词，会退化为笛卡尔积"
    return False, ""


# ------------------------------------------------------------------ 扫描行数估算
def _estimate_rows(before, expected, codes, full_scan_fixed):
    """按规则推算优化后的预估扫描行数。"""
    base = int(expected.get("base_rows_after") or 0) or 1
    after = before

    if full_scan_fixed:
        after = min(after, base)
    elif "add_index" in codes:
        after = min(after, max(base, before // 10))
    elif "rewrite_sql" in codes:
        after = min(after, max(base, before // 5))

    if "split_query" in codes:
        after = max(1, int(after * 0.6))
    if "add_cache" in codes:
        after = min(after, max(1, min(base, 100)))

    return int(max(1, min(after, before)))


# ------------------------------------------------------------------ 主评分入口
def evaluate(order, explain_rows, codes, params):
    """执行评分。

    order         : work_orders 行（dict，含 expected_solution 原始 JSON 文本）
    explain_rows  : explain_results 行列表
    codes         : 本次选择的干预手段编码列表（≤3）
    params        : 各手段参数，形如 {"add_index": {"index_columns": [...], "index_type": "composite"}}
    """
    codes = list(codes or [])
    params = params or {}
    try:
        expected = json.loads(order.get("expected_solution") or "{}")
    except (ValueError, TypeError):
        expected = {}

    # ---- 原始执行计划特征
    rows_before = sum(int(r.get("rows_examined") or 0) for r in explain_rows) or 0
    has_all_scan = any(str(r.get("type") or "").upper() == "ALL" for r in explain_rows)
    extras = " ".join(str(r.get("extra") or "").lower() for r in explain_rows)
    has_filesort = "using filesort" in extras
    has_temporary = "using temporary" in extras

    # ---- 学习者提交的索引信息
    index_param = params.get("add_index") or {}
    user_index_cols = _norm_cols(index_param.get("index_columns") or [])
    index_type = (index_param.get("index_type") or "normal").lower()

    expected_index_cols = _norm_cols(expected.get("expected_index_columns") or [])
    acceptable = [_norm_cols(item) for item in expected.get("acceptable_index_columns") or []]
    where_eq = _norm_cols(expected.get("where_eq_columns") or [])
    join_keys = _norm_cols(expected.get("join_key_columns") or [])
    order_by = _norm_cols(expected.get("order_by_columns") or [])
    group_by = _norm_cols(expected.get("group_by_columns") or [])
    full_scan_fixable_by = expected.get("full_scan_fixable_by") or ["add_index"]
    filesort_fixable_by = expected.get("filesort_fixable_by") or ["add_index"]

    comments = []
    total_deduction = 0

    def add(rule, name, passed, message, deduction):
        nonlocal total_deduction
        penalty = 0 if passed else deduction
        total_deduction += penalty
        comments.append({
            "rule": rule,
            "name": name,
            "hit": bool(passed),
            "message": message,
            "deduction": penalty,
        })

    # ---------------- 规则1：最左前缀列顺序
    if "add_index" not in codes:
        add("leftmost_prefix", "最左前缀列顺序", True,
            "本次未选择「创建索引」，跳过列顺序校验（若问题本质是索引缺失，请评估是否遗漏）。", 0)
    elif not user_index_cols:
        add("leftmost_prefix", "最左前缀列顺序", False,
            "选择了创建索引但未指定索引列。", config.DEDUCT_LEFTMOST)
    else:
        order_ok = _is_prefix(user_index_cols, expected_index_cols) or any(
            _is_prefix(user_index_cols, alt) for alt in acceptable if alt
        )
        if order_ok:
            add("leftmost_prefix", "最左前缀列顺序", True,
                "索引列顺序 %s 符合最左前缀，可被该查询命中。"
                % ("(" + ", ".join(user_index_cols) + ")",), 0)
        else:
            ref_text = "(" + ", ".join(expected_index_cols) + ")" if expected_index_cols else "无"
            add("leftmost_prefix", "最左前缀列顺序", False,
                "索引列顺序 %s 不符合最左前缀（参考顺序：%s），索引无法被有效使用。"
                % ("(" + ", ".join(user_index_cols) + ")", ref_text),
                config.DEDUCT_LEFTMOST)

    # ---------------- 规则2：是否消除全表扫描
    if not has_all_scan:
        add("eliminate_full_scan", "消除全表扫描", True,
            "原执行计划中没有 type=ALL 的步骤，本项无需处理。", 0)
    else:
        anchor = (where_eq[0] if where_eq else (join_keys[0] if join_keys else
                  (group_by[0] if group_by else (order_by[0] if order_by else None))))
        fixed = False
        reason = ""
        if "add_index" in codes and user_index_cols and anchor:
            if user_index_cols[0] == anchor:
                fixed = True
                reason = "索引首列 %s 命中过滤/连接列，可把 type=ALL 提升为 ref 或 range。" % anchor
            else:
                reason = "索引首列是 %s，而过滤/连接列是 %s，无法命中。" % (user_index_cols[0], anchor)
        elif not user_index_cols or "add_index" not in codes:
            reason = "未通过索引消除访问路径上的全表扫描。"
        if not fixed and set(codes) & set(full_scan_fixable_by):
            rewrite_sql_text = (params.get("rewrite_sql") or {}).get("new_sql") or ""
            if "rewrite_sql" in codes and _check_cartesian(rewrite_sql_text)[0]:
                reason = "改写后的 SQL 缺少表连接条件，扫描量反而会被放大。"
            else:
                fixed = True
                reason = "通过所选手段（%s）规避了大范围全表扫描。" % "、".join(sorted(set(codes) & set(full_scan_fixable_by)))
        add("eliminate_full_scan", "消除全表扫描", fixed,
            reason if fixed else reason + " 全表扫描未消除。", config.DEDUCT_FULL_SCAN)

    # ---------------- 规则3：是否消除 filesort / 临时表
    if not has_filesort:
        add("eliminate_filesort", "消除额外排序", True,
            "原执行计划中没有 Using filesort，本项无需处理。", 0)
    else:
        fixed = False
        reason = "排序仍未走索引。"
        if "add_index" in codes and user_index_cols:
            if order_by and _contains_in_order(user_index_cols, order_by):
                fixed = True
                reason = "索引中 %s 顺序与 ORDER BY 一致，排序可走索引。" % (
                    "(" + ", ".join(order_by) + ")",)
            elif has_temporary and group_by and user_index_cols[0] == group_by[0]:
                fixed = True
                reason = "索引首列 %s 与 GROUP BY 列一致，可避免临时表与 filesort。" % group_by[0]
        if not fixed and set(codes) & set(filesort_fixable_by):
            rewrite_sql_text2 = (params.get("rewrite_sql") or {}).get("new_sql") or ""
            if "rewrite_sql" in codes and _check_cartesian(rewrite_sql_text2)[0]:
                reason = "改写后的 SQL 缺少表连接条件，不能认定排序问题已解决。"
            else:
                fixed = True
                reason = "通过所选手段（%s）规避了额外排序。" % "、".join(sorted(set(codes) & set(filesort_fixable_by)))
        add("eliminate_filesort", "消除额外排序", fixed,
            reason if fixed else "索引未覆盖 ORDER BY 列或顺序不一致，Using filesort 仍在。",
            config.DEDUCT_FILESORT)

    # ---------------- 规则4：覆盖索引是否真的覆盖
    if "add_index" not in codes:
        add("covering_index", "覆盖索引完整性", True,
            "本次未创建索引，跳过覆盖索引校验。", 0)
    elif index_type != "covering":
        add("covering_index", "覆盖索引完整性", True,
            "未选择「覆盖索引」类型，跳过回表校验。", 0)
    else:
        plain, has_star, has_agg = _split_select_columns(expected.get("select_columns") or [])
        if has_star:
            add("covering_index", "覆盖索引完整性", False,
                "查询使用 SELECT *，索引无法覆盖全部列，声明为覆盖索引仍会回表。",
                config.DEDUCT_COVERING)
        else:
            required = set(plain) | set(where_eq) | set(order_by) | set(group_by)
            missing = sorted(required - set(user_index_cols))
            if missing:
                add("covering_index", "覆盖索引完整性", False,
                    "声明为覆盖索引，但缺少列：%s，仍会回表。" % "、".join(missing),
                    config.DEDUCT_COVERING)
            else:
                add("covering_index", "覆盖索引完整性", True,
                    "索引列已覆盖查询所需列，可避免回表。", 0)

    # ---------------- 规则5：SQL 改写的笛卡尔积风险
    if "rewrite_sql" not in codes:
        add("cartesian_risk", "SQL 改写风险", True,
            "本次未选择「改写 SQL」，跳过笛卡尔积检查。", 0)
    else:
        new_sql = ((params.get("rewrite_sql") or {}).get("new_sql") or "").strip()
        risky, why = _check_cartesian(new_sql)
        if risky:
            add("cartesian_risk", "SQL 改写风险", False,
                "改写后的 SQL 存在笛卡尔积风险：%s。" % why, config.DEDUCT_CARTESIAN)
        else:
            add("cartesian_risk", "SQL 改写风险", True,
                "改写后的 SQL 连接条件完整，无明显笛卡尔积风险。", 0)

    # ---------------- 规则6：组合合理性
    issues = []
    if len(codes) > config.MAX_INTERVENTIONS:
        issues.append("选择了 %d 项手段，超过上限 %d 项" % (len(codes), config.MAX_INTERVENTIONS))
    if "split_query" in codes and "add_index" in codes and index_type == "covering":
        issues.append("「拆分查询」与「覆盖索引」目标冲突，拆小查询后无需额外覆盖，资源重复投入")
    if "add_cache" in codes and "split_query" in codes and len(codes) >= 3:
        issues.append("三项手段叠加（缓存 + 拆分）收益重叠，建议保留主路径")
    if issues:
        add("combination_sanity", "组合合理性", False,
            "；".join(issues) + "。", config.DEDUCT_COMBINATION)
    else:
        add("combination_sanity", "组合合理性", True,
            "选定 %d 项手段，组合内部不冲突。" % len(codes), 0)

    # ---------------- 汇总
    full_scan_fixed = False
    for item in comments:
        if item["rule"] == "eliminate_full_scan" and item["hit"]:
            full_scan_fixed = True

    score = max(0, 100 - total_deduction)
    if score >= config.PASS_SCORE:
        verdict = "pass"
    elif score >= config.REVIEW_SCORE:
        verdict = "review"
    else:
        verdict = "reject"

    rows_after = _estimate_rows(rows_before, expected, codes, full_scan_fixed)

    return {
        "score": score,
        "verdict": verdict,
        "verdict_label": config.VERDICT_LABEL.get(verdict, ""),
        "deduction": total_deduction,
        "comments": comments,
        "rows_before": rows_before,
        "rows_after": rows_after,
    }