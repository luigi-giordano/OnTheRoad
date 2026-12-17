"""Modelli di richiesta e risposta dell'API."""

from pydantic import BaseModel, Field


class DomandaIn(BaseModel):
    domanda: str = Field(min_length=1, max_length=2000)
    # Con una sessione la conversazione continua; senza, la domanda è a sé.
    sessione: str | None = Field(default=None, min_length=1, max_length=100)


class RispostaOut(BaseModel):
    testo: str
    itinerari: list[str]
    tool: list[str]
    token_input: int
    token_output: int


class RispostaFine(RispostaOut):
    """Evento "fine" di /ask/stream: come RispostaOut, più `corretto`."""

    # True se il critico ha cambiato il testo già mostrato in streaming
    corretto: bool
