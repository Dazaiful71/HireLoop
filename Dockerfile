# Single-image deploy (Render, Railway, Fly, any Docker host): one service serves the API, the
# WebSocket board and the built React app. Local development uses docker-compose.yml instead.

# 1. Build the React app.
FROM node:22-alpine AS frontend
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ .
RUN npm run build

# 2. API image with Tesseract (OCR for photographed resumes) and the built frontend.
FROM python:3.11-slim
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/app ./app
COPY backend/start.sh ./start.sh
COPY --from=frontend /frontend/dist ./static

ENV STATIC_DIR=/app/static \
    UPLOAD_DIR=/data/uploads \
    PORT=8000
EXPOSE 8000
CMD ["sh", "./start.sh"]
