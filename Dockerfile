FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py icon.png .
RUN useradd -r -u 1000 app && mkdir /data && chown app /data
USER app
ENV DATA_DIR=/data PORT=8010 PYTHONUNBUFFERED=1
EXPOSE 8010
CMD ["python", "app.py"]
