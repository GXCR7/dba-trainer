---
AIGC:
    Label: "1"
    ContentProducer: 001191440300708461136T1XGW3
    ProduceID: 5272704222b2adecc5d38c5f4093a127_baaf3635fadd11f18247525400f350b5
    ReservedCode1: 0mViBxtsEExpCN4vh5bIZJyuLvbFwQL2lH83TCsgpe4d3qCXIdI/bZdlho8K2UvNMfEYbDG35j5vhzd26k9kpDNpILbZr6V9FtnrQoAJoTD8/Sv1vnCSItEXpzeUFVls2SoDxn0aVovMswsXfeLnMr5iGFEYmUzBXhAeamiTKmZbSFx0K34uxA9DnrU=
    ContentPropagator: 001191440300708461136T1XGW3
    PropagateID: 5272704222b2adecc5d38c5f4093a127_baaf3635fadd11f18247525400f350b5
    ReservedCode2: 0mViBxtsEExpCN4vh5bIZJyuLvbFwQL2lH83TCsgpe4d3qCXIdI/bZdlho8K2UvNMfEYbDG35j5vhzd26k9kpDNpILbZr6V9FtnrQoAJoTD8/Sv1vnCSItEXpzeUFVls2SoDxn0aVovMswsXfeLnMr5iGFEYmUzBXhAeamiTKmZbSFx0K34uxA9DnrU=
---





# DBA 慢查询诊疗台（阶段4）

面向新入职 DBA 的企业场景训练网站。把「索引、执行计划、查询优化」放进电商公司真实的**慢查询工单**里，让学习者在「诊断 → 决策 → 复盘」的工作流中掌握数据库原理。

- 场景：云集商城·基础架构部 DBA 组，MySQL 8.0（InnoDB）
- 阶段2 交付：工程骨架 + **功能1 慢查询诊断面板** + **功能2 优化决策工坊**
- 阶段3 交付：**功能3 AI 诊断顾问（RAG）**——4 份知识文档切分入库、BM25 Top-3 检索、带 `[编号]` 引用的回答、未配置 API Key 时自动降级为关键词抽取式回答、顾问建议一键回填决策工坊
- 阶段4 交付：**学习报告页闭环**（闭环进度 / 得分 / 顾问使用记录）+ **云部署就绪**（依赖清单、`render.yaml`、`Dockerfile`、`Procfile`、SQLite 路径与初始化幂等、`PORT` 环境变量适配）+ 部署说明 `DEPLOY.md`

## 技术栈

| 层 | 选型 | 说明 |
|---|---|---|
| Web 框架 | FastAPI | 原生 Pydantic 校验，自动 Swagger |
| 数据库 | SQLite（**标准库 sqlite3**） | 零运维单文件，阶段2 **不使用** SQLAlchemy / ChromaDB |
| 前端 | Vue3 + highlight.js，**全部 CDN 引入** | 不构建、无 Node 依赖，hash 路由 |
| 检索 | 标准库实现 BM25 | 不引入向量库 / Embedding，零新增依赖，中英混合分词 |
| 生成 | OpenAI 兼容 Chat Completions | 配置 `LLM_API_KEY` 启用；未配置时降级为本地抽取式回答 |
| 异步/测试 | httpx | 调用大模型接口 + 脚本自测 |

## 快速开始

### 方式一：Windows 一键启动

双击 `start.bat`：自动设置 UTF-8 代码页、缺依赖时先 `pip install -r requirements.txt`，再执行 `python run.py`（默认 `--reload`，端口 8000）。

### 方式二：命令行

```bash
pip install -r requirements.txt
python run.py                      # 本地开发，127.0.0.1:8000，热重载
python run.py --host 0.0.0.0 --port 9000   # 局域网调试（不带 --reload）
```

### 方式三：生产启动（云端）

```bash
uvicorn app:app --host 0.0.0.0 --port $PORT
```

平台注入 `PORT` 时不要写死端口；数据库可用 `DBA_DATA_ROOT` / `DBA_DB_PATH` 指向持久磁盘。完整部署步骤见 [DEPLOY.md](DEPLOY.md)。

浏览器访问 <http://127.0.0.1:8000>。

首次启动若 `dba_trainer.db` 不存在，应用会在启动钩子中**自动建表并灌入种子数据**（10 条工单 + 4 类干预手段 + 演示用户 + 4 份知识文档记录），无需手动初始化。

## 页面路由（hash 路由）

