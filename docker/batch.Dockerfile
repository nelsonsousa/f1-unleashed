ARG PYTHON_IMAGE=python:3.13-slim
ARG NODE_IMAGE=node:22-slim

FROM ${NODE_IMAGE} AS node

FROM ${PYTHON_IMAGE}

RUN apt-get update \
    && apt-get install -y --no-install-recommends git curl tar ca-certificates libstdc++6 libcairo2 build-essential ffmpeg \
    && rm -rf /var/lib/apt/lists/* \
    && git config --system safe.directory '*'

COPY --from=node /usr/local/bin/node /usr/local/bin/node

COPY requirements.txt requirements-dev.txt /tmp/req/
RUN mkdir -p /opt/batch \
    && pip install --no-cache-dir -r /tmp/req/requirements.txt -r /tmp/req/requirements-dev.txt \
    && cd /tmp/req && sha256sum requirements.txt requirements-dev.txt > /opt/batch/req.sha256

COPY docker/batch/ /opt/batch/

ARG BUILD_ID=unknown
ENV BATCH_DIR=/opt/batch \
    F1_BATCH_BUILD_ID=${BUILD_ID} \
    HOME=/work \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN useradd --create-home --uid 1000 tester \
    && mkdir -p /work /out \
    && chmod 1777 /work \
    && chown tester:tester /out \
    && chmod +x /opt/batch/entrypoint.sh
USER tester

ENTRYPOINT ["/opt/batch/entrypoint.sh"]
