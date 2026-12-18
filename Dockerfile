FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MSOE_BIND_HOST=0.0.0.0 \
    MSOE_BIND_PORT=8000

WORKDIR /app
RUN groupadd --system alan && useradd --system --gid alan --home-dir /app alan

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY alan_platform ./alan_platform
COPY agent_core ./agent_core
COPY gate ./gate
COPY connectors ./connectors
COPY domain_engines ./domain_engines
COPY data ./data

USER alan
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"
CMD ["python3", "-m", "app"]
