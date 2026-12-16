#!/bin/sh
# Prepara /data (su Fly il volume arriva di proprietà di root) e poi lancia il
# comando come utente 10001, con exec: il comando diventa il processo 1.
set -e

if [ "$(id -u)" = "0" ]; then
    mkdir -p "$(dirname "$SESSIONI_DB")" "$(dirname "$RICHIESTE_DB")" "$CHROMA_DIR"
    chown -R 10001:10001 /data
    exec setpriv --reuid=10001 --regid=10001 --init-groups "$@"
fi
exec "$@"
