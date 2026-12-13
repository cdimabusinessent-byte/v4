# Web/API tier only. The MT5 worker stays a native Windows process:
# the MetaTrader5 package needs a Windows terminal and a desktop session.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DEFAULT_TIMEOUT=300 \
    PIP_RETRIES=10

WORKDIR /app

COPY requirements.txt ./
# The BuildKit cache mount keeps finished wheels, so a retried build
# continues where the last one stopped on a slow link.
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install -r requirements.txt

COPY . .

# Alembic runs from the project root, so keep /app as the working directory.
EXPOSE 7860

# No curl in the image: the health check uses the Python standard library.
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:7860/health', timeout=4)"]

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "7860"]
