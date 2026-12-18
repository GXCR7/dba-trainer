# DBA 慢查询诊疗台 —— 通用容器镜像（可选部署方式）
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DBA_ENV=production \
    DBA_DATA_ROOT=/var/data \
    PORT=8000

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN mkdir -p /var/data
VOLUME ["/var/data"]
EXPOSE 8000

# 启动时自动建表 + 空库灌种子 + 知识库索引（幂等，可重复执行）
CMD ["sh", "-c", "uvicorn app:app --host 0.0.0.0 --port ${PORT}"]
