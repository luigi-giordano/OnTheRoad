# Sito statico. Contesto di build: frontend/
#   docker build -t ontheroad-sito --build-arg API_URL=https://api.esempio.it frontend
FROM nginxinc/nginx-unprivileged:1.29-alpine

ARG API_URL=http://127.0.0.1:8000

COPY --chown=101:101 . /usr/share/nginx/html/

# config.js: una sola riga, con l'URL dell'API. Il valore deve essere un URL semplice
# (niente virgolette): altrimenti la build fallisce invece di rompere il JavaScript.
USER root
RUN echo "$API_URL" | grep -Eq '^https?://[A-Za-z0-9._-]+(:[0-9]+)?(/[A-Za-z0-9._~/-]*)?$' \
    || { echo "API_URL non valido: $API_URL" >&2; exit 1; } ; \
    printf 'window.ONTHEROAD_CONFIG = { API_URL: "%s" };\n' "$API_URL" > /usr/share/nginx/html/config.js \
    && chown 101:101 /usr/share/nginx/html/config.js
USER 101

# nginx-unprivileged ascolta sulla 8080 (un utente non root non può usare la 80)
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=3s --retries=3 \
    CMD wget -q -O /dev/null http://127.0.0.1:8080/ || exit 1
