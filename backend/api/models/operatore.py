"""Modelli del backoffice dell'operatore."""

from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class RichiestaElenco(BaseModel):
    numero: int
    creata: str
    itinerario_id: str
    itinerario_titolo: str
    pacchetto: str
    prezzo_eur: int
    nome: str
    email: str
    messaggio: str
    stato: Literal["in_attesa", "approvata", "rifiutata"]
    motivo: str | None


class AzioneOperatore(BaseModel):
    azione: Literal["approva", "rifiuta"]
    motivo: str | None = Field(default=None, max_length=500)

    @field_validator("motivo")
    @classmethod
    def motivo_pulito(cls, v: str | None) -> str | None:
        return (v or "").strip() or None

    @model_validator(mode="after")
    def rifiuto_con_motivo(self):
        if self.azione == "rifiuta" and not self.motivo:
            raise ValueError("il motivo è obbligatorio per rifiutare")
        return self


class RispostaAzione(BaseModel):
    numero: int
    stato: Literal["approvata", "rifiutata"]
    motivo: str | None
    card: str | None  # esito della card Trello; None se rifiutata
