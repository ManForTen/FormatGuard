FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN grep -E '^(fastapi|pydantic|httpx|uvicorn|prometheus-client|defusedxml|psycopg|python-multipart)(==|\[)' requirements.txt > runtime.txt \
 && pip install --no-cache-dir -r runtime.txt
COPY shared shared
COPY services/format_guard services/format_guard
COPY services/ingestion services/ingestion
COPY services/schema_validator/rules.py services/schema_validator/
USER 10001:10001
HEALTHCHECK --interval=10s --start-period=25s --timeout=4s --retries=4 CMD ["python","-c","import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"]
CMD ["uvicorn","services.ingestion.app:create_app","--factory","--host","0.0.0.0","--port","8000","--timeout-graceful-shutdown","35"]
