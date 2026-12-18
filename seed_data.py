# -*- coding: utf-8 -*-
"""种子数据：演示用户、4 类干预手段、10 条慢查询工单及其执行计划与期望答案。

说明：expected_solution 为规则引擎的判分依据，属于"答案"，接口层不会下发给前端。
字段含义：
    expected_index_columns  推荐索引列顺序
    acceptable_index_columns 其他可接受列顺序（存在取舍的场景）
    where_eq_columns        WHERE 中的等值/范围过滤列（索引首列应命中其一）
    join_key_columns        JOIN 连接列（无 WHERE 时作为索引首列锚点）
    order_by_columns        ORDER BY 列（判断 filesort 能否被索引消除）
    group_by_columns        GROUP BY 列
    select_columns          SELECT 需要的列（判断覆盖索引是否成立）
    base_rows_after         理想优化后的预估扫描行数
    full_scan_fixable_by    能消除全表扫描的手段编码
    filesort_fixable_by     能消除 filesort 的手段编码
    hint                    教师侧说明
"""

import json
import os

import config
import db


# ---------------------------------------------------------------- 干预手段定义
INTERVENTIONS = [
    {
        "code": "add_index",
        "category": "index",
        "title": "创建索引",
        "description": "为过滤列 / 排序列建立索引。注意联合索引的列顺序决定能否命中（最左前缀原则）。",
        "param_schema": {
            "fields": [
                {
                    "key": "index_columns",
                    "label": "索引列（顺序即最左前缀，可用上下移动调整）",
                    "type": "columns_multi",
                    "required": True,
                },
                {
                    "key": "index_type",
                    "label": "索引类型",
                    "type": "select",
                    "required": True,
                    "default": "normal",
                    "options": [
                        {"value": "normal", "label": "普通索引"},
                        {"value": "composite", "label": "联合索引"},
                        {"value": "covering", "label": "覆盖索引（避免回表）"},
                    ],
                },
            ]
        },
        "base_weight": 40,
        "enabled": 1,
    },
    {
        "code": "rewrite_sql",
        "category": "rewrite",
        "title": "改写 SQL",
        "description": "调整 WHERE 条件写法、JOIN 顺序，或将子查询改写为 JOIN、把函数条件改为范围条件。",
        "param_schema": {
            "fields": [
                {
                    "key": "new_sql",
                    "label": "改写后的 SQL",
                    "type": "textarea",
                    "required": True,
                }
            ]
        },
        "base_weight": 30,
        "enabled": 1,
    },
    {
        "code": "split_query",
        "category": "split",
        "title": "拆分查询",
        "description": "把大查询拆成小查询：按时间范围、按 ID 区间，或先查主表再批量查明细。",
        "param_schema": {
            "fields": [
                {
                    "key": "split_dimension",
                    "label": "拆分维度",
                    "type": "select",
                    "required": True,
                    "default": "time_range",
                    "options": [
                        {"value": "time_range", "label": "按时间范围拆分"},
                        {"value": "id_range", "label": "按 ID 区间拆分（游标）"},
                        {"value": "two_step", "label": "先查主表再批量查明细"},
                    ],
                }
            ]
        },
        "base_weight": 20,
        "enabled": 1,
    },
    {
        "code": "add_cache",
        "category": "cache",
        "title": "增加缓存",
        "description": "对热点数据加缓存，如首页订单列表、商品分类统计，需评估缓存键与一致性代价。",
        "param_schema": {
            "fields": [
                {
                    "key": "cache_key",
                    "label": "缓存键（如 user_id + status）",
                    "type": "text",
                    "required": True,
                },
                {
                    "key": "ttl",
                    "label": "TTL（秒）",
                    "type": "number",
                    "required": True,
                    "default": 300,
                },
            ]
        },
        "base_weight": 10,
        "enabled": 1,
    },
]


