# 生产镜像：web（uvicorn）+ MCP HTTP + 推送常驻都复用这一个镜像
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# tantivy / mysql-connector 都是 wheel，不需要编译工具链
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY config ./config
COPY docs ./docs

# 日志与备份目录（compose 里挂出来）
RUN mkdir -p /app/log

EXPOSE 8000 8765

CMD ["python", "-m", "app.main", "serve", "--host", "0.0.0.0", "--port", "8000", "--backend", "mysql"]
