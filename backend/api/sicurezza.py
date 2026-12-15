"""Sicurezza di /ask: password condivisa (Bearer) e rate limit per IP.

Ordine: prima la password, poi il limite (vedi le dipendenze del router), così chi
non ha la password non consuma il limite di nessuno e non arriva al modello.
"""

import math
import os
import secrets
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

from config import CONFIG

_richieste: defaultdict[str, deque] = defaultdict(deque)
_ultima_pulizia = time.monotonic()


def azzera_limiti() -> None:
    """Svuota lo stato del rate limit (usata dai test)."""
    global _ultima_pulizia
    _richieste.clear()
    _ultima_pulizia = time.monotonic()


def richiedi_password(request: Request) -> None:
    """Header `Authorization: Bearer <password>`; PASSWORD_APP letta a ogni richiesta."""
    attesa = os.environ.get("PASSWORD_APP", "")
    if not attesa:
        # Fail closed: senza password configurata non si entra.
        raise HTTPException(503, "Servizio non configurato.")
    schema, _, token = request.headers.get("Authorization", "").partition(" ")
    valida = schema.lower() == "bearer" and secrets.compare_digest(
        token.strip().encode(), attesa.encode()
    )
    if not valida:
        raise HTTPException(
            401, "Accesso non autorizzato.", headers={"WWW-Authenticate": "Bearer"}
        )


def _ip(request: Request) -> str:
    """Fly-Client-IP è affidabile solo dietro Fly: altrove il client può falsificarlo."""
    ip = request.headers.get("Fly-Client-IP")
    if ip:
        return ip.strip()
    return request.client.host if request.client else "sconosciuto"


def limita_richieste(request: Request) -> None:
    """Finestra scorrevole in memoria: max N domande per IP ogni F secondi."""
    global _ultima_pulizia
    limite = CONFIG["rate_limit_richieste"]
    finestra = CONFIG["rate_limit_finestra"]
    ora = time.monotonic()

    # Pulizia degli IP che non tornano, al massimo una volta per finestra.
    if ora - _ultima_pulizia >= finestra:
        for ip_vecchio in list(_richieste):
            coda = _richieste[ip_vecchio]
            while coda and ora - coda[0] >= finestra:
                coda.popleft()
            if not coda:
                del _richieste[ip_vecchio]
        _ultima_pulizia = ora

    ip = _ip(request)
    coda = _richieste[ip]
    while coda and ora - coda[0] >= finestra:
        coda.popleft()
    if len(coda) >= limite:
        attesa = max(1, math.ceil(finestra - (ora - coda[0])))
        raise HTTPException(
            429,
            "Hai fatto troppe domande. Riprova tra poco.",
            headers={"Retry-After": str(attesa)},
        )
    coda.append(ora)