# ---------------------------------------------------------------- 10 条工单
ORDERS = [
    {
        "order_no": "WO-2026-0001",
        "title": "订单列表页超时",
        "scene_desc": "App「我的订单」列表页，用户点进去平均等待 8.6 秒，监控上报 P99 超时。SQL 由 order-service 的 listByUser 方法生成。",
        "sql_text": "SELECT * FROM orders WHERE user_id = 12345 ORDER BY created_at DESC LIMIT 20;",
        "affected_users": 128400,
        "cost_ms": 8620,
        "status": "pending",
        "created_at": "2026-12-18 09:12:00",
        "expected_solution": {
            "expected_index_columns": ["user_id", "created_at"],
            "acceptable_index_columns": [],
            "where_eq_columns": ["user_id"],
            "join_key_columns": [],
            "order_by_columns": ["created_at"],
            "group_by_columns": [],
            "select_columns": ["*"],
            "base_rows_after": 20,
            "full_scan_fixable_by": ["add_index"],
            "filesort_fixable_by": ["add_index"],
            "hint": "联合索引 (user_id, created_at) 同时命中等值列与排序列，一步消除全表扫描和 filesort。",
        },
        "explain": [
            {
                "row_seq": 1, "explain_id": 1, "select_type": "SIMPLE", "table_name": "orders",
                "type": "ALL", "possible_keys": None, "key_used": None, "key_len": None,
                "ref": None, "rows_examined": 80000000, "filtered": 10.0,
                "extra": "Using where; Using filesort",
            }
        ],
    },
    {
        "order_no": "WO-2026-0002",
        "title": "商品列表筛选慢",
        "scene_desc": "PC 商城「手机数码」分类页按最新上架排序，运营反馈打开需 3 秒以上，双十一期间尤为明显。",
        "sql_text": "SELECT id, title, price FROM products WHERE category_id = 88 AND stock > 0 ORDER BY updated_at DESC LIMIT 50;",
        "affected_users": 45600,
        "cost_ms": 3120,
        "status": "pending",
        "created_at": "2026-12-17 15:40:00",
        "expected_solution": {
            "expected_index_columns": ["category_id", "updated_at"],
            "acceptable_index_columns": [],
            "where_eq_columns": ["category_id"],
            "join_key_columns": [],
            "order_by_columns": ["updated_at"],
            "group_by_columns": [],
            "select_columns": ["id", "title", "price"],
            "base_rows_after": 50,
            "full_scan_fixable_by": ["add_index"],
            "filesort_fixable_by": ["add_index"],
            "hint": "(category_id, updated_at) 可消除扫描与排序；若要做覆盖索引需补 id/title/price 列。",
        },
        "explain": [
            {
                "row_seq": 1, "explain_id": 1, "select_type": "SIMPLE", "table_name": "products",
                "type": "ALL", "possible_keys": None, "key_used": None, "key_len": None,
                "ref": None, "rows_examined": 1200000, "filtered": 11.11,
                "extra": "Using where; Using filesort",
            }
        ],
    },
    {
        "order_no": "WO-2026-0003",
        "title": "用户订单统计超时",
        "scene_desc": "会员中心的「我的消费统计」接口，按用户统计有效订单数，接口平均 5.4 秒后返回 504。",
        "sql_text": "SELECT COUNT(*) FROM orders WHERE user_id = 67890 AND status IN (1, 2) AND created_at >= '2026-01-01';",
        "affected_users": 23400,
        "cost_ms": 5410,
        "status": "processing",
        "created_at": "2026-12-17 11:05:00",
        "expected_solution": {
            "expected_index_columns": ["user_id", "status", "created_at"],
            "acceptable_index_columns": [["user_id", "created_at", "status"]],
            "where_eq_columns": ["user_id"],
            "join_key_columns": [],
            "order_by_columns": [],
            "group_by_columns": [],
            "select_columns": ["COUNT(*)"],
            "base_rows_after": 1200,
            "full_scan_fixable_by": ["add_index"],
            "filesort_fixable_by": [],
            "hint": "(user_id, status, created_at) 把等值列放前、范围列放后，符合最左前缀与范围置后原则。",
        },
        "explain": [
            {
                "row_seq": 1, "explain_id": 1, "select_type": "SIMPLE", "table_name": "orders",
                "type": "ALL", "possible_keys": None, "key_used": None, "key_len": None,
                "ref": None, "rows_examined": 80000000, "filtered": 5.0,
                "extra": "Using where",
            }
        ],
    },
    {
        "order_no": "WO-2026-0004",
        "title": "订单明细关联查询慢",
        "scene_desc": "客服工单系统按订单状态 + 下单时间拉取订单及明细，一次请求扫出百万行，明细表是主要瓶颈。",
        "sql_text": "SELECT o.id, o.total_amount, i.product_id, i.quantity\nFROM orders o\nJOIN order_items i ON i.order_id = o.id\nWHERE o.status = 2 AND o.created_at >= '2026-11-01';",
        "affected_users": 3120,
        "cost_ms": 12400,
        "status": "pending",
        "created_at": "2026-12-16 18:22:00",
        "expected_solution": {
            "expected_index_columns": ["order_id"],
            "acceptable_index_columns": [],
            "where_eq_columns": [],
            "join_key_columns": ["order_id"],
            "order_by_columns": [],
            "group_by_columns": [],
            "select_columns": ["o.id", "o.total_amount", "i.product_id", "i.quantity"],
            "base_rows_after": 2400,
            "full_scan_fixable_by": ["add_index", "rewrite_sql"],
            "filesort_fixable_by": [],
            "hint": "order_items 的 order_id 上缺索引，被驱动表全表扫描 2.4 亿行；给 (order_id) 建索引即可让它走 ref。",
        },
        "explain": [
            {
                "row_seq": 1, "explain_id": 1, "select_type": "SIMPLE", "table_name": "orders",
                "type": "ALL", "possible_keys": "idx_status", "key_used": None, "key_len": None,
                "ref": None, "rows_examined": 80000000, "filtered": 3.5,
                "extra": "Using where",
            },
            {
                "row_seq": 2, "explain_id": 1, "select_type": "SIMPLE", "table_name": "order_items",
                "type": "ALL", "possible_keys": "idx_order_id", "key_used": None, "key_len": None,
                "ref": None, "rows_examined": 240000000, "filtered": 100.0,
                "extra": "Using where; Using join buffer (hash join)",
            },
        ],
    },
    {
        "order_no": "WO-2026-0005",
        "title": "后台导出深分页",
        "scene_desc": "运营后台导出订单明细，翻到第 5000 页时接口超时 25 秒以上，前端已出现白屏。",
        "sql_text": "SELECT * FROM orders ORDER BY id LIMIT 100000, 20;",
        "affected_users": 86,
        "cost_ms": 25800,
        "status": "pending",
        "created_at": "2026-12-16 10:31:00",
        "expected_solution": {
            "expected_index_columns": ["id"],
            "acceptable_index_columns": [],
            "where_eq_columns": ["id"],
            "join_key_columns": [],
            "order_by_columns": ["id"],
            "group_by_columns": [],
            "select_columns": ["*"],
            "base_rows_after": 20,
            "full_scan_fixable_by": ["rewrite_sql", "add_index"],
            "filesort_fixable_by": ["rewrite_sql", "add_index"],
            "hint": "偏移量翻页必须扫过前 10 万行再丢弃，索引帮不上忙；改为游标分页 WHERE id > ? ORDER BY id LIMIT 20。",
        },
        "explain": [
            {
                "row_seq": 1, "explain_id": 1, "select_type": "SIMPLE", "table_name": "orders",
                "type": "ALL", "possible_keys": "PRIMARY", "key_used": None, "key_len": None,
                "ref": None, "rows_examined": 80000000, "filtered": 100.0,
                "extra": "Using filesort",
            }
        ],
    },
    {
        "order_no": "WO-2026-0006",
        "title": "优惠券核销查询慢",
        "scene_desc": "门店核销端按「手机号或用户 ID」二选一定位用户，OR 条件导致索引失效，核销高峰排队严重。",
        "sql_text": "SELECT u.id, u.nickname, u.level\nFROM users u\nWHERE u.phone = '13800138000' OR u.id = 888888;",
        "affected_users": 5120,
        "cost_ms": 2210,
        "status": "processing",
        "created_at": "2026-12-15 20:14:00",
        "expected_solution": {
            "expected_index_columns": ["phone"],
            "acceptable_index_columns": [["id"], ["phone", "id"]],
            "where_eq_columns": ["phone"],
            "join_key_columns": [],
            "order_by_columns": [],
            "group_by_columns": [],
            "select_columns": ["u.id", "u.nickname", "u.level"],
            "base_rows_after": 2,
            "full_scan_fixable_by": ["rewrite_sql", "split_query", "add_index"],
            "filesort_fixable_by": [],
            "hint": "OR 跨两个索引列时 MySQL 常退化为全表扫描；改写为 UNION ALL 两条独立查询或拆成两次查询最稳。",
        },
        "explain": [
            {
                "row_seq": 1, "explain_id": 1, "select_type": "SIMPLE", "table_name": "users",
                "type": "ALL", "possible_keys": "idx_phone,PRIMARY", "key_used": None, "key_len": None,
                "ref": None, "rows_examined": 9000000, "filtered": 10.0,
                "extra": "Using where",
            }
        ],
    },
    {
        "order_no": "WO-2026-0007",
        "title": "订单状态批量更新",
        "scene_desc": "定时任务把 2025 年前的超时未支付订单批量置为已取消，凌晨执行时锁表 15 秒，影响到账任务。",
        "sql_text": "UPDATE orders SET status = 3 WHERE created_at < '2025-01-01';",
        "affected_users": 1280000,
        "cost_ms": 15800,
        "status": "pending",
        "created_at": "2026-12-15 03:00:00",
        "expected_solution": {
            "expected_index_columns": ["created_at", "status"],
            "acceptable_index_columns": [["created_at"]],
            "where_eq_columns": ["created_at"],
            "join_key_columns": [],
            "order_by_columns": [],
            "group_by_columns": [],
            "select_columns": [],
            "base_rows_after": 50000,
            "full_scan_fixable_by": ["add_index", "split_query"],
            "filesort_fixable_by": [],
            "hint": "WHERE 只有范围列，created_at 必须放索引首列；再配合分批更新（按 id 区间循环）缩短锁持有时间。",
        },
        "explain": [
            {
                "row_seq": 1, "explain_id": 1, "select_type": "SIMPLE", "table_name": "orders",
                "type": "ALL", "possible_keys": None, "key_used": None, "key_len": None,
                "ref": None, "rows_examined": 80000000, "filtered": 100.0,
                "extra": "Using where",
            }
        ],
    },
    {
        "order_no": "WO-2026-0008",
        "title": "商品分类统计慢",
        "scene_desc": "运营看板每小时刷新一次「各分类商品数」，查询建临时表 + 额外排序，拖慢整条报表链路。",
        "sql_text": "SELECT category_id, COUNT(*) AS cnt FROM products GROUP BY category_id;",
        "affected_users": 3200,
        "cost_ms": 4210,
        "status": "closed",
        "created_at": "2026-12-14 08:45:00",
        "expected_solution": {
            "expected_index_columns": ["category_id"],
            "acceptable_index_columns": [],
            "where_eq_columns": [],
            "join_key_columns": [],
            "order_by_columns": [],
            "group_by_columns": ["category_id"],
            "select_columns": ["category_id", "COUNT(*)"],
            "base_rows_after": 30,
            "full_scan_fixable_by": ["add_index"],
            "filesort_fixable_by": ["add_index"],
            "hint": "在 GROUP BY 列上建索引可让分组有序读取、避免临时表；数据量大时更稳的做法是维护汇总表。",
        },
        "explain": [
            {
                "row_seq": 1, "explain_id": 1, "select_type": "SIMPLE", "table_name": "products",
                "type": "ALL", "possible_keys": None, "key_used": None, "key_len": None,
                "ref": None, "rows_examined": 1200000, "filtered": 100.0,
                "extra": "Using temporary; Using filesort",
            }
        ],
    },
    {
        "order_no": "WO-2026-0009",
        "title": "手机号登录查询慢",
        "scene_desc": "登录风控按注册日期做灰度名单匹配，条件里对 created_at 套了 DATE() 函数，索引完全失效。",
        "sql_text": "SELECT id, nickname FROM users WHERE DATE(created_at) = '2026-12-01';",
        "affected_users": 98600,
        "cost_ms": 1860,
        "status": "pending",
        "created_at": "2026-12-13 21:08:00",
        "expected_solution": {
            "expected_index_columns": ["created_at"],
            "acceptable_index_columns": [],
            "where_eq_columns": ["created_at"],
            "join_key_columns": [],
            "order_by_columns": [],
            "group_by_columns": [],
            "select_columns": ["id", "nickname"],
            "base_rows_after": 30000,
            "full_scan_fixable_by": ["rewrite_sql", "add_index"],
            "filesort_fixable_by": [],
            "hint": "函数作用于索引列会让索引失效；改写为 created_at >= '2026-12-01' AND created_at < '2026-12-02' 变成范围查询。",
        },
        "explain": [
            {
                "row_seq": 1, "explain_id": 1, "select_type": "SIMPLE", "table_name": "users",
                "type": "ALL", "possible_keys": "idx_created_at", "key_used": None, "key_len": None,
                "ref": None, "rows_examined": 9000000, "filtered": 100.0,
                "extra": "Using where",
            }
        ],
    },
    {
        "order_no": "WO-2026-0010",
        "title": "订单时间段统计",
        "scene_desc": "大促复盘报表统计某周内已支付订单量，已走 range 扫描但扫描行数仍达 56 万，需评估索引列顺序取舍。",
        "sql_text": "SELECT COUNT(*) FROM orders\nWHERE created_at BETWEEN '2026-12-01' AND '2026-12-07' AND status = 1;",
        "affected_users": 15200,
        "cost_ms": 2950,
        "status": "processing",
        "created_at": "2026-12-12 14:26:00",
        "expected_solution": {
            "expected_index_columns": ["created_at", "status"],
            "acceptable_index_columns": [["status", "created_at"]],
            "where_eq_columns": ["created_at"],
            "join_key_columns": [],
            "order_by_columns": [],
            "group_by_columns": [],
            "select_columns": ["COUNT(*)"],
            "base_rows_after": 1200,
            "full_scan_fixable_by": ["add_index"],
            "filesort_fixable_by": [],
            "hint": "(created_at, status) 与 (status, created_at) 都可接受：前者范围列在前、过滤更通用，后者等值列在前、单状态查询更高效。",
        },
        "explain": [
            {
                "row_seq": 1, "explain_id": 1, "select_type": "SIMPLE", "table_name": "orders",
                "type": "range", "possible_keys": "idx_created_at", "key_used": "idx_created_at",
                "key_len": "5", "ref": None, "rows_examined": 560000, "filtered": 10.0,
                "extra": "Using index condition; Using where",
            }
        ],
    },
]


