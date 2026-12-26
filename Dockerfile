FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN useradd --system app && mkdir data && chown app data
COPY backend backend
COPY frontend frontend
USER app
# The host's proxy sets X-Forwarded-For, which the rate limit needs to tell visitors apart.
ENV FORWARDED_ALLOW_IPS=*
CMD ["sh", "-c", "exec uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
