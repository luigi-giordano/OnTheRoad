"""Test dell'API senza chiave né rete: il modello è finto (agents.testing.ScriptedModel)."""

import asyncio
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx
import pytest
from agents.exceptions import MaxTurnsExceeded
from agents.testing import ModelStep, ScriptedModel, assistant_message, function_call
from agents.usage import Usage
from fastapi.testclient import TestClient
from openai import AuthenticationError, RateLimitError

import agente as modulo_agente
from api.main import app
from config import CONFIG

DOMANDA_SEGRETA = "domanda-riservata-che-non-deve-finire-nel-log"


def _risposta(testo="Ecco.", itinerari=(), entrata=10, uscita=5):
    """Uno step del modello finto: la risposta finale strutturata (RispostaAgente)."""
    return ModelStep(
        output=[assistant_message(json.dumps({"testo": testo, "itinerari": list(itinerari)}))],
        usage=Usage(requests=1, input_tokens=entrata, output_tokens=uscita, total_tokens=entrata + uscita),
    )


def _chiamata(nome, argomenti, entrata=7, uscita=3):
    return ModelStep(
        output=[function_call(nome, argomenti, call_id=f"call-{nome}")],
        usage=Usage(requests=1, input_tokens=entrata, output_tokens=uscita, total_tokens=entrata + uscita),
    )


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setitem(CONFIG, "sessioni_db", tmp_path / "sessioni.db")
    monkeypatch.setitem(CONFIG, "critico", False)
    return TestClient(app, headers={"Authorization": "Bearer password-di-prova"})


@pytest.fixture
def modello(monkeypatch):
    """Installa un modello finto sull'agente online; il test aggiunge gli step."""
    finto = ScriptedModel()
    monkeypatch.setattr(modulo_agente.agente_online, "model", finto)
    return finto


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"stato": "ok"}


def test_ask_itinerari_tool_e_token(client, modello):
    modello.extend([
        _chiamata("scheda_itinerario", {"id_itinerario": "corsica"}),
        _risposta("Corsica e Albania.", ["corsica", "albania-loop"], entrata=20, uscita=8),
    ])
    r = client.post("/ask", json={"domanda": "Parlami della Corsica"})
    assert r.status_code == 200
    dati = r.json()
    assert dati["testo"] == "Corsica e Albania."
    assert dati["itinerari"] == ["corsica", "albania-loop"]
    assert dati["tool"] == ["scheda_itinerario"]
    assert dati["token_input"] == 27 and dati["token_output"] == 11


def test_ask_scarta_id_inventato(client, modello):
    modello.extend([_risposta("Vai in Corsica.", ["corsica", "atlantide"])])
    r = client.post("/ask", json={"domanda": "Dove vado?"})
    assert r.status_code == 200
    assert r.json()["itinerari"] == ["corsica"]


def test_ask_con_critico_acceso(client, modello, monkeypatch):
    """Critico attivo come nel terminale: numeri presenti nelle fonti, nessuna chiamata extra."""
    monkeypatch.setitem(CONFIG, "critico", True)
    modello.extend([_risposta("Una frase senza numeri.", ["corsica"])])
    r = client.post("/ask", json={"domanda": "Dimmi della Corsica"})
    assert r.status_code == 200 and r.json()["itinerari"] == ["corsica"]


@pytest.mark.parametrize("domanda", ["", "x" * 2001])
def test_ask_422_domanda_non_valida(client, modello, domanda):
    assert client.post("/ask", json={"domanda": domanda}).status_code == 422
    assert modello.calls == ()  # il modello non è stato chiamato


def test_ask_422_sessione_troppo_lunga(client, modello):
    r = client.post("/ask", json={"domanda": "ciao", "sessione": "s" * 101})
    assert r.status_code == 422


