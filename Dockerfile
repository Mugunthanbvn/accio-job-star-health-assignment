# Step 1: build the officer web page
FROM node:22-slim AS web
WORKDIR /web
COPY frontend/package*.json ./
RUN npm ci --no-fund --no-audit
COPY frontend/ ./
RUN npm run build

# Step 2: the app itself
FROM ubuntu:24.04
RUN apt-get update && apt-get install -y --no-install-recommends python3-venv tesseract-ocr && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY backend/requirements.txt backend/
RUN python3 -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir -r backend/requirements.txt
ENV PATH=/opt/venv/bin:$PATH
COPY backend/ backend/
COPY 1797832538736-starr_claims_v1.zip ./
COPY --from=web /web/dist frontend/dist
RUN useradd --create-home app && mkdir /data && chown app /data
USER app
ENV DATA_DIR=/data PORT=8000
WORKDIR /srv/backend
HEALTHCHECK --interval=20s --timeout=5s --start-period=60s CMD ["python3", "-c", "import os,urllib.request as u; u.urlopen('http://localhost:'+os.environ['PORT']+'/api/health')"]
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port $PORT --proxy-headers --forwarded-allow-ips='*'"]
