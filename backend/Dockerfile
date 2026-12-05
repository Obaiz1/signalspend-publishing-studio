# Publishing Studio API + worker image (same image, different command)
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_DEFAULT_TIMEOUT=120 PIP_RETRIES=10
WORKDIR /app
COPY requirements.lock.txt ./
RUN pip install --no-deps -r requirements.lock.txt
COPY pyproject.toml alembic.ini ./
COPY migrations ./migrations
COPY src ./src
RUN pip install --no-deps -e . \
    && useradd --uid 10004 --create-home --shell /usr/sbin/nologin studio \
    && mkdir -p /data && chown studio:studio /data
USER studio
ENV P4_DATA_DIR=/data
EXPOSE 8004
HEALTHCHECK --interval=15s --timeout=3s --start-period=20s --retries=5 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8004/api/publishing/v1/health/live',timeout=2).status==200 else 1)"
# uvicorn trusts X-Forwarded-For only from FORWARDED_ALLOW_IPS (compose sets it to the frontend container only),
# so per-client rate limits still work behind the Next.js rewrite proxy.
ENV FORWARDED_ALLOW_IPS=127.0.0.1
CMD ["uvicorn", "publishing_studio.main:app", "--host", "0.0.0.0", "--port", "8004", "--proxy-headers"]
