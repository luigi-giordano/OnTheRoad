"""Richieste in coda (online): stato, migrazione, POST /richieste, tool invia_richiesta.

Senza chiave né rete: richieste.db su tmp_path, modello e Trello finti.
"""

import asyncio
import json
import logging
import sqlite3
from contextlib import asynccontextmanager

import pytest
from agents import Runner
from agents.tool_context import ToolContext
from agents.testing import ModelStep, ScriptedModel, assistant_message, function_call
from agents.usage import Usage
from fastapi.testclient import TestClient

import agente as modulo_agente
import trello_mcp
from api.main import app
from config import CONFIG
from conftest import HEADER_OK
from modelli import Richiesta
from strumenti import PREZZI_PACCHETTI, apri_richieste_db, salva_richiesta
from test_trello import TrelloFinto

DATI = {
    "name": "Mario Rossi",
    "email": "mario.rossi@example.com",
    "itinerary_id": "corsica",
    "package": "Completo",
    "message": "giugno, riservato-xyz",
}

SCHEMA_VECCHIO = """
CREATE TABLE richieste (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    creata       TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    name         TEXT NOT NULL,
    email        TEXT NOT NULL,
    itinerary_id TEXT NOT NULL,
    package      TEXT NOT NULL,
    prezzo_eur   INTEGER NOT NULL,
    message      TEXT NOT NULL
)
"""


@pytest.fixture
def db(tmp_path, monkeypatch):
    percorso = tmp_path / "richieste.db"
    monkeypatch.setitem(CONFIG, "richieste_db", percorso)
    return percorso


@pytest.fixture
def client(db, tmp_path, monkeypatch):
    monkeypatch.setitem(CONFIG, "sessioni_db", tmp_path / "sessioni.db")
    monkeypatch.setitem(CONFIG, "critico", False)
    return TestClient(app)  # senza password: /richieste è pubblico


def _richiesta(**cambi):
    return Richiesta.model_validate({**DATI, **cambi})


def _righe(db, colonne="id, stato, prezzo_eur"):
    con = sqlite3.connect(db)
    try:
        return con.execute(f"SELECT {colonne} FROM richieste ORDER BY id").fetchall()
    finally:
        con.close()


def _db_vecchio(db):
    con = sqlite3.connect(db)
    con.execute(SCHEMA_VECCHIO)
    con.execute(
        "INSERT INTO richieste (name, email, itinerary_id, package, prezzo_eur, message)"
        " VALUES ('Anna Verdi', 'anna@example.com', 'corsica', 'Essenziale', 39, 'ok')"
    )
    con.commit()
    con.close()


# --- schema e migrazione -------------------------------------------------------


def test_migrazione_db_vecchio(db):
    _db_vecchio(db)
    apri_richieste_db().close()
    apri_richieste_db().close()  # idempotente
    assert _righe(db, "id, name, stato, motivo, prezzo_eur") == [
        (1, "Anna Verdi", "approvata", None, 39)
    ]
    # la migrazione non ha toccato la data di creazione né le altre colonne
    assert _righe(db, "creata, email, message")[0][1:] == ("anna@example.com", "ok")
    assert salva_richiesta(_richiesta()) == 2  # il DB migrato funziona


def test_db_nuovo_insert_senza_stato_non_e_approvata(db):
    apri_richieste_db().close()
    con = sqlite3.connect(db)
    con.execute(
        "INSERT INTO richieste (name, email, itinerary_id, package, prezzo_eur, message)"
        " VALUES ('A B', 'a@b.it', 'corsica', 'Completo', 89, '')"
    )
    con.commit()
    con.close()
    assert _righe(db, "stato") == [("in_attesa",)]


def test_db_nuovo_check_rifiuta_stato_fuori_elenco(db):
    apri_richieste_db().close()
    con = sqlite3.connect(db)
    with pytest.raises(sqlite3.IntegrityError):
        con.execute(
            "INSERT INTO richieste (name, email, itinerary_id, package, prezzo_eur, message, stato)"
            " VALUES ('A B', 'a@b.it', 'corsica', 'Completo', 89, '', 'pagata')"
        )
    con.close()
    with pytest.raises(ValueError):
        salva_richiesta(_richiesta(), "pagata")  # rifiutato prima ancora dal codice


def test_salva_richiesta_default_in_attesa_e_prezzo_dal_codice(db):
    salva_richiesta(_richiesta(package="Su misura"))
    assert _righe(db) == [(1, "in_attesa", PREZZI_PACCHETTI["Su misura"])]


def test_percorso_da_variabile_d_ambiente(monkeypatch, tmp_path):
    import importlib

    import config

    monkeypatch.setenv("RICHIESTE_DB", str(tmp_path / "volume" / "r.db"))
    try:
        ricaricato = importlib.reload(config)
        assert ricaricato.CONFIG["richieste_db"] == tmp_path / "volume" / "r.db"
    finally:
        monkeypatch.delenv("RICHIESTE_DB")
        importlib.reload(config)


# --- POST /richieste -----------------------------------------------------------


def test_post_richieste_201_in_attesa(client, db):
    r = client.post("/richieste", json=DATI)
    assert r.status_code == 201
    assert r.json() == {"numero": 1, "stato": "in_attesa", "pacchetto": "Completo", "prezzo_eur": 89}
    assert _righe(db) == [(1, "in_attesa", 89)]


@pytest.mark.parametrize("cambi", [{"email": "non-una-email"}, {"package": "Platino"}, {"name": "x"}])
def test_post_richieste_422(client, db, cambi):
    assert client.post("/richieste", json={**DATI, **cambi}).status_code == 422
    assert not db.exists() or _righe(db) == []