# ---------------------------------------------------------------- 知识库占位文档
KNOWLEDGE_DOCS = [
    ("MySQL索引设计与最左前缀原则", "index_leftmost_prefix.md", "principle"),
    ("EXPLAIN字段完全解读", "explain_fields.md", "manual"),
    ("慢查询优化20个案例", "slow_query_cases_20.md", "case"),
    ("JOIN与子查询改写指南", "join_subquery_rewrite.md", "guide"),
]

CLEAR_ORDER = [
    "qa_logs",
    "knowledge_chunks",
    "knowledge_docs",
    "submissions",
    "explain_results",
    "work_orders",
    "interventions",
    "users",
]


def seed_all(reset: bool = False) -> dict:
    """建表并灌入种子数据。已存在数据且未要求 reset 时直接跳过（幂等）。"""
    db.init_db(reset=reset)

    with db.get_conn() as conn:
        existing = conn.execute("SELECT COUNT(*) AS c FROM work_orders").fetchone()["c"]
        if existing > 0 and not reset:
            return {
                "ok": True,
                "skipped": True,
                "message": "数据库已存在种子数据，未重复灌入（如需重置请传 reset=true）",
                "orders": existing,
                "interventions": conn.execute("SELECT COUNT(*) AS c FROM interventions").fetchone()["c"],
                "docs": conn.execute("SELECT COUNT(*) AS c FROM knowledge_docs").fetchone()["c"],
                "chunks": conn.execute("SELECT COUNT(*) AS c FROM knowledge_chunks").fetchone()["c"],
                "users": conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"],
            }

        for table in CLEAR_ORDER:
            conn.execute("DELETE FROM %s" % table)

        # 1) 演示用户
        conn.execute(
            "INSERT INTO users (id, username, display_name, role, dept, cohort, created_at) VALUES (?,?,?,?,?,?,?)",
            (config.DEMO_USER_ID, config.DEMO_USERNAME, "新入职 DBA - 李某", "trainee",
             "基础架构部 DBA 组", "2026Q1", "2026-12-01 09:00:00"),
        )

        # 2) 干预手段
        for it in INTERVENTIONS:
            conn.execute(
                "INSERT INTO interventions (code, category, title, description, param_schema, base_weight, enabled)"
                " VALUES (?,?,?,?,?,?,?)",
                (it["code"], it["category"], it["title"], it["description"],
                 json.dumps(it["param_schema"], ensure_ascii=False), it["base_weight"], it["enabled"]),
            )

        # 3) 工单 + 执行计划
        order_count = 0
        explain_count = 0
        for item in ORDERS:
            cur = conn.execute(
                "INSERT INTO work_orders (order_no, title, scene_desc, sql_text, affected_users,"
                " cost_ms, db_version, status, expected_solution, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (item["order_no"], item["title"], item["scene_desc"], item["sql_text"],
                 item["affected_users"], item["cost_ms"], config.DB_VERSION, item["status"],
                 json.dumps(item["expected_solution"], ensure_ascii=False), item["created_at"]),
            )
            order_id = cur.lastrowid
            order_count += 1
            for row in item["explain"]:
                conn.execute(
                    "INSERT INTO explain_results (order_id, row_seq, explain_id, select_type, table_name,"
                    " type, possible_keys, key_used, key_len, ref, rows_examined, filtered, extra)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (order_id, row["row_seq"], row["explain_id"], row["select_type"], row["table_name"],
                     row["type"], row["possible_keys"], row["key_used"], row["key_len"], row["ref"],
                     row["rows_examined"], row["filtered"], row["extra"]),
                )
                explain_count += 1

        # 4) 知识库文档登记（阶段3填充正文并切分向量化）
        doc_count = 0
        for title, filename, doc_type in KNOWLEDGE_DOCS:
            rel_path = os.path.join("data", "knowledge", filename)
            conn.execute(
                "INSERT INTO knowledge_docs (title, source_path, doc_type, chunk_count, indexed_at, created_at)"
                " VALUES (?,?,?,?,?,?)",
                (title, rel_path, doc_type, 0, None, "2026-12-10 10:00:00"),
            )
            doc_count += 1

        return {
            "ok": True,
            "skipped": False,
            "message": "种子数据灌入完成",
            "orders": order_count,
            "explain_rows": explain_count,
            "interventions": len(INTERVENTIONS),
            "docs": doc_count,
            "chunks": 0,
            "users": conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"],
        }


if __name__ == "__main__":
    print(json.dumps(seed_all(reset=True), ensure_ascii=False, indent=2))