"""Risposta di POST /richieste. Il body in ingresso è il modello Richiesta di modelli.py."""

from typing import Literal

from pydantic import BaseModel


class RichiestaCreata(BaseModel):
    numero: int
    stato: Literal["in_attesa"]
    pacchetto: str
    prezzo_eur: int