def test_post_richieste_404_itinerario_inesistente(client, db):
    r = client.post("/richieste", json={**DATI, "itinerary_id": "atlantide"})
    assert r.status_code == 404
    assert "non esiste" in r.json()["detail"]
    assert not db.exists() or _righe(db) == []


def test_post_richieste_rate_limit_5_poi_429(client):
    for _ in range(5):
        assert client.post("/richieste", json=DATI).status_code == 201
    r = client.post("/richieste", json=DATI)
    assert r.status_code == 429
    assert int(r.headers["Retry-After"]) >= 1
    assert "richieste" in r.json()["detail"]


def test_rate_limit_indipendente_da_ask(client, monkeypatch):
    finto = ScriptedModel()
    monkeypatch.setattr(modulo_agente.agente_online, "model", finto)
    finto.extend([
        ModelStep(
            output=[assistant_message(json.dumps({"testo": "Ok.", "itinerari": []}))],
            usage=Usage(requests=1, input_tokens=1, output_tokens=1, total_tokens=2),
        )
        for _ in range(10)
    ])
    for _ in range(5):
        assert client.post("/richieste", json=DATI).status_code == 201
    assert client.post("/richieste", json=DATI).status_code == 429
    # /ask ha ancora tutto il suo limite (10)...
    for _ in range(10):
        assert client.post("/ask", json={"domanda": "ciao"}, headers=HEADER_OK).status_code == 200
    assert client.post("/ask", json={"domanda": "ciao"}, headers=HEADER_OK).status_code == 429
    # ...e consumarlo non ha toccato quello di /richieste (resta bloccato dal suo)
    assert client.post("/richieste", json=DATI).status_code == 429


def test_log_senza_dati_personali(client, caplog):
    with caplog.at_level(logging.INFO):
        client.post("/richieste", json=DATI)
        client.post("/richieste", json={**DATI, "itinerary_id": "atlantide"})
    righe = [r.getMessage() for r in caplog.records if r.name == "richieste"]
    assert righe[0] == "richiesta numero=1 pacchetto=Completo esito=in_attesa"
    assert "esito=itinerario_inesistente" in righe[1]
    for segreto in ("Mario", "Rossi", "example.com", "riservato-xyz"):
        assert segreto not in caplog.text


# --- tool invia_richiesta, agenti ---------------------------------------------


def _chiama(tool, argomenti: dict) -> str:
    """Esegue il tool come farebbe il Runner, senza modello."""
    testo = json.dumps(argomenti)
    contesto = ToolContext(None, tool_name=tool.name, tool_call_id="t1", tool_arguments=testo)
    return asyncio.run(tool.on_invoke_tool(contesto, testo))


def _nomi_tool(agente):
    return {t.name for t in agente.tools}


def test_agenti_hanno_il_tool_giusto():
    assert "invia_richiesta" in _nomi_tool(modulo_agente.agente_online)
    assert "registra_richiesta" not in _nomi_tool(modulo_agente.agente_online)
    assert "registra_richiesta" in _nomi_tool(modulo_agente.agente)
    assert "invia_richiesta" not in _nomi_tool(modulo_agente.agente)
    assert modulo_agente.invia_richiesta.needs_approval is False
    assert modulo_agente.registra_richiesta.needs_approval is True


def test_invia_richiesta_salva_in_attesa(db):
    finto = ScriptedModel()
    finto.extend([
        ModelStep(
            output=[function_call("invia_richiesta", {"richiesta": DATI}, call_id="c1")],
            usage=Usage(requests=1, input_tokens=1, output_tokens=1, total_tokens=2),
        ),
        ModelStep(
            output=[assistant_message(json.dumps({"testo": "Fatto.", "itinerari": []}))],
            usage=Usage(requests=1, input_tokens=1, output_tokens=1, total_tokens=2),
        ),
    ])
    agente = modulo_agente.agente_online.clone(model=finto)
    risultato = asyncio.run(Runner.run(agente, "voglio il pacchetto"))
    assert not risultato.interruptions  # nessuna pausa di approvazione nel run
    assert _righe(db) == [(1, "in_attesa", 89)]
    uscita = json.dumps([str(i.output) for i in risultato.new_items if i.type == "tool_call_output_item"])
    assert "IN ATTESA" in uscita and "89" in uscita and "n. 1" in uscita


def test_invia_richiesta_itinerario_inesistente_non_salva(db):
    uscita = _chiama(
        modulo_agente.invia_richiesta, {"richiesta": {**DATI, "itinerary_id": "atlantide"}}
    )
    assert "non esiste" in uscita
    assert not db.exists() or _righe(db) == []


def test_terminale_salva_approvata(db, monkeypatch):
    monkeypatch.setattr(modulo_agente, "TRELLO", None)
    uscita = _chiama(modulo_agente.registra_richiesta, {"richiesta": DATI})
    assert "approvata" in uscita
    assert _righe(db) == [(1, "approvata", 89)]


# --- sincronizza: solo le approvate -------------------------------------------


def test_sincronizza_solo_approvate(db, monkeypatch):
    _db_vecchio(db)  # n. 1: riga vecchia, diventa 'approvata'
    salva_richiesta(_richiesta(name="Luca Neri"))  # n. 2: in_attesa
    salva_richiesta(_richiesta(name="Gina Blu"), "approvata")  # n. 3
    salva_richiesta(_richiesta(name="Ugo Gialli"), "rifiutata")  # n. 4
    trello = TrelloFinto()

    @asynccontextmanager
    async def finto():
        yield trello

    monkeypatch.setattr(trello_mcp, "server_trello", finto)
    asyncio.run(trello_mcp.sincronizza())
    nomi = [a["name"] for a in trello.create]
    assert len(nomi) == 2
    assert nomi[0].startswith("#1 ") and nomi[1].startswith("#3 ")
