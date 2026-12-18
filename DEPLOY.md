---
AIGC:
    Label: "1"
    ContentProducer: 001191440300708461136T1XGW3
    ProduceID: 5272704222b2adecc5d38c5f4093a127_b9c953a9fadd11f1aa13525400ffa3eb
    ReservedCode1: pJcCV6sFvINxNZMc/9dpgwNCtMXniTWuCyRxSlcz9Nlxp+hqkZ9w1f/0ywMQDeVVRnbp1CXyP0nFUTJi+ROd6USiabzLl3SDKCCG0mYVYK1ShsmTIOm/ac7f+cNYZHMTE51PXg5YlwSPgrFGfYyRJL5iNwZYB+w4T9wUWIJAAbRitheITiknJAe1DFc=
    ContentPropagator: 001191440300708461136T1XGW3
    PropagateID: 5272704222b2adecc5d38c5f4093a127_b9c953a9fadd11f1aa13525400ffa3eb
    ReservedCode2: pJcCV6sFvINxNZMc/9dpgwNCtMXniTWuCyRxSlcz9Nlxp+hqkZ9w1f/0ywMQDeVVRnbp1CXyP0nFUTJi+ROd6USiabzLl3SDKCCG0mYVYK1ShsmTIOm/ac7f+cNYZHMTE51PXg5YlwSPgrFGfYyRJL5iNwZYB+w4T9wUWIJAAbRitheITiknJAe1DFc=
---

# 部署与启动说明

> 项目：DBA 慢查询诊疗台（数据库原理课程大作业 · 阶段4）
> 版本：0.4.0　技术栈：FastAPI + 标准库 sqlite3 + Vue3(CDN) + BM25 检索
> 本文覆盖：本地启动、云平台部署、环境变量、数据持久化与幂等初始化、自测清单。

---

## 1. 运行形态总览

| 项目 | 说明 |
|---|---|
| 应用进程 | 单进程 ASGI 服务（uvicorn），无独立前端构建步骤 |
| 前端 | `static/` 目录由 FastAPI 直接托管，Vue3 与 highlight.js 走 CDN，hash 路由 |
| 数据库 | SQLite 单文件（默认 `dba_trainer.db`），随应用同机部署 |
| 部署形态 | 单实例 Web 服务；免费计划用实例内临时目录 `/tmp/dba-data` 存库，无持久盘 |
| 知识库 | `data/knowledge/` 下 4 份 Markdown，启动时切分入 `knowledge_chunks` 表 |
| 端口 | 环境变量 `PORT`（云平台自动注入），默认 8000 |
| 健康检查 | `GET /api/health` |

> 设计取舍：课程演示场景写入量极低（单个学习者、几十次提交/提问），SQLite 单文件 + 单实例即可满足，避免引入外部数据库带来的部署成本。

---

## 2. 依赖清单

`requirements.txt` 已按实测版本锁定：

```
fastapi==0.168.3
uvicorn[standard]==0.58.0
pydantic==2.14.4
httpx==0.29.0
```

- 数据库访问全部使用 Python 标准库 `sqlite3`，**未引入 SQLAlchemy / Alembic**；
- 检索为纯标准库实现的 BM25 关键词匹配，**未引入向量库**（Chroma 仅留目录占位）；
- 大模型调用使用 `httpx`，未配置密钥时自动降级，不影响启动。

安装：

```bash
python -m pip install -r requirements.txt
```

Python 版本：本地实测 3.11+，云端镜像使用 `python:3.11-slim`。

---

## 3. 环境变量

