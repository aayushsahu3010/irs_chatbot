FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-hin tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY disaster_requirements.txt .
RUN pip install --no-cache-dir -r disaster_requirements.txt
COPY disaster_app ./disaster_app
COPY rackroom_integration/rackroom.py rackroom_integration/rackroom_config.py ./rackroom_integration/
RUN useradd --create-home --uid 10001 app && install -d -o app -g app /app/disaster-data
USER app
ENV DISASTER_STORAGE=/app/disaster-data DISASTER_OCR_COMMAND=tesseract PYTHONUNBUFFERED=1
CMD ["gunicorn","--bind","0.0.0.0:5050","--workers","2","--threads","4","--timeout","90","disaster_app.web:create_app()"]
