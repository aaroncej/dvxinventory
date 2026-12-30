# Built once on a machine with internet access. The saved image needs nothing from the network.
FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DATA_FOLDER=/data PORT=8080
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --disable-pip-version-check --root-user-action=ignore -r requirements.txt \
 && useradd --uid 10001 --no-create-home portal && mkdir /data && chown portal:portal /data
COPY app.py .
COPY portal portal
USER portal
VOLUME /data
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s CMD ["python", "-c", "import os, socket; socket.create_connection(('127.0.0.1', int(os.environ['PORT'])), 3).close()"]
ENTRYPOINT ["python", "app.py"]
