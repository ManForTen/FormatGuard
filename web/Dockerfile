FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN grep -E '^(Django|whitenoise|psycopg|httpx)(==|\[)' requirements.txt > runtime.txt \
 && pip install --no-cache-dir -r runtime.txt gunicorn==23.0.0
COPY web web
COPY demo demo
COPY docker/web.sh .
RUN mkdir .runtime && chown 10001:10001 .runtime
USER 10001:10001
HEALTHCHECK --interval=10s --start-period=25s --timeout=4s --retries=4 CMD ["python","-c","import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/login/', timeout=3)"]
CMD ["sh","web.sh"]