| 路由 | 页面 | 内容 |
|---|---|---|
| `#/` | 工单工作台 | 统计卡（待诊断 / 处理中 / 已闭环 / 平均得分）+ 工单队列表格，默认按影响用户数倒序，支持按耗时 / 时间 / 工单号排序与状态过滤 |
| `#/order/{id}` | 工单详情 | 业务背景、SQL 语法高亮、执行计划表格（`type=ALL` 标红、`Using filesort`/`Using temporary` 标橙、`rows>100000` 标黄）、关键指标警示条、复制 SQL / 进入工坊 |
| `#/workshop/{id}` | 优化决策工坊 | 四类干预手段卡片（最多组合 3 项）、按手段展开参数表单、提交后展示分数环 / 结论标签 / 逐条评语 / 扫描行数前后对比 |
| `#/report` | 学习报告 | 已闭环工单（含总数与闭环率进度条）、平均分 / 最高分 / 提交次数、评分维度命中率、结论分布、历史提交时间线、**AI 顾问使用记录**（提问总数、带引用回答数、关联工单提问、平均耗时、回答模式分布、最近 5 条问答） |
| `#/advisor` | AI 诊断顾问 | 知识库概览（文档数 / 片段数 / Top-K / 回答模式）、关联工单、问题输入与快捷提问、带引用编号的回答与引用片段原文、可回填的优化建议、最近问答记录 |

## API 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/init` | 初始化数据库与种子数据；`{"reset": true}` 时先清空重建（幂等） |
| GET | `/api/health` | 健康检查，返回数据库文件状态与当前阶段 |
| GET | `/api/stats` | 工作台统计：工单状态计数、平均分、提交次数、按时闭环数 |
| GET | `/api/orders?sort=&status=` | 工单队列；`sort` 支持 `affected_users`（默认）/`cost_ms`/`created_at`/`order_no`/`status` |
| GET | `/api/orders/{id}` | 工单详情：SQL 原文、执行计划、指标高亮、可用干预手段、可选业务表列、上次提交 |
| POST | `/api/submissions` | 提交优化方案，规则引擎即时评分并落库 |
| GET | `/api/report/{user_id}` | 学习报告聚合数据：`progress`（闭环进度、状态分布、剩余工单）、`verdict_dist`、`rule_hit_rate`、`timeline`、`advisor`（顾问使用记录） |
| GET | `/api/advisor/knowledge` | 知识库快照：文档数、片段数、切分参数、Top-K、当前回答模式 |
| POST | `/api/advisor/index` | 强制重建知识索引（重新切分 4 份 Markdown，写 `knowledge_docs` / `knowledge_chunks`） |
| POST | `/api/advisor/ask` | 检索 Top-3 片段后生成回答，返回 `answer`/`citations`/`fill`/`mode`/`latency_ms`，并写入 `qa_logs` |
| GET | `/api/advisor/history?limit=` | 最近问答记录 |
| GET | `/api/advisor/suggestions?order_id=` | 按工单的 SQL 与执行计划生成快捷提问（无工单时给通用问题） |

提交示例：

```bash
curl -X POST http://127.0.0.1:8000/api/submissions \
  -H "Content-Type: application/json" \
  -d '{"order_id":1,"user_id":1,"intervention_codes":["add_index"],
       "params":{"add_index":{"table":"orders","index_columns":["user_id","created_at"],"index_type":"composite"}}}'
```

返回：

```json
{"submission_id": 1, "score": 100, "verdict": "pass", "verdict_label": "可直接上线",
 "deduction": 0, "comments": [{"rule": "leftmost_prefix", "name": "最左前缀列顺序", "hit": true, "message": "...", "deduction": 0}],
 "rows_before": 80000000, "rows_after": 20, "order_status": "closed", "order_status_label": "已闭环"}
```

## 规则引擎评分口径

基础分 100，按命中问题项扣分，最低 0 分：

| 规则 | 检查内容 | 扣分 |
|---|---|---|
| `leftmost_prefix` | 所建索引列顺序是否符合最左前缀（对照工单期望索引列） | 25 |
| `eliminate_full_scan` | 原计划存在 `type=ALL` 时，新索引首列是否命中过滤/连接列 | 20 |
| `eliminate_filesort` | 原计划存在 `Using filesort` 时，索引是否覆盖 `ORDER BY` 列且顺序一致 | 15 |
| `covering_index` | 选择「覆盖索引」但索引列未覆盖 `SELECT` 所需全部列 | 10 |
| `cartesian_risk` | 改写后的 SQL 缺少连接条件 / 出现 `CROSS JOIN` / 多表无跨表等值谓词 | 30 |
| `combination_sanity` | 手段数超过 3 项，或存在冲突组合（拆查询 + 覆盖索引等） | 10 |

分档：`score>=85` → `pass`（可直接上线）；`60-84` → `review`（需评审）；`<60` → `reject`（打回重做）。
同时输出 `rows_before`（原执行计划 `rows_examined` 汇总）与 `rows_after`（按规则估算）用于前后对比。

## 目录结构