| 变量 | 默认值 | 说明 |
|---|---|---|
| `DBA_ENV` | `development`（检测到 `RENDER` 时为 `production`） | 运行环境标识，仅用于健康检查展示与日志 |
| `DBA_DATA_ROOT` | 工程根目录 | 数据根目录。Render 免费计划用 `/tmp/dba-data`（临时可写）；挂持久盘时用 `/var/data` |
| `DBA_DB_PATH` | `<DBA_DATA_ROOT>/dba_trainer.db` | 数据库文件完整路径，优先级高于 `DBA_DATA_ROOT` |
| `HOST` | `0.0.0.0` | 监听地址（`run.py` 本地默认 `127.0.0.1`） |
| `PORT` | `8000` | 监听端口，云平台注入优先 |
| `DBA_RELOAD` | `0` | 是否开启热重载（仅开发用，生产必须为 0） |
| `LLM_API_KEY` | 空 | 大模型密钥；为空则顾问降级为关键词匹配 |
| `LLM_BASE_URL` | `https://api.siliconflow.cn/v1` | OpenAI 兼容接口地址 |
| `LLM_MODEL` | 空 | 模型名，如 `Qwen/Qwen2.5-7B-Instruct` |

工程内提供 `.env.example`，本地复制为 `.env` 即可，`run.py` 会自动加载（不覆盖已存在的系统环境变量）。
`.env` 已被 `.gitignore` 排除，**密钥不进入版本库**。

---

## 4. 本地启动

### 4.1 Windows 一键启动

双击 `start.bat`：自动检测依赖 → 缺失则安装 → 调用 `python run.py` 启动。

### 4.2 命令行启动（推荐）

```bash
python run.py                  # 默认 http://127.0.0.1:8000
python run.py --port 9000      # 临时换端口
python run.py --reload         # 开发热重载
```

### 4.3 直接使用 uvicorn

```bash
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

启动日志会打印三行关键信息：工程目录、数据库绝对路径、可访问地址。

访问 `http://127.0.0.1:8000` 进入工单工作台，`#/report` 为学习报告，`#/advisor` 为 AI 诊断顾问。

---

## 5. 初始化机制（幂等）

启动钩子（`app.py` 的 `lifespan`）每次启动都会执行 `ensure_seed()`，三步均为幂等操作，**重复部署、反复重启不会重复插入数据，也不会清空既有数据**：

| 步骤 | 实现 | 幂等保障 |
|---|---|---|
| 1. 建表 | `db.init_db()` | 全部 DDL 使用 `CREATE TABLE IF NOT EXISTS` / `CREATE INDEX IF NOT EXISTS`，仅补结构不改数据 |
| 2. 灌种子 | `seed_data.seed_all(reset=False)` | 先统计 `work_orders` 行数，非空则直接返回 `skipped`，不执行 DELETE/INSERT |
| 3. 知识库索引 | `rag_service.ensure_index()` | 统计 `knowledge_chunks` 行数，非空则跳过重建；为空才切分入库 |

补充保障：
- 数据库父目录不存在时自动 `os.makedirs`（`db.get_conn()` 内），避免云端挂载点首次为空导致启动失败；
- 知识库索引异常被捕获并打印，**不阻断站点启动**；
- 需要彻底重置数据时，调用 `POST /api/init`（`reset=true`）或删除数据库文件后重启。

数据量基线（种子态）：工单 10 条、执行计划 11 行、干预手段 4 类、知识文档 4 篇（27 个片段）、演示用户 1 个。

---

## 6. 云平台部署

### 6.1 Render 免费计划（Hobby）Blueprint 一键部署 —— 推荐，课程演示用这条

`render.yaml` 已按**免费计划**配置好：`plan: free`、**不含 `disk` 段**、`DBA_DATA_ROOT=/tmp/dba-data`，无需任何改动即可部署。

**第 0 步：把代码推到 GitHub（本地终端在工程根目录执行）**

```bash
git init
git add .
git commit -m "DBA 慢查询诊疗台 阶段4 部署版本"
git branch -M main
git remote add origin https://github.com/<你的用户名>/<仓库名>.git   # 先在 GitHub 网页 New repository 建空仓库
git push -u origin main
```

注意：仓库里**不要**提交 `dba_trainer.db`、`.env`、`__pycache__`（`.gitignore` 已排除）；`render.yaml` 必须位于**仓库根目录**，Render 才能在根目录发现 Blueprint。

**第 1 步：注册并授权 Render**

打开 <https://render.com> → 用 GitHub 账号注册/登录 → 首次进入会请求授权读取仓库，选择 **Only select repositories** 并勾选刚建的仓库。

**第 2 步：新建 Blueprint**

