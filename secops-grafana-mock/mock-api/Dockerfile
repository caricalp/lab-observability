# Mock das APIs de SecOps (Trend Micro Vision One & Palo Alto Cortex XSIAM).
# Somente biblioteca padrao do Python: sem pip install, sem rede na build.
FROM python:3.12-slim

WORKDIR /app
COPY app.py .

ENV MOCK_PORT=8080
EXPOSE 8080

CMD ["python", "-u", "app.py"]
