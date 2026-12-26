FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DOC_OUT=/output
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt && \
    useradd --create-home --uid 10001 worker && mkdir /output && chown worker:worker /output
COPY *.py sample.json ./
USER worker
ENTRYPOINT ["python", "cli.py"]
CMD ["worker"]
