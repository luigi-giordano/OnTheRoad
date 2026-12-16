"""API di OnTheRoad. Da backend/:  uvicorn api.main:app --reload"""

import asyncio
import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

import documenti
from api.routes import domande, operatore, richieste, salute
from config import CONFIG, prepara_cartelle

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

log = logging.getLogger("api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """All'avvio: cartelle dei dati e indice Chroma (solo se manca). Se l'indice
    non si costruisce l'API parte lo stesso: /health non dipende da OpenAI."""
    prepara_cartelle()
    if not CONFIG["db_path"].exists():
        log.error("itinerari.db manca (%s): esegui crea_db.py", CONFIG["db_path"].name)
    inizio = time.perf_counter()
    try:
        costruito, n_chunk, n_doc = await asyncio.to_thread(documenti.assicura_indice)
        if costruito:
            log.info(
                "indice chroma costruito: %d documenti, %d chunk in %.1fs",
                n_doc, n_chunk, time.perf_counter() - inizio,
            )
        else:
            log.info("indice chroma presente: %d chunk (non ricostruito)", n_chunk)
    except Exception:
        log.exception("indice chroma non disponibile: l'API parte comunque")
    yield


app = FastAPI(title="OnTheRoad API", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=CONFIG["origini_chat"],
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "Authorization"],
    # Senza questo il JS del sito non può leggere i secondi di attesa del 429.
    expose_headers=["Retry-After"],
)
app.include_router(salute.router)
app.include_router(domande.router)
app.include_router(richieste.router)
app.include_router(operatore.router)
