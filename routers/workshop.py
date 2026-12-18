# -*- coding: utf-8 -*-
"""工坊路由：方案提交评分（功能2 优化决策工坊）、学习报告。"""

import json
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

import config
import db
from services import rag_service, rule_engine

router = APIRouter(tags=["workshop"])


# ------------------------------------------------------------------ 模型
class SubmissionRequest(BaseModel):
    order_id: int
    user_id: Optional[int] = None
    intervention_codes: List[str] = Field(default_factory=list)
    params: Dict[str, Any] = Field(default_factory=dict)


# ------------------------------------------------------------------ 提交评分
@router.post("/submissions")
def create_submission(payload: SubmissionRequest):
    codes = [str(c).strip() for c in payload.intervention_codes if str(c).strip()]
    user_id = payload.user_id or config.DEMO_USER_ID

    if not db.db_exists():
        raise HTTPException(status_code=400, detail="数据库未初始化，请先调用 POST /api/init")
    if not codes:
        raise HTTPException(status_code=400, detail="请至少选择一项干预手段")
    if len(codes) > config.MAX_INTERVENTIONS:
        raise HTTPException(
            status_code=400,
            detail="干预手段最多选择 %d 项，当前提交 %d 项" % (config.MAX_INTERVENTIONS, len(codes)),
        )
    if len(set(codes)) != len(codes):
        raise HTTPException(status_code=400, detail="干预手段存在重复项")

    with db.get_conn() as conn:
        order = db.query_one(conn, "SELECT * FROM work_orders WHERE id = ?", (payload.order_id,))
        if order is None:
            raise HTTPException(status_code=404, detail="工单不存在：id=%s" % payload.order_id)

        enabled_codes = {row["code"] for row in conn.execute(
            "SELECT code FROM interventions WHERE enabled = 1").fetchall()}
        unknown = [code for code in codes if code not in enabled_codes]
        if unknown:
            raise HTTPException(status_code=400, detail="存在未启用或不存在的干预手段：%s" % ", ".join(unknown))

        explain_rows = db.query_all(
            conn, "SELECT * FROM explain_results WHERE order_id = ? ORDER BY row_seq ASC",
            (payload.order_id,))

        result = rule_engine.evaluate(order, explain_rows, codes, payload.params)

        created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cursor = conn.execute(
            "INSERT INTO submissions (order_id, user_id, intervention_codes, params, score, verdict,"
            " comments_json, rows_before, rows_after, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                payload.order_id,
                user_id,
                json.dumps(codes, ensure_ascii=False),
                json.dumps(payload.params, ensure_ascii=False),
                result["score"],
                result["verdict"],
                json.dumps(result["comments"], ensure_ascii=False),
                result["rows_before"],
                result["rows_after"],
                created_at,
            ),
        )
        submission_id = cursor.lastrowid

        # 状态流转：评分达标即闭环，否则至少进入处理中
        new_status = order.get("status") or config.STATUS_PENDING
        if result["score"] >= config.PASS_SCORE:
            new_status = config.STATUS_CLOSED
        elif new_status == config.STATUS_PENDING:
            new_status = config.STATUS_PROCESSING
        conn.execute("UPDATE work_orders SET status = ? WHERE id = ?", (new_status, payload.order_id))

    return {
        "submission_id": submission_id,
        "order_id": payload.order_id,
        "order_no": order.get("order_no"),
        "score": result["score"],
        "verdict": result["verdict"],
        "verdict_label": result["verdict_label"],
        "deduction": result["deduction"],
        "comments": result["comments"],
        "rows_before": result["rows_before"],
        "rows_after": result["rows_after"],
        "order_status": new_status,
        "order_status_label": config.STATUS_LABEL.get(new_status, new_status),
        "created_at": created_at,
    }


