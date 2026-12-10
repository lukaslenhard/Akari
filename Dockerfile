# Akari 灯 – Web-App mit Ordner-Überwachung. Datenbank: PostgreSQL (siehe docker-compose.yml).
ARG PYTHON_IMAGE=python:3.13-slim
FROM ${PYTHON_IMAGE}

# 1 = Claude Code mitinstallieren (Ausfüllen über das Claude-Abo, braucht CLAUDE_CODE_OAUTH_TOKEN)
ARG CLAUDE_CODE=1

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HOME=/home/akari \
    AKARI_DATA=/data \
    AKARI_ROOT=/data/ablage

# LibreOffice (ohne GUI) wandelt Word/PowerPoint/Excel in PDF um; DejaVu ist die Schrift der Antworten.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      libreoffice-writer-nogui libreoffice-impress-nogui libreoffice-calc-nogui libreoffice-draw-nogui \
      fonts-dejavu-core fonts-liberation ca-certificates \
 && if [ "$CLAUDE_CODE" = "1" ]; then \
      apt-get install -y --no-install-recommends nodejs npm \
      && npm install -g @anthropic-ai/claude-code \
      && npm cache clean --force; \
    fi \
 && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --uid 1000 --shell /usr/sbin/nologin akari \
 && mkdir -p /data/ablage && chown -R akari:akari /data
COPY contrib/docker-entrypoint.sh /usr/local/bin/akari-entrypoint

WORKDIR /app
COPY pyproject.toml README.md ./
COPY akari ./akari
RUN pip install ".[postgres]"

# Der Einstieg wechselt sofort auf PUID:PGID (Standard 1000:1000) – die App läuft nie als root.
VOLUME ["/data"]
EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8765/healthz', timeout=4).status == 200 else 1)"

ENTRYPOINT ["akari-entrypoint"]
CMD ["akari", "serve", "--host", "0.0.0.0", "--port", "8765", "--watch"]