```
db-dba-trainer/
├── app.py                  # FastAPI 入口：路由注册、启动自动初始化、静态目录挂载
├── config.py               # 路径、状态、评分权重、分页/切分常量、业务表列与行数
├── db.py                   # sqlite3 连接上下文 + 8 张表 DDL + 查询辅助
├── seed_data.py            # 种子数据：演示用户、4 类手段、10 条工单与执行计划、知识文档
├── requirements.txt        # fastapi / uvicorn[standard] / pydantic / httpx（锁定版本）
├── run.py                  # 本地一键启动：--host/--port/--reload，读取 .env
├── start.bat               # Windows 一键启动（装依赖 + run.py）
├── DEPLOY.md               # 部署与启动说明（环境变量、Render、Docker、自测清单、排障）
├── render.yaml             # Render Blueprint：构建/启动命令、健康检查、持久磁盘
├── Procfile                # 通用 PaaS 启动命令（heroku/railway 等）
├── Dockerfile              # python:3.11-slim 镜像，/var/data 数据卷
├── .env.example            # 环境变量样例
├── .gitignore              # 排除数据库、日志、虚拟环境
├── routers/
│   ├── orders.py           # /api/init、/api/stats、/api/orders、/api/orders/{id}
│   ├── workshop.py         # /api/submissions、/api/report/{user_id}
│   └── advisor.py          # /api/advisor/*：知识快照、重建索引、问答、历史、快捷提问
├── services/
│   ├── rule_engine.py      # 六条评分规则 + 行数估算 + 分档结论
│   └── rag_service.py      # 文档切分、BM25 检索、Prompt 拼装、降级回答、建议回填
├── data/knowledge/         # 4 份知识文档（已填充正文，启动时切分入库）
└── static/                 # index.html / css/style.css / js/app.js
```

## 数据库表

`work_orders`、`explain_results`、`interventions`、`submissions`、`knowledge_docs`、`knowledge_chunks`、`qa_logs`、`users` 共 8 张表，全部 `CREATE TABLE IF NOT EXISTS`，字段与设计文档第 5 章一致。

## 功能3：AI 诊断顾问（RAG）实现说明
- 切分（`services/rag_service.py`）：按 Markdown 标题切小节，再按 `CHUNK_SIZE=400`、`CHUNK_MIN_SIZE=300`、`CHUNK_OVERLAP=50` 切片；过短首块并入后块，长度小于 100 字的纯前言片段不入库。当前 4 份文档 → 27 个片段。
- 检索：标准库实现 BM25（中英混合分词），标题命中加权、短语整体命中加权、过短片段降权、文档自我描述句降权，`MIN_SCORE=1.2` 以下的片段直接丢弃；返回 Top-K（默认 `TOP_K=3`）。
- 生成：配置 `LLM_API_KEY`（及可选 `LLM_BASE_URL` / `LLM_MODEL`）时调用 OpenAI 兼容接口，Prompt 约束「只依据给定片段、必须标注 [编号]、不超过 400 字」；调用异常自动降级。
- 降级（无 Key / 无网络）：抽取式回答——先以 `max(top1 * 0.6, MIN_SCORE)` 过滤弱相关片段，再从片段中抽取与问题重合度高的原句并标注 [编号]，跳过文档自我描述句与纯 SQL 残句；关联工单时追加一句结合执行计划的结论（写入类语句提示分批提交，查询类提示核对索引与 SQL 写法）。
- 拒答：检索无命中时直接说明知识库暂无相关内容，不做编造。
- 建议回填：`infer_fill()` 依据 SQL 粗解析与执行计划产出 `add_index` / `rewrite_sql` / `split_query` / `add_cache` 建议，字段口径与决策工坊表单完全一致；前端点「回填到决策工坊」后经 sessionStorage 预填工坊表单，可再调整后提交评分。
- 问答留痕：每次提问写入 `qa_logs`（question / answer / citations_json / mode / latency_ms），供「最近问答记录」复盘。

## 说明与后续阶段
- 阶段2 不引入 SQLAlchemy 与 ChromaDB 的约束在阶段3、4 继续沿用：检索为纯标准库 BM25，数据库仍为 sqlite3 + 手写 SQL，`requirements.txt` 只锁定 4 个直接依赖。
- 阶段3 已完成：文档切分入库、Top-3 检索、带引用回答、无 Key 关键词降级、拒答策略、建议回填工坊、问答历史；接口与页面已自测（顾问建议按工坊口径提交 WO-2026-0001 得 100 分 pass，WO-2026-0009 得 100 分 pass）。
- 阶段4 已完成：
  - 学习报告页补齐三块内容——闭环进度（已完成 / 总工单、闭环率进度条、工单池状态分布、结论分布）、得分（平均分 / 最高分 / 提交次数 / 维度命中率）、顾问使用记录（提问总数、带引用回答、关联工单提问、平均耗时、模式分布、最近 5 条问答）。
  - 云部署配置：`requirements.txt` 锁定版本、`render.yaml`、`Procfile`、`Dockerfile`、`.env.example`、`.gitignore`；`config.py` 支持 `DBA_ENV` / `DBA_DATA_ROOT` / `DBA_DB_PATH` / `HOST` / `PORT` / `DBA_RELOAD`。
  - 初始化幂等：建表 `IF NOT EXISTS`、种子仅在空库灌入、知识索引仅在空表切分，重启不重复写数据。
  - 部署与启动说明：见 `DEPLOY.md`。
*（内容由AI生成，仅供参考）*
*（内容由AI生成，仅供参考）*
