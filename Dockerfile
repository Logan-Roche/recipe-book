# Small official Python image, same minor version as local dev (3.12).
FROM python:3.12-slim

# Don't write .pyc files; print logs immediately (so Cloud Run shows them).
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /srv

# Install dependencies first, in their own layer. Docker caches this layer,
# so rebuilding after a code change skips the slow pip install.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Then copy the app code.
COPY app/ app/

# Run as a normal user, not root.
RUN useradd --create-home appuser
USER appuser

# Cloud Run tells the container which port to listen on via $PORT (8080).
# Shell form so ${PORT} is expanded; `exec` makes uvicorn the main process
# so it receives Cloud Run's shutdown signal directly.
CMD exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8080}
