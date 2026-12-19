FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY autopilot ./autopilot
COPY config ./config
COPY scripts ./scripts
COPY evidence/benchmark.json ./evidence/benchmark.json
RUN mkdir -p /app/data /app/reports
CMD ["uvicorn","autopilot.api:app","--host","0.0.0.0","--port","8000"]
