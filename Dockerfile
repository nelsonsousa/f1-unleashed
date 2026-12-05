FROM python:3.13-slim-trixie

WORKDIR /f1unleashed

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential curl ffmpeg \
        python3-gi gir1.2-glib-2.0 gir1.2-gtk-3.0 libgtk-3-0 \
        gir1.2-webkit2-4.1 libwebkit2gtk-4.1-0 \
        xvfb x11vnc novnc websockify \
        dbus-x11 at-spi2-core \
        gdb libc6-dbg tini \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt requirements-build.txt ./

RUN python3.13 -m venv --system-site-packages venv \
    && venv/bin/python -m pip install --no-cache-dir --upgrade pip \
    && venv/bin/python -m pip install --no-cache-dir -r requirements.txt \
    && SITE_PKGS="$(venv/bin/python -c 'import site; print(site.getsitepackages()[0])')" \
    && ln -s /usr/lib/python3/dist-packages/gi "$SITE_PKGS/gi"

COPY . .
RUN venv/bin/python -m pip install --no-cache-dir -r requirements-build.txt \
    && venv/bin/python -m app.processing.projection_kernel --force --check \
    && venv/bin/python -m pip uninstall -y ziglang

COPY docker-entrypoint.sh /f1unleashed/docker-entrypoint.sh
RUN chmod +x /f1unleashed/f1unleashed.sh /f1unleashed/docker-entrypoint.sh

ENV HOST=0.0.0.0 \
    PORT=1950 \
    F1UNLEASHED_DATA_HOME=/f1unleashed-data \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONFAULTHANDLER=1 \
    DEBUGINFOD_URLS=https://debuginfod.debian.net \
    PYTHONUNBUFFERED=1

RUN useradd --create-home --uid 1000 f1unleashed \
    && mkdir -p /f1unleashed-data \
    && chown -R f1unleashed:f1unleashed /f1unleashed /f1unleashed-data
USER f1unleashed

VOLUME ["/f1unleashed-data"]
EXPOSE 1950

ENTRYPOINT ["/usr/bin/tini", "--", "/f1unleashed/docker-entrypoint.sh"]
