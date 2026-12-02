# beni-gateway image. Build context is app/ (see app/deploy/docker-compose.yml) so the PWA build
# (app/web/dist) is baked in and served at /.
# pinned: the exact Python and Debian, by digest (a rebuild can't silently pick up a new base)
FROM python:3.14.10-slim-trixie@sha256:9aaa474097d094040649f2162a627c0049b408f52138d980916788d80f04802f

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 ORT_DISABLE_TELEMETRY=1 \
    BENI_GATEWAY_BIND=0.0.0.0 BENI_GATEWAY_PORT=8770 \
    BENI_PAIR_FILE=/secrets/pair.json BENI_DATA_DIR=/data BENI_WEB_DIST=/srv/web

WORKDIR /srv/gateway
# ffmpeg decodes the live HEVC stream for /api/snapshot.jpg (the PWA's live view and MCP beni_look).
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
# Local wake-word model for the brain (beni/kws.py, "Beni Beni"): Vosk small English (Apache-2.0, 41 MB),
# pinned by SHA-256 and kept in its own layer so code changes don't download it again.
ARG VOSK_MODEL=vosk-model-small-en-us-0.15
ARG VOSK_SHA256=30f26242c4eb449f948e42cb302dd7a686cb29a3423a8367f99ff41780942498
RUN python -c "import hashlib, io, urllib.request, zipfile; d = urllib.request.urlopen('https://alphacephei.com/vosk/models/${VOSK_MODEL}.zip', timeout=300).read(); assert hashlib.sha256(d).hexdigest() == '${VOSK_SHA256}', 'vosk model checksum mismatch'; zipfile.ZipFile(io.BytesIO(d)).extractall('/srv/models')" \
 && test -f /srv/models/${VOSK_MODEL}/am/final.mdl
ENV BENI_KWS_MODEL=/srv/models/${VOSK_MODEL}
COPY gateway/requirements.txt gateway/requirements.lock ./
RUN pip install --no-cache-dir -r requirements.txt -c requirements.lock
COPY gateway/beni ./beni
COPY gateway/beni_mcp ./beni_mcp
COPY gateway/server ./server
COPY web/dist /srv/web

RUN useradd --system --uid 10001 beni && mkdir -p /data && chown beni /data
USER beni
EXPOSE 8770
CMD ["python", "-m", "server"]
