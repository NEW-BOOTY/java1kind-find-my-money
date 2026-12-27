# Optional container path - Docker is NOT required to run FIND MY MONEY.
# Copyright (c) Devin B. Royal. All Rights Reserved.
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY fixtures ./fixtures
ENV FMM_HOST=0.0.0.0 FMM_PORT=3000 FMM_DATA_DIR=/data
VOLUME ["/data"]
EXPOSE 3000
CMD ["python", "-m", "app.web.app"]
