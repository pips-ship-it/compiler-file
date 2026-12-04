FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends libreoffice-writer libreoffice-calc libreoffice-impress libreoffice-draw ghostscript fonts-liberation fonts-dejavu && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py index.html ./
ENV PORT=8080
EXPOSE 8080
CMD gunicorn -b 0.0.0.0:$PORT --workers 1 --threads 32 --timeout 1000 app:app
