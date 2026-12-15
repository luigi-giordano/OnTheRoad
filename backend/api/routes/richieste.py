"""POST /richieste: richiesta di un pacchetto dal modulo della pagina Offerte.

Pubblica (niente password) ma con rate limit per IP, contatore separato da /ask.
La richiesta si salva 'in_attesa': la approva un operatore (non l'utente, non il modello).
"""

from fastapi import APIRouter, Depends, HTTPException

from api.models.richieste import RichiestaCreata
from api.sicurezza import limita_pacchetti
from modelli import Richiesta
from strumenti import ItinerarioInesistente, metti_in_coda

router = APIRouter(dependencies=[Depends(limita_pacchetti)])


@router.post("/richieste", response_model=RichiestaCreata, status_code=201)
def crea_richiesta(richiesta: Richiesta) -> RichiestaCreata:
    try:
        numero, prezzo = metti_in_coda(richiesta)
    except ItinerarioInesistente:
        raise HTTPException(404, "L'itinerario richiesto non esiste.")
    return RichiestaCreata(
        numero=numero, stato="in_attesa", pacchetto=richiesta.package, prezzo_eur=prezzo
    )
