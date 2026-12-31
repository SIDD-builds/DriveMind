FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATA_DIR=/srv/data
WORKDIR /srv
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/* && useradd --create-home runner \
    && mkdir -p /srv/data && chown runner:runner /srv/data
COPY requirements.txt requirements-demo.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
COPY sample_docs sample_docs
USER runner
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