def test_sessione_ricorda_il_turno_prima(client, modello):
    modello.extend([_risposta("Prima risposta."), _risposta("Seconda risposta.")])
    assert client.post("/ask", json={"domanda": "Mi chiamo Zorro", "sessione": "s1"}).status_code == 200
    assert client.post("/ask", json={"domanda": "Come mi chiamo?", "sessione": "s1"}).status_code == 200
    assert "Zorro" in json.dumps(modello.calls[1].input, ensure_ascii=False)


def test_senza_sessione_la_domanda_e_a_se(client, modello):
    modello.extend([_risposta("Prima."), _risposta("Seconda.")])
    client.post("/ask", json={"domanda": "Mi chiamo Zorro"})
    client.post("/ask", json={"domanda": "Come mi chiamo?"})
    assert "Zorro" not in json.dumps(modello.calls[1].input, ensure_ascii=False)


def _errore_http(classe, codice):
    richiesta = httpx.Request("POST", "https://api.openai.com/v1/responses")
    return classe("errore", response=httpx.Response(codice, request=richiesta), body=None)


def test_503_rate_limit(client, modello):
    modello.extend([ModelStep.raise_error(_errore_http(RateLimitError, 429))])
    r = client.post("/ask", json={"domanda": "ciao"})
    assert r.status_code == 503


def test_504_troppi_turni(client, modello):
    modello.extend([ModelStep.raise_error(MaxTurnsExceeded("troppi turni"))])
    assert client.post("/ask", json={"domanda": "ciao"}).status_code == 504


def test_504_timeout(client, modello, monkeypatch):
    async def lenta(chiamata):
        await asyncio.sleep(1)
        return _risposta()

    monkeypatch.setitem(CONFIG, "api_timeout", 0.05)
    modello.extend([ModelStep.respond(lenta)])
    assert client.post("/ask", json={"domanda": "ciao"}).status_code == 504


def test_500_altri_errori_openai(client, modello, caplog):
    """AuthenticationError (chiave sbagliata): 500 in italiano, senza dettagli; il log ha il traceback."""
    modello.extend([ModelStep.raise_error(_errore_http(AuthenticationError, 401))])
    with caplog.at_level(logging.INFO, logger="api.domande"):
        r = client.post("/ask", json={"domanda": DOMANDA_SEGRETA})
    assert r.status_code == 500
    assert r.json()["detail"] == "Errore interno del servizio."
    assert "AuthenticationError" not in r.text
    assert any(rec.exc_info for rec in caplog.records)  # log.exception
    assert DOMANDA_SEGRETA not in caplog.text


def test_log_senza_testi(client, modello, caplog):
    modello.extend([
        _chiamata("scheda_itinerario", {"id_itinerario": "corsica"}),
        _risposta("RISPOSTA-RISERVATA", ["corsica"]),
    ])
    with caplog.at_level(logging.INFO, logger="api.domande"):
        client.post("/ask", json={"domanda": DOMANDA_SEGRETA})
    righe = [r.getMessage() for r in caplog.records if r.name == "api.domande"]
    assert len(righe) == 1
    assert "esito=ok" in righe[0] and "scheda_itinerario" in righe[0] and "durata=" in righe[0]
    assert DOMANDA_SEGRETA not in caplog.text and "RISPOSTA-RISERVATA" not in caplog.text


def _nomi_tool(agente):
    return {t.name for t in agente.tools}


def test_terminale_ha_registra_richiesta_e_online_no():
    assert "registra_richiesta" in _nomi_tool(modulo_agente.agente)
    assert _nomi_tool(modulo_agente.agente_online) == {
        "query_db", "scheda_itinerario", "cerca_testo", "cerca_documenti",
        "invia_richiesta",
    }


def test_istruzioni_online_indirizzano_alle_offerte():
    assert "registra_richiesta" in modulo_agente.ISTRUZIONI
    assert "registra_richiesta" not in modulo_agente.ISTRUZIONI_ONLINE
    assert "Offerte" in modulo_agente.ISTRUZIONI_ONLINE
