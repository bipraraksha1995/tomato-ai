FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && mkdir /data && chown 10001 /data
COPY *.py index.html ./
RUN python vectors.py
USER 10001
ENV HOST=0.0.0.0 DB=/data/tomato.db PYTHONUNBUFFERED=1
EXPOSE 8000 8001 8002
CMD ["python","run.py"]
