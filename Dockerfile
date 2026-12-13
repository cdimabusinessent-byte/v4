# Web/API tier only. The MT5 worker stays a native Windows process:
# the MetaTrader5 package needs a Windows terminal and a desktop session.
#
# The image is portable on purpose:
#   * it listens on $PORT (default 7860), so any host can set its own port;
#   * it runs as a normal user, because some hosts refuse a root container;
#   * it has no host-specific path and no host-specific config baked in.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DEFAULT_TIMEOUT=300 \
    PIP_RETRIES=10 \
    PORT=7860 \
    BIND_HOST=0.0.0.0

WORKDIR /app

COPY requirements.txt ./
# The BuildKit cache mount keeps finished wheels, so a retried build
# continues where the last one stopped on a slow link.
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install -r requirements.txt

COPY . .

# A fixed non-root user. /app stays writable by it, so the SQLite default
# and the output/ folder still work for a quick local run.
RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin beacon \
    && chown -R beacon:beacon /app

USER beacon

# Alembic runs from the project root, so keep /app as the working directory.
EXPOSE 7860

# No curl in the image: the health check uses the Python standard library,
# and it reads the same PORT the server reads.
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/health' % os.environ.get('PORT', '7860'), timeout=4)"]

ENTRYPOINT ["python", "/app/docker/entrypoint.py"]
