FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY casebook.py pipeline.py delivery.py reconcile.py verify_api.py ./
COPY schema.sql wallets.json blocks.csv report.json ./
USER 10001:10001
EXPOSE 8765
HEALTHCHECK --interval=15s --timeout=4s --start-period=5s --retries=3 CMD ["python", "-c", "import json, urllib.request as u, sys; sys.exit(json.load(u.urlopen('http://127.0.0.1:8765/health', timeout=2)) != {'status': 'ok'})"]
CMD ["python", "casebook.py", "--serve", "--container"]
