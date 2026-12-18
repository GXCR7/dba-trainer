# -*- coding: utf-8 -*-
"""DBA 慢查询诊疗台 —— FastAPI 入口。

启动流程：
    1) 注册 orders / workshop / advisor 路由（统一 /api 前缀）
    2) 挂载 static 为站点根目录（SPA，hash 路由）
    3) 启动时执行幂等初始化：建表（IF NOT EXISTS）+ 空库才灌种子 + 知识库空索引才切分
本地运行：python run.py            （自动读 .env，默认 http://127.0.0.1:8000）
生产运行：uvicorn app:app --host 0.0.0.0 --port $PORT
云平台：监听端口取环境变量 PORT，数据库路径取 DBA_DB_PATH / DBA_DATA_ROOT
"""

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

import config
import db
import seed_data
from services import rag_service
from routers import advisor, orders, workshop


def ensure_seed() -> None:
    """幂等初始化：建表 → 空库灌种子 → 知识库为空则切分入库。

    重复启动（含云平台每次部署重启）不会重复插入数据，已有数据保持不变。
    """
    created = not db.db_exists()
    result = seed_data.seed_all(reset=False)
    print("[init] 数据库路径：%s" % config.DB_PATH)
    print("[init] %s：%s" % ("首次初始化" if created else "已存在数据库，执行幂等校验",
                             result.get("message")))
    try:
        info = rag_service.ensure_index()
        print("[init] 知识库：%s（回答模式：%s）"
              % (info.get("message"), rag_service.MODE_LABEL.get(rag_service.llm_mode(), "")))
    except Exception as exc:  # 知识库异常不阻断站点启动
        print("[init] 知识库索引跳过：%s" % exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_seed()
    yield


app = FastAPI(
    title="DBA 慢查询诊疗台",
    description="数据库原理课程项目：电商慢查询诊断——看诊、决策、评分闭环（阶段4：报告页闭环 + 云部署）",
    version=config.APP_VERSION,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(orders.router, prefix="/api")
app.include_router(workshop.router, prefix="/api")
app.include_router(advisor.router, prefix="/api")


@app.get("/api/health", tags=["system"])
def health():
    return {
        "ok": True,
        "app": "dba-trainer",
        "version": config.APP_VERSION,
        "env": config.ENV,
        "db_exists": db.db_exists(),
        "db_path": config.DB_PATH,
        "data_root": config.DATA_ROOT,
        "stage": config.APP_STAGE,
        "advisor_mode": rag_service.llm_mode(),
    }


# 静态目录挂载在最后，避免覆盖 /api 路由；html=True 使 / 直接返回 index.html
if os.path.isdir(config.STATIC_DIR):
    app.mount("/", StaticFiles(directory=config.STATIC_DIR, html=True), name="static")
else:  # 兜底提示，避免静默 404
    @app.get("/")
    def _missing_static():
        return JSONResponse(
            status_code=500,
            content={"detail": "static 目录不存在：%s" % config.STATIC_DIR},
        )


if __name__ == "__main__":
    import uvicorn

    print("[run] 监听 http://%s:%s（环境：%s）" % (config.HOST, config.PORT, config.ENV))
    uvicorn.run("app:app", host=config.HOST, port=config.PORT, reload=config.RELOAD)