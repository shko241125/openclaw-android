FROM python:3.11-slim

RUN useradd -m -u 1000 agent
WORKDIR /app

COPY agent/requirements.txt /app/agent/requirements.txt
RUN pip install --no-cache-dir -r /app/agent/requirements.txt

COPY agent /app/agent

RUN mkdir -p /data/memory && chown -R agent:agent /data /app
USER agent

ENV PYTHONUNBUFFERED=1
EXPOSE 8080

CMD ["uvicorn", "agent.main:app", "--host", "0.0.0.0", "--port", "8080"]
