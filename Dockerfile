FROM node:24-slim AS web
WORKDIR /web
COPY app/package.json app/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY app/ ./
RUN npm run build

FROM python:3.11-slim
WORKDIR /srv
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 BIND_HOST=0.0.0.0 WEB_DIR=/srv/web STORAGE_DIR=/data
COPY backend/requirements.txt ./
RUN grep -v '^pytest' requirements.txt > prod.txt && pip install --no-cache-dir -r prod.txt
COPY backend/run.py ./
COPY backend/app ./app
COPY --from=web /web/dist ./web
EXPOSE 8000 8001
CMD ["python", "run.py"]
