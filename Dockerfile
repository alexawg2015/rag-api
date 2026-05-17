FROM python:3.11-slim

WORKDIR /app

# Спочатку встановлюємо torch CPU-only
RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu

# Потім решту залежностей
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN mkdir -p cache logs data
RUN python scripts/index.py

EXPOSE 8080
CMD ["uvicorn", "app.main:app_api", "--host", "0.0.0.0", "--port", "8080"]