"""Avvio dell'API con dati nuovi (volume vuoto), percorsi dall'ambiente e tracce.

Niente OpenAI: gli embeddings sono finti; Chroma è vero, in una cartella temporanea.
"""

import gc
import logging
import shutil
import sys
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

import agente
import config
import crea_db
import strumenti
from aikit import embeddings, vectorstore
from api.main import app
from config import CONFIG


@pytest.fixture
def dati(tmp_path, monkeypatch):
    """Cartella dati che non esiste ancora, e embeddings finti con contatore."""
    radice = tmp_path / "volume"  # non creata: deve pensarci l'API
    monkeypatch.setitem(CONFIG, "chroma_dir", radice / "chroma")
    monkeypatch.setitem(CONFIG, "sessioni_db", radice / "dati" / "sessioni.db")
    monkeypatch.setitem(CONFIG, "richieste_db", radice / "dati" / "richieste.db")
    monkeypatch.setitem(CONFIG, "db_path", radice / "dati" / "itinerari.db")
    monkeypatch.setattr(vectorstore, "CHROMA_DIR", vectorstore.CHROMA_DIR)  # ripristino

    chiamate = []

    def embed_finto(testi, backend="openai"):
        chiamate.append(len(testi))
        return np.ones((len(testi), 8), dtype=np.float32)

    monkeypatch.setattr(embeddings, "embed", embed_finto)
    yield radice, chiamate

    # Windows: Chroma tiene aperti i file; si chiudono i client prima della pulizia.
    from chromadb.api.shared_system_client import SharedSystemClient

    SharedSystemClient.clear_system_cache()
    gc.collect()
    shutil.rmtree(radice, ignore_errors=True)


def test_avvio_con_cartella_vuota(dati, caplog):
    radice, chiamate = dati
    crea_db.crea_db()
    assert CONFIG["db_path"].exists()
    with caplog.at_level(logging.INFO, logger="api"):
        with TestClient(app) as client:
            assert client.get("/health").status_code == 200
    assert (radice / "dati").is_dir() and (radice / "chroma").is_dir()
    assert len(chiamate) == 1 and chiamate[0] > 0
    righe = [r.getMessage() for r in caplog.records if "indice chroma" in r.getMessage()]
    assert len(righe) == 1
    assert f"costruito: 3 documenti, {chiamate[0]} chunk in " in righe[0]


def test_secondo_avvio_non_ricostruisce(dati, caplog):
    _, chiamate = dati
    crea_db.crea_db()
    with TestClient(app):
        pass
    assert len(chiamate) == 1
    with caplog.at_level(logging.INFO, logger="api"):
        with TestClient(app) as client:
            assert client.get("/health").status_code == 200
    assert len(chiamate) == 1  # nessun nuovo embedding
    assert any("presente" in r.getMessage() and "non ricostruito" in r.getMessage()
               for r in caplog.records)


def test_costruzione_fallita_l_api_parte(dati, monkeypatch, caplog):
    def esplode(testi, backend="openai"):
        raise RuntimeError("OpenAI non raggiungibile")

    monkeypatch.setattr(embeddings, "embed", esplode)
    with caplog.at_level(logging.ERROR, logger="api"):
        with TestClient(app) as client:
            assert client.get("/health").status_code == 200
    assert any("l'API parte comunque" in r.getMessage() for r in caplog.records)


def test_crea_db_in_cartella_inesistente(dati):
    assert not CONFIG["db_path"].parent.exists()
    crea_db.crea_db()
    assert CONFIG["db_path"].exists()
    assert "Montenegro" in strumenti.esegui_select("SELECT paese FROM itinerari")


def test_percorsi_di_default():
    """Senza variabili, i percorsi sono quelli di sempre (in un processo pulito:
    ricaricare config qui cambierebbe l'oggetto CONFIG usato dagli altri moduli)."""
    import os
    import subprocess

    base = Path(config.__file__).parent
    ambiente = {k: v for k, v in os.environ.items() if k not in ("CHROMA_DIR", "ITINERARI_DB")}
    codice = "from config import CONFIG as C; print(C['db_path']); print(C['chroma_dir'])"
    out = subprocess.run(
        [sys.executable, "-c", codice], cwd=base, env=ambiente,
        capture_output=True, text=True, check=True,
    ).stdout.split("\n")
    assert Path(out[0]) == base / "dati" / "itinerari.db"
    assert Path(out[1]) == base.parent / "chroma" == vectorstore.CHROMA_DIR


def test_percorsi_dall_ambiente():
    import os
    import subprocess

    base = Path(config.__file__).parent
    ambiente = {**os.environ, "CHROMA_DIR": "/data/chroma", "ITINERARI_DB": "/data/i.db"}
    codice = "from config import CONFIG as C; print(C['db_path']); print(C['chroma_dir'])"
    out = subprocess.run(
        [sys.executable, "-c", codice], cwd=base, env=ambiente,
        capture_output=True, text=True, check=True,
    ).stdout.split("\n")
    assert Path(out[0]) == Path("/data/i.db") and Path(out[1]) == Path("/data/chroma")


# --- tracce dei tool: debug, visibili nel terminale come prima ---

@pytest.fixture
def traccia_pulita():
    log = logging.getLogger("traccia")
    stato = (log.level, log.propagate, list(log.handlers))
    yield log
    log.handlers[:] = stato[2]
    log.setLevel(stato[0])
    log.propagate = stato[1]


def test_traccia_va_nel_log_non_su_stdout(traccia_pulita, caplog, capsys):
    with caplog.at_level(logging.DEBUG, logger="traccia"):
        agente.traccia.debug("  [sql] %s", "SELECT 1")
    assert "[sql] SELECT 1" in caplog.text
    assert capsys.readouterr().out == ""


def test_traccia_terminale_idempotente(traccia_pulita, capsys):
    agente.attiva_traccia_terminale()
    agente.attiva_traccia_terminale()
    agente.traccia.debug("  [sql] %s", "SELECT 1")
    assert capsys.readouterr().out == "  [sql] SELECT 1\n"
