# -*- coding: utf-8 -*-
"""工单路由：初始化、工单队列、工单详情（功能1 慢查询诊断面板）。"""

import json
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

import config
import db
import seed_data

router = APIRouter(tags=["orders"])

SORT_MAP = {
    "affected_users": "affected_users DESC, id ASC",
    "cost_ms": "cost_ms DESC, id ASC",
    "created_at": "created_at DESC, id ASC",
    "order_no": "order_no ASC",
    "status": "status ASC, affected_users DESC",
}


# ------------------------------------------------------------------ 模型
class InitRequest(BaseModel):
    reset: bool = False


# ------------------------------------------------------------------ 工具函数
def _summary(sql: str, limit: int = 90) -> str:
    text = " ".join((sql or "").split())
    return text if len(text) <= limit else text[:limit] + "…"


def _safe_json(text, default):
    try:
        return json.loads(text) if text else default
    except (ValueError, TypeError):
        return default


def build_highlights(rows):
    """按前端同源规则生成关键指标警示（type=ALL / filesort / temporary / 大行数）。"""
    items = []
    for row in rows:
        row_seq = row.get("row_seq")
        access_type = str(row.get("type") or "").upper()
        extra_raw = str(row.get("extra") or "")
        extra_low = extra_raw.lower()
        rows_examined = int(row.get("rows_examined") or 0)

        if access_type == "ALL":
            items.append({
                "row_seq": row_seq, "level": "danger", "field": "type",
                "note": "%s 全表扫描（type=ALL）" % row.get("table_name"),
            })
        if "using filesort" in extra_low:
            items.append({
                "row_seq": row_seq, "level": "warning", "field": "extra",
                "note": "%s 额外排序（Using filesort），索引未覆盖排序需求" % row.get("table_name"),
            })
        if "using temporary" in extra_low:
            items.append({
                "row_seq": row_seq, "level": "warning", "field": "extra",
                "note": "%s 使用临时表（Using temporary），常见于 GROUP BY / DISTINCT" % row.get("table_name"),
            })
        if rows_examined > 100000:
            items.append({
                "row_seq": row_seq, "level": "caution", "field": "rows",
                "note": "%s 预估扫描 %s 行，数据量过大" % (row.get("table_name"), format(rows_examined, ",")),
            })
    return items


# ------------------------------------------------------------------ 初始化
@router.post("/init")
def init_database(payload: Optional[InitRequest] = None):
    """建表 + 灌入种子数据。reset=true 时先清空重建（幂等设计，可反复调用）。"""
    reset = bool(payload.reset) if payload else False
    result = seed_data.seed_all(reset=reset)
    return result


# ------------------------------------------------------------------ 工作台统计
@router.get("/stats")
def get_stats():
    """工作台统计卡：待诊断数 / 处理中 / 已闭环数 / 平均得分 / 提交次数。"""
    if not db.db_exists():
        seed_data.seed_all(reset=True)
    with db.get_conn() as conn:
        counts = {row["status"]: row["c"] for row in conn.execute(
            "SELECT status, COUNT(*) AS c FROM work_orders GROUP BY status").fetchall()}
        total = conn.execute("SELECT COUNT(*) AS c FROM work_orders").fetchone()["c"]
        avg_score = conn.execute("SELECT AVG(score) AS s FROM submissions").fetchone()["s"]
        submission_cnt = conn.execute("SELECT COUNT(*) AS c FROM submissions").fetchone()["c"]
        # 已闭环：至少有一条 >=85 分提交的工单数
        closed_by_pass = conn.execute(
            "SELECT COUNT(DISTINCT order_id) AS c FROM submissions WHERE score >= ?",
            (config.PASS_SCORE,)).fetchone()["c"]

    return {
        "total_orders": total,
        "pending": counts.get(config.STATUS_PENDING, 0),
        "processing": counts.get(config.STATUS_PROCESSING, 0),
        "closed": counts.get(config.STATUS_CLOSED, 0),
        "closed_by_pass": closed_by_pass,
        "avg_score": round(avg_score, 1) if avg_score is not None else 0,
        "submission_count": submission_cnt,
    }


# ------------------------------------------------------------------ 工单队列
@router.get("/orders")
def list_orders(
    sort: str = Query("affected_users", description="排序字段：affected_users / cost_ms / created_at / order_no"),
    status: Optional[str] = Query(None, description="按状态过滤：pending / processing / closed"),
):
    if not db.db_exists():
        seed_data.seed_all(reset=True)

    order_clause = SORT_MAP.get(sort, SORT_MAP["affected_users"])
    sql = ("SELECT id, order_no, title, scene_desc, sql_text, affected_users, cost_ms,"
           " db_version, status, created_at FROM work_orders")
    args = []
    if status:
        sql += " WHERE status = ?"
        args.append(status)
    sql += " ORDER BY " + order_clause

    with db.get_conn() as conn:
        rows = db.query_all(conn, sql, tuple(args))

    items = []
    for row in rows:
        row["sql_summary"] = _summary(row.get("sql_text"))
        row["status_label"] = config.STATUS_LABEL.get(row.get("status"), row.get("status"))
        items.append(row)

    return {
        "total": len(items),
        "sort": sort,
        "status": status,
        "items": items,
    }


# ------------------------------------------------------------------ 工单详情
@router.get("/orders/{order_id}")
def get_order(order_id: int):
    if not db.db_exists():
        seed_data.seed_all(reset=True)

    with db.get_conn() as conn:
        order = db.query_one(conn, "SELECT * FROM work_orders WHERE id = ?", (order_id,))
        if order is None:
            raise HTTPException(status_code=404, detail="工单不存在：id=%s" % order_id)

        explain = db.query_all(
            conn,
            "SELECT row_seq, explain_id, select_type, table_name, type, possible_keys, key_used,"
            " key_len, ref, rows_examined, filtered, extra FROM explain_results"
            " WHERE order_id = ? ORDER BY row_seq ASC, id ASC",
            (order_id,),
        )
        interventions = db.query_all(
            conn,
            "SELECT code, category, title, description, param_schema, base_weight"
            " FROM interventions WHERE enabled = 1 ORDER BY id ASC",
        )
        last_submission = db.query_one(
            conn,
            "SELECT id, score, verdict, rows_before, rows_after, created_at FROM submissions"
            " WHERE order_id = ? ORDER BY id DESC LIMIT 1",
            (order_id,),
        )

    # 期望答案属于评分依据，不下发给前端
    order.pop("expected_solution", None)
    order["status_label"] = config.STATUS_LABEL.get(order.get("status"), order.get("status"))

    for item in interventions:
        item["param_schema"] = _safe_json(item.get("param_schema"), {"fields": []})

    # 索引列选择器可用的业务表列
    tables = []
    for table_name, columns in config.TABLE_COLUMNS.items():
        tables.append({
            "table_name": table_name,
            "columns": columns,
            "row_count": config.TABLE_ROWS.get(table_name, 0),
        })

    return {
        "order": order,
        "explain": explain,
        "highlights": build_highlights(explain),
        "interventions": interventions,
        "tables": tables,
        "max_interventions": config.MAX_INTERVENTIONS,
        "last_submission": last_submission,
    }