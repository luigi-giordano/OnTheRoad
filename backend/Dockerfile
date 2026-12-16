# Immagine dell'API. Contesto di build: la RADICE del repo (serve requirements.txt).
#   docker build -f backend/Dockerfile -t ontheroad-api .
FROM python:3.14-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    ANONYMIZED_TELEMETRY=False \
    CHROMA_DIR=/data/chroma \
    SESSIONI_DB=/data/sessioni.db \
    RICHIESTE_DB=/data/richieste.db

WORKDIR /app

# pytest non serve nell'immagine
COPY requirements.txt .
RUN grep -vi '^pytest' requirements.txt > /tmp/requirements-api.txt \
    && pip install -r /tmp/requirements-api.txt \
    && rm /tmp/requirements-api.txt

COPY backend/ /app/

# itinerari.db sta nell'immagine (ITINERARI_DB non è impostata: resta in /app/dati)
RUN python crea_db.py

# Il processo gira come 10001, ma si parte da root per preparare /data (vedi lo script).
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid 10001 --no-create-home app \
    && mkdir -p /data && chown 10001:10001 /data \
    && sed -i 's/\r$//' /app/docker-entrypoint.sh \
    && chmod 755 /app/docker-entrypoint.sh

EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=5s --start-period=40s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"]

ENTRYPOINT ["/app/docker-entrypoint.sh"]
# Un solo worker: l'indice si costruisce una volta e i rate limit stanno in memoria.
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
