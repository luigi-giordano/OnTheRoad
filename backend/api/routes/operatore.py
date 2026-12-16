"""Backoffice dell'operatore: elenco e approvazione/rifiuto delle richieste.

Unico modo online per portare una richiesta da 'in_attesa' ad 'approvata' o 'rifiutata'.
Ordine delle dipendenze: prima il limite (conta anche le password sbagliate), poi la password.
"""

import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException

from api.models.operatore import AzioneOperatore, RichiestaElenco, RispostaAzione
from api.sicurezza import limita_operatore, richiedi_admin
from strumenti import (
    RichiestaGiaGestita,
    RichiestaNonTrovata,
    cambia_stato,
    elenco_richieste,
    leggi_richiesta,
)
from trello_mcp import card_per_approvazione

router = APIRouter(
    prefix="/operatore", dependencies=[Depends(limita_operatore), Depends(richiedi_admin)]
)
log = logging.getLogger("operatore")


def _esito_card(card: str | None) -> str:
    """Categoria per il log (il testo libero dell'esito resta fuori dai log)."""
    if card is None:
        return "-"
    if card.startswith("card creata"):
        return "creata"
    if card.startswith("card già presente"):
        return "gia_presente"
    return "non_creata"


@router.get("/richieste", response_model=list[RichiestaElenco])
def elenca(stato: Literal["in_attesa", "approvata", "rifiutata"] = "in_attesa"):
    return elenco_richieste(stato)


@router.post("/richieste/{numero}", response_model=RispostaAzione)
async def agisci(numero: int, dati: AzioneOperatore) -> RispostaAzione:
    nuovo = "approvata" if dati.azione == "approva" else "rifiutata"
    try:
        cambia_stato(numero, nuovo, dati.motivo)
    except RichiestaNonTrovata:
        log.info("operatore numero=%d azione=%s esito=404 card=-", numero, dati.azione)
        raise HTTPException(404, "Richiesta non trovata.")
    except RichiestaGiaGestita:
        log.info("operatore numero=%d azione=%s esito=409 card=-", numero, dati.azione)
        raise HTTPException(409, "La richiesta è già stata gestita.")

    card = None
    if nuovo == "approvata":
        r = leggi_richiesta(numero)
        card = await card_per_approvazione(
            numero, r["itinerario_titolo"], r["pacchetto"], r["prezzo_eur"],
            r["nome"], r["email"], r["messaggio"],
        )
    log.info(
        "operatore numero=%d azione=%s esito=%s card=%s",
        numero, dati.azione, nuovo, _esito_card(card),
    )
    return RispostaAzione(numero=numero, stato=nuovo, motivo=dati.motivo, card=card)
