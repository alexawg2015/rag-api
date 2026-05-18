FROM python:3.11-slim

WORKDIR /app

RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN mkdir -p cache logs data

# Індексація не потрібна — дані вже в Qdrant Cloud
# При потребі переіндексувати: POST /index/rebuild з demo-enterprise ключем

EXPOSE 8080
CMD ["uvicorn", "app.main:app_api", "--host", "0.0.0.0", "--port", "8080"]