控制台右上角 **New +** → 选 **Blueprint** → 选择上一步的仓库 → 分支填 `main`（若默认已识别可跳过）。

**第 3 步：确认服务清单**

Render 会解析 `render.yaml`，列出待创建服务 `dba-trainer`。确认：

- Instance Type 显示为 **Free**；
- 没有 Disk 项（免费计划不支持持久盘）；
- Build Command 为 `pip install -r requirements.txt`；
- Start Command 为 `uvicorn app:app --host 0.0.0.0 --port $PORT`。

点击 **Apply / Create Resources** 开始创建。

**第 4 步：等构建与首次上线**

页面跳到服务详情，日志依次出现：拉取代码 → `pip install -r requirements.txt` → `Starting service` → `Application startup complete`。首次构建约 2–5 分钟；免费实例闲置后休眠，唤醒时冷启动约 30–60 秒，属于正常现象。

首帧构建日志中应能看到启动钩子输出：建表、种子数据灌入（`seeded` 或 `skipped`）、知识库索引就绪。

**第 5 步：拿到网址并自测**

服务详情页顶部即公网地址，形如：

```
https://dba-trainer-xxxx.onrender.com
```

依次访问：

| 检查项 | 地址 | 预期 |
|---|---|---|
| 健康检查 | `https://dba-trainer-xxxx.onrender.com/api/health` | `status=ok`、`db_exists=true`、`env=production`、`data_root=/tmp/dba-data` |
| 工作台 | `https://dba-trainer-xxxx.onrender.com/` | 统计卡片与 10 条种子工单正常渲染 |
| 学习报告 | `https://dba-trainer-xxxx.onrender.com/#/report` | 闭环进度、得分卡片、顾问使用记录有空态提示 |

**第 6 步（可选）：接入大模型**

服务详情 → **Environment** → 给 `LLM_API_KEY`、`LLM_MODEL`（如 `Qwen/Qwen2.5-7B-Instruct`）填真实值 → 保存后自动重新部署。不填也能跑，顾问自动降级为关键词匹配。

**免费计划限制（务必了解）**

| 限制 | 具体表现 | 对演示的影响 |
|---|---|---|
| 实例闲置 15 分钟休眠 | 下次访问需冷启动 30–60 秒 | 首次打开慢，多刷新几次即可，非故障 |
| 文件系统为临时盘 | 重新部署、休眠唤醒后 `/tmp` 被清空，数据库文件消失 | 数据回到种子基线；启动钩子自动重建，页面不会白屏报错 |
| 每月 750 实例小时 | 单实例基本够用 | 长期挂着不关可能超额 |
| 无持久盘 | 不支持 Disk 挂载 | 无法保留用户提交记录、问答记录 |
| 构建 500 分钟/月 | 单次构建 2–5 分钟 | 反复重部署需注意次数 |

> 免费计划下「数据不持久」是**设计内行为**：演示时先唤醒站点，再做一次完整闭环（提交方案 + 提问），当场展示即可；不要承诺提交记录跨天保留。

### 6.2 Render 手动创建 Web Service（不建 Blueprint 时）

1. New + → **Web Service**，连接仓库；
2. Language 选 **Python 3**，Region 就近（如 Singapore）；
3. Build Command：`pip install -r requirements.txt`；
4. Start Command：`uvicorn app:app --host 0.0.0.0 --port $PORT`；
5. Instance Type 选 **Free**；
6. Environment 页签添加：`PYTHON_VERSION=3.11.9`、`DBA_ENV=production`、`DBA_DATA_ROOT=/tmp/dba-data`；
7. Health Check Path 填 `/api/health`；
8. 部署完成后访问根路径直接进入工单工作台。

### 6.3 需要数据长期保留时：升级到付费档 + 持久盘

免费计划改付费档（starter 及以上）时，在 `render.yaml` 中改两处并重新同步 Blueprint：

```yaml
    plan: starter                 # 原为 free
    envVars:
      - key: DBA_DATA_ROOT
        value: /var/data          # 原为 /tmp/dba-data
    disk:                         # 新增，仅付费档支持
      name: dba-data
      mountPath: /var/data
      sizeGB: 1
```