# ------------------------------------------------------------------ 学习报告
@router.get("/report/{user_id}")
def get_report(user_id: int):
    if not db.db_exists():
        raise HTTPException(status_code=400, detail="数据库未初始化，请先调用 POST /api/init")

    with db.get_conn() as conn:
        user = db.query_one(conn, "SELECT * FROM users WHERE id = ?", (user_id,))
        if user is None:
            raise HTTPException(status_code=404, detail="用户不存在：id=%s" % user_id)

        summary = db.query_one(
            conn,
            "SELECT COUNT(*) AS total, AVG(score) AS avg_score, MAX(score) AS best_score,"
            " COUNT(DISTINCT order_id) AS touched_orders FROM submissions WHERE user_id = ?",
            (user_id,),
        )

        closed_orders = conn.execute(
            "SELECT COUNT(DISTINCT order_id) AS c FROM submissions WHERE user_id = ? AND score >= ?",
            (user_id, config.PASS_SCORE),
        ).fetchone()["c"]

        timeline_rows = db.query_all(
            conn,
            "SELECT s.id, s.score, s.verdict, s.rows_before, s.rows_after, s.created_at,"
            " w.order_no, w.title AS order_title"
            " FROM submissions s JOIN work_orders w ON w.id = s.order_id"
            " WHERE s.user_id = ? ORDER BY s.id DESC LIMIT 50",
            (user_id,),
        )

        qa_count = conn.execute(
            "SELECT COUNT(*) AS c FROM qa_logs WHERE user_id = ?", (user_id,)).fetchone()["c"]

        # ---------- 阶段4：闭环进度 / 结论分布 / 顾问使用记录 ----------
        total_orders = conn.execute("SELECT COUNT(*) AS c FROM work_orders").fetchone()["c"]
        status_rows = db.query_all(
            conn, "SELECT status, COUNT(*) AS c FROM work_orders GROUP BY status")
        verdict_rows = db.query_all(
            conn, "SELECT verdict, COUNT(*) AS c FROM submissions WHERE user_id = ? GROUP BY verdict",
            (user_id,))
        mode_rows = db.query_all(
            conn, "SELECT mode, COUNT(*) AS c FROM qa_logs WHERE user_id = ? GROUP BY mode", (user_id,))
        qa_agg = db.query_one(
            conn,
            "SELECT COUNT(*) AS total, AVG(latency_ms) AS avg_latency,"
            " SUM(CASE WHEN order_id IS NOT NULL THEN 1 ELSE 0 END) AS linked"
            " FROM qa_logs WHERE user_id = ?",
            (user_id,),
        )
        qa_recent_rows = db.query_all(
            conn,
            "SELECT q.id, q.question, q.mode, q.latency_ms, q.created_at, q.citations_json,"
            " q.order_id, w.order_no FROM qa_logs q"
            " LEFT JOIN work_orders w ON w.id = q.order_id"
            " WHERE q.user_id = ? ORDER BY q.id DESC LIMIT 5",
            (user_id,),
        )
        qa_cite_rows = db.query_all(
            conn, "SELECT citations_json FROM qa_logs WHERE user_id = ?", (user_id,))

    # 各评分维度命中率
    rule_stat = {}
    with db.get_conn() as conn:
        rows = db.query_all(
            conn, "SELECT comments_json FROM submissions WHERE user_id = ?", (user_id,))
    for row in rows:
        try:
            comments = json.loads(row["comments_json"] or "[]")
        except (ValueError, TypeError):
            comments = []
        for item in comments:
            rule = item.get("rule") or "unknown"
            stat = rule_stat.setdefault(rule, {"rule": rule, "name": item.get("name", rule), "total": 0, "hit": 0})
            stat["total"] += 1
            if item.get("hit"):
                stat["hit"] += 1

    rule_hit_rate = []
    for stat in rule_stat.values():
        rate = round(stat["hit"] * 100.0 / stat["total"], 1) if stat["total"] else 0
        rule_hit_rate.append({
            "rule": stat["rule"],
            "name": stat["name"],
            "total": stat["total"],
            "hit": stat["hit"],
            "rate": rate,
        })
    rule_hit_rate.sort(key=lambda x: x["rule"])

    timeline = []
    for row in timeline_rows:
        timeline.append({
            "submission_id": row["id"],
            "order_no": row["order_no"],
            "order_title": row["order_title"],
            "score": row["score"],
            "verdict": row["verdict"],
            "verdict_label": config.VERDICT_LABEL.get(row["verdict"], ""),
            "rows_before": row["rows_before"],
            "rows_after": row["rows_after"],
            "created_at": row["created_at"],
        })

    # ---------- 闭环进度 ----------
    by_status = {config.STATUS_PENDING: 0, config.STATUS_PROCESSING: 0, config.STATUS_CLOSED: 0}
    for row in status_rows:
        by_status[row["status"]] = row["c"]
    closed_rate = round(closed_orders * 100.0 / total_orders, 1) if total_orders else 0
    progress = {
        "total_orders": total_orders,
        "closed_orders": closed_orders,
        "touched_orders": summary["touched_orders"] if summary else 0,
        "closed_rate": closed_rate,
        "by_status": by_status,
        "by_status_label": {
            "pending": config.STATUS_LABEL[config.STATUS_PENDING],
            "processing": config.STATUS_LABEL[config.STATUS_PROCESSING],
            "closed": config.STATUS_LABEL[config.STATUS_CLOSED],
        },
        "remain_orders": max(total_orders - closed_orders, 0),
    }

    # ---------- 结论分布 ----------
    verdict_dist = {"pass": 0, "review": 0, "reject": 0}
    for row in verdict_rows:
        if row["verdict"] in verdict_dist:
            verdict_dist[row["verdict"]] = row["c"]

    # ---------- 顾问使用记录 ----------
    with_citations = 0
    for row in qa_cite_rows:
        try:
            cites = json.loads(row["citations_json"] or "[]")
        except (ValueError, TypeError):
            cites = []
        if cites:
            with_citations += 1

    mode_dist = []
    for row in mode_rows:
        mode_dist.append({
            "mode": row["mode"],
            "label": rag_service.MODE_LABEL.get(row["mode"], row["mode"] or "未知"),
            "count": row["c"],
        })
    mode_dist.sort(key=lambda x: -x["count"])

    qa_recent = []
    for row in qa_recent_rows:
        try:
            cites = json.loads(row["citations_json"] or "[]")
        except (ValueError, TypeError):
            cites = []
        question = row["question"] or ""
        qa_recent.append({
            "qa_id": row["id"],
            "question": question if len(question) <= 40 else question[:40] + "…",
            "mode": row["mode"],
            "mode_label": rag_service.MODE_LABEL.get(row["mode"], ""),
            "citation_count": len(cites),
            "latency_ms": row["latency_ms"],
            "order_no": row["order_no"],
            "created_at": row["created_at"],
        })

    advisor = {
        "total": (qa_agg["total"] if qa_agg else 0) or 0,
        "with_citations": with_citations,
        "linked_orders": (qa_agg["linked"] if qa_agg else 0) or 0,
        "avg_latency_ms": int(round(qa_agg["avg_latency"])) if qa_agg and qa_agg["avg_latency"] else 0,
        "mode": rag_service.llm_mode(),
        "mode_label": rag_service.MODE_LABEL.get(rag_service.llm_mode(), ""),
        "mode_dist": mode_dist,
        "recent": qa_recent,
    }

    return {
        "user": user,
        "total_submissions": summary["total"] if summary else 0,
        "closed_orders": closed_orders,
        "touched_orders": summary["touched_orders"] if summary else 0,
        "avg_score": round(summary["avg_score"], 1) if summary and summary["avg_score"] is not None else 0,
        "best_score": summary["best_score"] if summary else 0,
        "qa_count": qa_count,
        "progress": progress,
        "verdict_dist": verdict_dist,
        "advisor": advisor,
        "rule_hit_rate": rule_hit_rate,
        "timeline": timeline,
    }