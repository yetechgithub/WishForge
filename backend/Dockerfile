FROM python:3.11-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

COPY frontend/ frontend/
COPY backend/server.py backend/server.py
COPY backend/admin/ backend/admin/
COPY database/schema.sql database/schema.sql

ENTRYPOINT ["python3", "backend/server.py"]
