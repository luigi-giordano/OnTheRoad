"""POST /ask: una domanda all'agente online (solo tool di lettura)."""

import asyncio
import logging
import time
import uuid

from agents import Runner, SQLiteSession
from agents.exceptions import MaxTurnsExceeded
from fastapi import APIRouter, Depends, HTTPException
from openai import APIConnectionError, APIError, InternalServerError, RateLimitError

from agente import agente_online, con_critico
from api.models.domande import DomandaIn, RispostaOut
from api.sicurezza import limita_richieste, richiedi_password
from config import CONFIG
from strumenti import carica_itinerario

# Ordine: prima la password, poi il limite.
router = APIRouter(dependencies=[Depends(richiedi_password), Depends(limita_richieste)])
log = logging.getLogger("api.domande")


def _nomi_tool(risultati) -> list[str]:
    """Nomi dei tool chiamati in tutti i giri, nell'ordine."""
    nomi = []
    for r in risultati:
        for item in r.new_items:
            if item.type == "tool_call_item":
                nomi.append(getattr(item.raw_item, "name", None) or item.raw_item.type)
    return nomi


def _token(risultati) -> tuple[int, int]:
    """Token dei giri dell'agente (generazione e revisioni). La chiamata del
    critico LLM non è inclusa: valuta() restituisce solo la Critica."""
    entrata = sum(r.context_wrapper.usage.input_tokens for r in risultati)
    uscita = sum(r.context_wrapper.usage.output_tokens for r in risultati)
    return entrata, uscita


async def _esegui(domanda: str, sessione, risultati: list):
    risultato = await Runner.run(
        agente_online, domanda, session=sessione, max_turns=CONFIG["max_turns"]
    )
    risultati.append(risultato)
    return await con_critico(
        domanda, risultato, sessione,
        agente_usato=agente_online, approvazioni=False, registro=risultati,
    )


@router.post("/ask", response_model=RispostaOut)
async def ask(dati: DomandaIn) -> RispostaOut:
    inizio = time.perf_counter()
    risultati: list = []
    esito = "errore"  # se esce un'eccezione non prevista
    try:
        if dati.sessione:
            sessione = SQLiteSession(dati.sessione, str(CONFIG["sessioni_db"]))
        else:
            # In memoria: serve al critico (legge le fonti dalla sessione), non resta nulla.
            sessione = SQLiteSession(uuid.uuid4().hex)
        risposta = await asyncio.wait_for(
            _esegui(dati.domanda, sessione, risultati), CONFIG["api_timeout"]
        )
        esito = "ok"
    except (APIConnectionError, RateLimitError, InternalServerError):
        esito = "503"
        raise HTTPException(503, "Il servizio non è raggiungibile al momento. Riprova tra poco.")
    except (asyncio.TimeoutError, MaxTurnsExceeded):
        esito = "504"
        raise HTTPException(504, "La risposta ha richiesto troppo tempo. Riprova.")
    except APIError:
        # Es. AuthenticationError: dettagli solo nel log del server (mai il testo della domanda).
        esito = "500"
        log.exception("errore OpenAI")
        raise HTTPException(500, "Errore interno del servizio.")
    finally:
        entrata, uscita = _token(risultati)
        log.info(
            "ask durata=%.2fs tool=%s token_in=%d token_out=%d esito=%s",
            time.perf_counter() - inizio, _nomi_tool(risultati), entrata, uscita, esito,
        )

    # Controllo nel codice: un id inventato dal modello non esce dall'API.
    validi = [i for i in risposta.itinerari if carica_itinerario(i) is not None]
    return RispostaOut(
        testo=risposta.testo, itinerari=validi,
        tool=_nomi_tool(risultati), token_input=entrata, token_output=uscita,
    )
