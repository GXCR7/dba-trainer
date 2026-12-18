# -*- coding: utf-8 -*-
"""本地一键启动脚本：读取 .env → 幂等初始化 → 启动 uvicorn。

用法：
    python run.py                 # 默认 127.0.0.1:8000
    python run.py --port 9000     # 临时换端口
    python run.py --reload        # 开发热重载

云端不需要本脚本，直接：
    uvicorn app:app --host 0.0.0.0 --port $PORT
"""

import argparse
import os
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def load_dotenv(path: str) -> None:
    """极简 .env 解析：KEY=VALUE，忽略注释与空行，已存在的环境变量不覆盖。"""
    if not os.path.isfile(path):
        return
    with open(path, "r", encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value


def main() -> int:
    sys.path.insert(0, BASE_DIR)
    load_dotenv(os.path.join(BASE_DIR, ".env"))

    parser = argparse.ArgumentParser(description="DBA 慢查询诊疗台 本地启动")
    parser.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    parser.add_argument("--reload", action="store_true", help="开发模式热重载")
    args = parser.parse_args()

    import uvicorn

    import config

    print("[run] 工程目录：%s" % BASE_DIR)
    print("[run] 数据库：%s" % config.DB_PATH)
    print("[run] 访问地址：http://%s:%s" % (args.host, args.port))
    uvicorn.run("app:app", host=args.host, port=args.port, reload=args.reload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
