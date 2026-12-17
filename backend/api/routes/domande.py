"""POST /ask e POST /ask/stream: una domanda all'agente online.

/ask risponde in JSON a risposta completa; /ask/stream manda gli stessi dati come Server-Sent
Events (stati dei tool, testo man mano, poi la risposta finale dopo il critico)."""

import asyncio
import logging
import time
import uuid

from agents import Runner, SQLiteSession
from agents.exceptions import MaxTurnsExceeded
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from openai import APIConnectionError, APIError, InternalServerError, RateLimitError

from agente import agente_online, con_critico
from api.models.domande import DomandaIn, RispostaFine, RispostaOut
from api.sicurezza import limita_richieste, richiedi_password
from api.sse import (
    APERTURA,
    ETICHETTA_CRITICO,
    KEEPALIVE,
    EstrattoreTesto,
    etichetta_tool,
    evento,
    cambiata_dal_critico,
)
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
            "ask durata=%.2fs tool=%s token_in=%d token_out=%d esito=%s stream=0",
            time.perf_counter() - inizio, _nomi_tool(risultati), entrata, uscita, esito,
        )

    # Controllo nel codice: un id inventato dal modello non esce dall'API.
    validi = [i for i in risposta.itinerari if carica_itinerario(i) is not None]
    return RispostaOut(
        testo=risposta.testo, itinerari=validi,
        tool=_nomi_tool(risultati), token_input=entrata, token_output=uscita,
    )


def _sessione(dati: DomandaIn) -> SQLiteSession:
    if dati.sessione:
        return SQLiteSession(dati.sessione, str(CONFIG["sessioni_db"]))
    # In memoria: serve al critico (legge le fonti dalla sessione), non resta nulla.
    return SQLiteSession(uuid.uuid4().hex)


async def _produci(domanda: str, sessione, risultati: list, coda: asyncio.Queue, corsa: list) -> None:
    """Esegue il run in streaming e mette gli eventi in coda come (nome, dati).
    Ogni esito (anche un errore) finisce in coda come "fine" o "errore"."""
    try:
        async with asyncio.timeout(CONFIG["api_timeout"]):
            risultato = Runner.run_streamed(
                agente_online, domanda, session=sessione, max_turns=CONFIG["max_turns"]
            )
            corsa.append(risultato)
            risultati.append(risultato)
            estrattore = EstrattoreTesto()
            async for ev in risultato.stream_events():
                if ev.type == "raw_response_event":
                    if ev.data.type == "response.created":
                        estrattore = EstrattoreTesto()  # nuovo turno del modello
                    elif ev.data.type == "response.output_text.delta":
                        pezzo = estrattore.alimenta(ev.data.delta)
                        if pezzo:
                            coda.put_nowait(("delta", {"testo": pezzo}))
                elif ev.type == "run_item_stream_event" and ev.name == "tool_called":
                    nome = getattr(ev.item.raw_item, "name", None)
                    coda.put_nowait(("stato", {"messaggio": etichetta_tool(nome)}))

            risposta = risultato.final_output
            streamato = risposta.testo  # con_critico può modificare risposta.testo in place
            if CONFIG["critico"]:
                coda.put_nowait(("stato", {"messaggio": ETICHETTA_CRITICO}))
            risposta = await con_critico(
                domanda, risultato, sessione,
                agente_usato=agente_online, approvazioni=False, registro=risultati,
            )
        # Controllo nel codice: un id inventato dal modello non esce dall'API.
        validi = [i for i in risposta.itinerari if carica_itinerario(i) is not None]
        entrata, uscita = _token(risultati)
        fine = RispostaFine(
            testo=risposta.testo, itinerari=validi, tool=_nomi_tool(risultati),
            token_input=entrata, token_output=uscita,
            corretto=cambiata_dal_critico(streamato, risposta.testo),
        )
        coda.put_nowait(("fine", fine.model_dump()))
    except (APIConnectionError, RateLimitError, InternalServerError):
        coda.put_nowait(("errore", {
            "codice": 503, "messaggio": "Il servizio non è raggiungibile al momento. Riprova tra poco.",
        }))
    except (TimeoutError, MaxTurnsExceeded):
        coda.put_nowait(("errore", {
            "codice": 504, "messaggio": "La risposta ha richiesto troppo tempo. Riprova.",
        }))
    except Exception:
        # Dettagli solo nel log del server (mai il testo della domanda).
        log.exception("errore in /ask/stream")
        coda.put_nowait(("errore", {"codice": 500, "messaggio": "Errore interno del servizio."}))


async def _flusso(domanda: str, sessione):
    """Il corpo SSE. Il run gira in un task a parte e passa dalla coda: il generatore può così
    emettere un keep-alive quando non arriva nulla. Se il client se ne va il generatore viene
    chiuso/cancellato: il run si annulla e il log dice esito=annullato."""
    inizio = time.perf_counter()
    risultati: list = []
    corsa: list = []
    esito = "annullato"  # resta così se il generatore viene chiuso dalla disconnessione
    coda: asyncio.Queue = asyncio.Queue()
    produttore = asyncio.create_task(_produci(domanda, sessione, risultati, coda, corsa))
    try:
        yield APERTURA
        while True:
            try:
                nome, dati = await asyncio.wait_for(coda.get(), CONFIG["sse_keepalive"])
            except asyncio.TimeoutError:
                yield KEEPALIVE
                continue
            if nome == "fine":
                esito = "ok"
            elif nome == "errore":
                esito = str(dati["codice"])
            yield evento(nome, dati)
            if nome in ("fine", "errore"):
                break
    finally:
        if not produttore.done():
            produttore.cancel()
        produttore.add_done_callback(lambda t: t.cancelled() or t.exception())
        for r in corsa:
            if not r.is_complete:
                r.cancel()
        entrata, uscita = _token(risultati)
        log.info(
            "ask durata=%.2fs tool=%s token_in=%d token_out=%d esito=%s stream=1",
            time.perf_counter() - inizio, _nomi_tool(risultati), entrata, uscita, esito,
        )


@router.post("/ask/stream", response_model=None)
async def ask_stream(dati: DomandaIn) -> StreamingResponse:
    """Come /ask, ma in Server-Sent Events. Password, limite e validazione (401/422/429/503)
    sono risposte HTTP normali: girano prima che lo stream si apra."""
    return StreamingResponse(
        _flusso(dati.domanda, _sessione(dati)),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