改完后 Blueprint 会重建服务并挂盘，此后数据库文件跨重启、跨重新部署保留。

### 6.4 其它 PaaS（Heroku / Railway 等）

工程根目录已提供 `Procfile`：

```
web: python -m uvicorn app:app --host 0.0.0.0 --port $PORT
```

平台自动注入 `PORT`，其余环境变量按第 3 节配置（数据目录用平台可写的临时路径）。这类平台默认文件系统同样为临时盘，未挂卷时重启丢数据，种子会自动重灌。

### 6.5 Docker 容器部署

工程根目录提供 `Dockerfile`（python:3.11-slim 基础镜像），容器内数据目录为 `/var/data`，已声明为数据卷。

```bash
docker build -t dba-trainer .
docker run -d -p 8000:8000 -v dba:/var/data dba-trainer
```

## 7. 数据持久化与初始化幂等

- 路径优先级：`DBA_DB_PATH` > `DBA_DATA_ROOT/dba_trainer.db` > 工程根目录 `dba_trainer.db`。
- 首次连接自动创建父目录，避免云挂载点为空时启动失败。
- 建表：`CREATE TABLE IF NOT EXISTS`，重复执行无副作用。
- 种子：`seed_all(reset=False)` 仅在工单表为空时灌入，已有数据直接跳过。
- 知识索引：`ensure_index()` 仅在片段表为空时切分，非空跳过。
- 重启安全：服务可反复启动，不会重复灌数据；挂盘后数据跨重启保留，**未挂盘（如 Render 免费计划）重启会重新灌种子**，页面回到演示基线。
- 免费计划数据路径：`DBA_DATA_ROOT=/tmp/dba-data` → 实际库文件 `/tmp/dba-data/dba_trainer.db`。该目录随实例重建，无需手动创建，`db.get_conn()` 会自动 `os.makedirs`。
- 免费计划「首次访问自动建库」的完整链路：进程启动 → `lifespan` 调 `ensure_seed()` → `init_db()` 建表 → 工单表为空则灌 10 条种子 → 片段表为空则切分 4 篇知识库 → 站点就绪。整个过程无需人工执行任何命令。

## 8. 上线自测清单

1. 访问 `/api/health`，确认 `status=ok`、`db_exists=true`、`env=production`。
2. 访问 `/`，确认工作台统计卡片与工单列表正常渲染。
3. 打开 `#/report`，确认闭环进度条、得分卡片、顾问使用记录三块均有数据或空态提示。
4. 在 `#/workshop/1` 提交一次方案，确认报告页统计随之变化。
5. 在服务详情页点 **Manual Deploy → Clear build cache & deploy**（或等实例休眠后唤醒）再访问 `/api/health`，免费计划下应仍为 `status=ok`、`db_exists=true`，工作台种子数据重新出现——即验证「重启后自动重建」。
6. 若已提交过方案，重启后报告页数据回到基线（闭环 0/10），属免费计划预期行为。

## 9. 故障排查

- 启动报 `unable to open database file`：数据目录不可写。免费计划须为 `/tmp/dba-data`（不要写成 `/tmp` 下的只读位置或挂盘路径 `/var/data`）；若用了 `/var/data` 却没挂盘，同样会失败。
- 首次访问卡住或 502/超时：免费实例休眠中，冷启动需 30–60 秒，等待后刷新即可。
- 部署失败提示不支持磁盘：`render.yaml` 里仍残留 `disk` 段而实例是 `plan: free`，删掉 `disk` 段并把 `DBA_DATA_ROOT` 改为 `/tmp/dba-data`。
- 数据"自己变回初始状态"：免费计划临时盘被重置，启动钩子重灌了种子，属预期；需要保留数据请按 6.3 升级付费档挂盘。
- 页面空白但接口 200：静态资源被 CDN 拦截，检查 Vue3 与 highlight.js 外链可达性。
- 顾问回答为降级模式：未配置 `LLM_API_KEY`，按关键词匹配返回，属预期降级。
- 端口不通：平台注入 `PORT` 时勿再写死 8000，直接用 `$PORT` 启动。
*（内容由AI生成，仅供参考）*
