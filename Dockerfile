# Built once on a machine with internet access. The saved image needs nothing from the network.
# It holds Python, the portal and the few libraries they use. It has no shell, no pip and no
# package manager, so flaws found in those can't affect the portal.

# 1. Download the portal's Python packages. pip stays behind in this stage.
FROM python:3.13-alpine AS packages
COPY requirements.txt .
RUN pip install --no-cache-dir --disable-pip-version-check --root-user-action=ignore \
      --only-binary :all: --target /packages -r requirements.txt && rm -rf /packages/bin

# 2. Take out everything the portal never uses.
FROM python:3.13-alpine AS system
RUN adduser -D -H -u 10001 portal && mkdir /data && chown portal:portal /data \
 && apk add --no-network --virtual .portal-needs libcrypto3 libffi libssl3 zlib tzdata alpine-baselayout-data alpine-release
# No shell from here on: apk removes it, along with itself, SQLite and the rest.
RUN ["apk", "del", "--no-network", "--no-scripts", ".python-rundeps", "alpine-baselayout", "alpine-keys", "apk-tools", "busybox", "ca-certificates", "musl-utils"]
COPY docker/trim.py /trim.py
RUN ["python", "/trim.py"]
COPY --from=packages /packages /usr/local/lib/python3.13/site-packages

# 3. Start from nothing, so the removed files aren't left in an earlier layer.
FROM scratch
COPY --from=system / /
ENV PATH=/usr/local/bin:/usr/bin:/bin LANG=C.UTF-8 PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DATA_FOLDER=/data PORT=8080
WORKDIR /app
COPY app.py .
COPY portal portal
USER portal
VOLUME /data
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s CMD ["python", "-c", "import os, socket; socket.create_connection(('127.0.0.1', int(os.environ['PORT'])), 3).close()"]
ENTRYPOINT ["python", "app.py"]
