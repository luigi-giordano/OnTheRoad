"""Sicurezza dell'API: password condivisa (Bearer) e rate limit per IP.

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

_limiti: list["LimitePerIp"] = []


class LimitePerIp:
    """Finestra scorrevole in memoria: max N richieste per IP ogni F secondi.

    Ogni istanza ha il proprio contatore (es. /ask e /richieste sono separati)
    e si usa come dipendenza FastAPI. Limite e finestra si leggono da CONFIG
    a ogni richiesta, con le chiavi date alla creazione.
    """

    def __init__(self, chiave_limite: str, chiave_finestra: str, cosa: str = "domande") -> None:
        self.cosa = cosa
        self.chiave_limite = chiave_limite
        self.chiave_finestra = chiave_finestra
        self.richieste: defaultdict[str, deque] = defaultdict(deque)
        self.ultima_pulizia = time.monotonic()
        _limiti.append(self)

    def azzera(self) -> None:
        self.richieste.clear()
        self.ultima_pulizia = time.monotonic()

    def __call__(self, request: Request) -> None:
        limite = CONFIG[self.chiave_limite]
        finestra = CONFIG[self.chiave_finestra]
        ora = time.monotonic()

        # Pulizia degli IP che non tornano, al massimo una volta per finestra.
        if ora - self.ultima_pulizia >= finestra:
            for ip_vecchio in list(self.richieste):
                coda = self.richieste[ip_vecchio]
                while coda and ora - coda[0] >= finestra:
                    coda.popleft()
                if not coda:
                    del self.richieste[ip_vecchio]
            self.ultima_pulizia = ora

        coda = self.richieste[_ip(request)]
        while coda and ora - coda[0] >= finestra:
            coda.popleft()
        if len(coda) >= limite:
            attesa = max(1, math.ceil(finestra - (ora - coda[0])))
            raise HTTPException(
                429,
                f"Hai fatto troppe {self.cosa}. Riprova tra poco.",
                headers={"Retry-After": str(attesa)},
            )
        coda.append(ora)


def azzera_limiti() -> None:
    """Svuota lo stato di tutti i rate limit (usata dai test)."""
    for limite in _limiti:
        limite.azzera()


def richiedi_password(request: Request) -> None:
    """Header `Authorization: Bearer <password>`; PASSWORD_APP letta a ogni richiesta."""
    attesa = os.environ.get("PASSWORD_APP", "")
    if not attesa:
        # Fail closed: senza password configurata non si entra.
        raise HTTPException(503, "Servizio non configurato.")
    _controlla_bearer(request, attesa)


def _controlla_bearer(request: Request, attesa: str) -> None:
    """401 (sempre lo stesso messaggio) se l'header non è `Bearer <attesa>`."""
    schema, _, token = request.headers.get("Authorization", "").partition(" ")
    valida = schema.lower() == "bearer" and secrets.compare_digest(
        token.strip().encode(), attesa.encode()
    )
    if not valida:
        raise HTTPException(
            401, "Accesso non autorizzato.", headers={"WWW-Authenticate": "Bearer"}
        )


def richiedi_admin(request: Request) -> None:
    """Come richiedi_password, con PASSWORD_ADMIN (letta a ogni richiesta).

    Fail closed (503) se manca, è vuota o è uguale a PASSWORD_APP: la password
    della chat non deve mai aprire il backoffice."""
    attesa = os.environ.get("PASSWORD_ADMIN", "")
    chat = os.environ.get("PASSWORD_APP", "")
    if not attesa or secrets.compare_digest(attesa.encode(), chat.encode()):
        raise HTTPException(503, "Servizio non configurato.")
    _controlla_bearer(request, attesa)


def _ip(request: Request) -> str:
    """Fly-Client-IP è affidabile solo dietro Fly: altrove il client può falsificarlo."""
    ip = request.headers.get("Fly-Client-IP")
    if ip:
        return ip.strip()
    return request.client.host if request.client else "sconosciuto"


# /ask (con password) e POST /richieste (pubblico): contatori separati.
limita_richieste = LimitePerIp("rate_limit_richieste", "rate_limit_finestra")
limita_pacchetti = LimitePerIp(
    "rate_limit_pacchetti", "rate_limit_pacchetti_finestra", cosa="richieste"
)
# Backoffice: il limite va PRIMA della password (dipendenze del router), così conta
# anche i tentativi con password sbagliata e ferma la forza bruta.
limita_operatore = LimitePerIp(
    "rate_limit_operatore", "rate_limit_operatore_finestra", cosa="richieste"
)
