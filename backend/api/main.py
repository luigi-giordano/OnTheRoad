"""API di OnTheRoad. Da backend/:  uvicorn api.main:app --reload"""

import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api.routes import domande, operatore, richieste, salute
from config import CONFIG

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

app = FastAPI(title="OnTheRoad API")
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
