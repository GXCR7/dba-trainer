# -*- coding: utf-8 -*-
"""全局配置：路径常量、评分阈值、表列字典、LLM 配置、运行环境适配（阶段4）。"""

import os

# ---------- 版本与运行环境 ----------
APP_VERSION = "0.4.0"
APP_STAGE = "阶段4：报告页闭环 + 云部署就绪"
# development（本地）/ production（云端）
ENV = os.environ.get("DBA_ENV", "production" if os.environ.get("RENDER") else "development")
IS_CLOUD = ENV in ("production", "cloud", "staging") or bool(os.environ.get("RENDER"))

# ---------- 路径 ----------
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
KNOWLEDGE_DIR = os.path.join(DATA_DIR, "knowledge")
CHROMA_DIR = os.path.join(DATA_DIR, "chroma")
STATIC_DIR = os.path.join(BASE_DIR, "static")

# 数据根目录：云部署时指向持久盘（Render Disk 等），本地默认取项目目录
DATA_ROOT = os.path.abspath(os.environ.get("DBA_DATA_ROOT", BASE_DIR))
# 数据库文件路径：显式 DBA_DB_PATH 优先，其次 <DATA_ROOT>/dba_trainer.db
DB_PATH = os.path.abspath(
    os.environ.get("DBA_DB_PATH") or os.path.join(DATA_ROOT, "dba_trainer.db")
)

# ---------- 服务监听（云平台通过 PORT 注入端口） ----------
HOST = os.environ.get("HOST", "0.0.0.0")
try:
    PORT = int(os.environ.get("PORT", "8000"))
except ValueError:
    PORT = 8000
RELOAD = os.environ.get("DBA_RELOAD", "0") == "1"

# ---------- 数据库环境 ----------
DB_VERSION = "MySQL 8.0"

# ---------- 工单状态 ----------
STATUS_PENDING = "pending"
STATUS_PROCESSING = "processing"
STATUS_CLOSED = "closed"

STATUS_LABEL = {
    STATUS_PENDING: "待诊断",
    STATUS_PROCESSING: "处理中",
    STATUS_CLOSED: "已闭环",
}

# ---------- 评分分档 ----------
PASS_SCORE = 85
REVIEW_SCORE = 60

VERDICT_LABEL = {
    "pass": "可直接上线",
    "review": "需 DBA 评审",
    "reject": "打回重做",
}

# ---------- 规则引擎扣分权重 ----------
DEDUCT_LEFTMOST = 25
DEDUCT_FULL_SCAN = 20
DEDUCT_FILESORT = 15
DEDUCT_COVERING = 10
DEDUCT_CARTESIAN = 30
DEDUCT_COMBINATION = 10

MAX_INTERVENTIONS = 3

# ---------- 知识库切分（阶段3使用） ----------
CHUNK_SIZE = 400
CHUNK_MIN_SIZE = 300
CHUNK_OVERLAP = 50
TOP_K = 3

# ---------- 大模型配置（阶段3填充，留空则降级为关键词匹配） ----------
LLM_API_KEY = os.environ.get("LLM_API_KEY", "")
LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "https://api.siliconflow.cn/v1")
LLM_MODEL = os.environ.get("LLM_MODEL", "")
LLM_TIMEOUT = 60

# ---------- 演示用户 ----------
DEMO_USER_ID = 1
DEMO_USERNAME = "trainee_li"

# ---------- 业务表列字典（供前端索引列选择器与规则引擎使用） ----------
TABLE_COLUMNS = {
    "orders": ["id", "user_id", "status", "created_at", "total_amount"],
    "order_items": ["id", "order_id", "product_id", "quantity", "price"],
    "products": ["id", "category_id", "title", "price", "stock", "updated_at"],
    "users": ["id", "phone", "nickname", "level", "created_at"],
}

# 单表数据量（用于扫描行数估算与前端提示）
TABLE_ROWS = {
    "orders": 80000000,
    "order_items": 240000000,
    "products": 1200000,
    "users": 9000000,
}