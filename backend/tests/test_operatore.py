"""Backoffice dell'operatore. Senza chiave né rete: Trello finto, DB e token su tmp_path."""

import asyncio
import logging
import sqlite3
import webbrowser
from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient

import trello_mcp
from api.main import app
from config import CONFIG
from conftest import HEADER_ADMIN, HEADER_OK
from modelli import Richiesta
from strumenti import (
    RichiestaGiaGestita,
    RichiestaNonTrovata,
    cambia_stato,
    salva_richiesta,
)
from test_trello import TrelloFinto

DATI = {
    "name": "Mario Rossi",
    "email": "mario.rossi@example.com",
    "itinerary_id": "corsica",
    "package": "Completo",
    "message": "riservato-xyz",
}
MOTIVO = "motivo-riservato-abc"


@pytest.fixture
def db(tmp_path, monkeypatch):
    percorso = tmp_path / "richieste.db"
    monkeypatch.setitem(CONFIG, "richieste_db", percorso)
    return percorso


@pytest.fixture
def client(db):
    return TestClient(app, headers=HEADER_ADMIN)


@pytest.fixture
def trello(monkeypatch):
    """Token finti presenti e un Trello finto al posto di server_trello."""
    cartella = CONFIG["mcp_token_dir"]
    cartella.mkdir()
    (cartella / trello_mcp.FILE_TOKEN).write_text("{}")
    (cartella / trello_mcp.FILE_CLIENT).write_text("{}")
    finto = TrelloFinto()
    finto.login = []

    @asynccontextmanager
    async def server(login=True, **_):
        finto.login.append(login)
        yield finto

    monkeypatch.setattr(trello_mcp, "server_trello", server)
    return finto


def _nuova(**cambi):
    return salva_richiesta(Richiesta.model_validate({**DATI, **cambi}))


def _riga(db, numero):
    con = sqlite3.connect(db)
    try:
        return con.execute("SELECT stato, motivo FROM richieste WHERE id = ?", (numero,)).fetchone()
    finally:
        con.close()


def _azione(client, numero, azione, motivo=None):
    return client.post(f"/operatore/richieste/{numero}", json={"azione": azione, "motivo": motivo})


# --- accesso -------------------------------------------------------------------


@pytest.mark.parametrize("header", [{}, HEADER_OK, {"Authorization": "Basic password-operatore-di-prova"}])
def test_401(db, header):
    r = TestClient(app).get("/operatore/richieste", headers=header)
    assert r.status_code == 401 and r.headers["WWW-Authenticate"] == "Bearer"


@pytest.mark.parametrize("valore", [None, "", "password-di-prova"])
def test_503_password_admin_assente_vuota_o_uguale_alla_chat(db, monkeypatch, valore):
    if valore is None:
        monkeypatch.delenv("PASSWORD_ADMIN")
    else:
        monkeypatch.setenv("PASSWORD_ADMIN", valore)
    for header in (HEADER_ADMIN, HEADER_OK, {}):
        assert TestClient(app).get("/operatore/richieste", headers=header).status_code == 503


def test_la_password_admin_non_apre_ask(db):
    r = TestClient(app).post("/ask", json={"domanda": "ciao"}, headers=HEADER_ADMIN)
    assert r.status_code == 401


# --- rate limit del backoffice ----------------------------------------------------


def test_rate_limit_conta_le_password_sbagliate(db):
    c = TestClient(app)
    sbagliata = {"Authorization": "Bearer no"}
    for _ in range(20):
        assert c.get("/operatore/richieste", headers=sbagliata).status_code == 401
    r = c.get("/operatore/richieste", headers=sbagliata)
    assert r.status_code == 429  # la 21ª
    assert int(r.headers["Retry-After"]) >= 1
    # anche con la password giusta, finché dura il blocco
    assert c.get("/operatore/richieste", headers=HEADER_ADMIN).status_code == 429


def test_limite_backoffice_separato_da_ask_e_richieste(db, tmp_path, monkeypatch):
    monkeypatch.setitem(CONFIG, "sessioni_db", tmp_path / "s.db")
    c = TestClient(app)
    for _ in range(21):
        c.get("/operatore/richieste", headers={"Authorization": "Bearer no"})
    # /richieste e /ask non hanno consumato nulla del loro limite
    assert c.post("/richieste", json=DATI).status_code == 201
    assert c.post("/ask", json={"domanda": "ciao"}, headers={"Authorization": "Bearer no"}).status_code == 401
    # e viceversa: esaurire /richieste (5) non tocca il backoffice
    from api import sicurezza
    sicurezza.azzera_limiti()
    for _ in range(6):
        c.post("/richieste", json=DATI)
    assert c.get("/operatore/richieste", headers=HEADER_ADMIN).status_code == 200


# --- elenco --------------------------------------------------------------------


def test_get_elenca_solo_lo_stato_chiesto(client, db):
    a, b, c = _nuova(name="Anna Uno"), _nuova(name="Bea Due"), _nuova(name="Cleo Tre")
    cambia_stato(b, "approvata")
    cambia_stato(c, "rifiutata", MOTIVO)
    assert [r["numero"] for r in client.get("/operatore/richieste").json()] == [a]  # default
    (appr,) = client.get("/operatore/richieste?stato=approvata").json()
    assert appr["numero"] == b and appr["nome"] == "Bea Due"
    (rif,) = client.get("/operatore/richieste?stato=rifiutata").json()
    assert rif["motivo"] == MOTIVO and rif["stato"] == "rifiutata"
    assert {"creata", "itinerario_id", "itinerario_titolo", "pacchetto", "prezzo_eur",
            "email", "messaggio"} <= set(rif)
    assert "Corsica" in rif["itinerario_titolo"] and rif["prezzo_eur"] == 89


def test_get_422_stato_non_valido(client):
    assert client.get("/operatore/richieste?stato=pagata").status_code == 422


# --- approva / rifiuta -----------------------------------------------------------


def test_approva_crea_la_card(client, db, trello):
    n = _nuova()
    r = _azione(client, n, "approva")
    assert r.status_code == 200
    dati = r.json()
    assert dati["stato"] == "approvata" and dati["numero"] == n
    assert dati["card"].startswith("card creata")
    assert _riga(db, n) == ("approvata", None)
    (arg,) = trello.create
    assert arg["name"].startswith(f"#{n} · ") and "Mario Rossi" in arg["name"]
    assert trello.login == [False]  # l'API non chiede mai il login


def test_seconda_approvazione_409(client, db, trello):
    n = _nuova()
    assert _azione(client, n, "approva").status_code == 200
    assert _azione(client, n, "approva").status_code == 409
    assert _azione(client, n, "rifiuta", MOTIVO).status_code == 409
    assert len(trello.create) == 1 and _riga(db, n) == ("approvata", None)


def test_cambia_stato_atomico(db):
    n = _nuova()
    cambia_stato(n, "approvata")
    with pytest.raises(RichiestaGiaGestita):
        cambia_stato(n, "rifiutata", "troppo tardi")
    with pytest.raises(RichiestaNonTrovata):
        cambia_stato(99, "approvata")
    assert _riga(db, n) == ("approvata", None)


@pytest.mark.parametrize("motivo", [None, "", "   "])
def test_rifiuta_senza_motivo_422(client, db, trello, motivo):
    n = _nuova()
    assert _azione(client, n, "rifiuta", motivo).status_code == 422
    assert _riga(db, n) == ("in_attesa", None)


def test_motivo_troppo_lungo_422(client, db):
    n = _nuova()
    assert _azione(client, n, "rifiuta", "x" * 501).status_code == 422
    assert _azione(client, n, "rifiuta", "x" * 500).status_code == 200


def test_rifiuta_con_motivo_senza_card(client, db, trello):
    n = _nuova()
    r = _azione(client, n, "rifiuta", MOTIVO)
    assert r.status_code == 200
    assert r.json() == {"numero": n, "stato": "rifiutata", "motivo": MOTIVO, "card": None}
    assert _riga(db, n) == ("rifiutata", MOTIVO)
    assert trello.create == [] and trello.login == []  # Trello nemmeno aperto


@pytest.mark.parametrize("azione,motivo", [("approva", None), ("rifiuta", MOTIVO)])
def test_404_numero_inesistente(client, db, azione, motivo):
    assert _azione(client, 99, azione, motivo).status_code == 404


def test_azione_non_valida_422(client, db):
    n = _nuova()
    assert _azione(client, n, "cancella").status_code == 422


# --- Trello: mai il login, mai bloccante ------------------------------------------


def test_token_assente_approvata_senza_login(client, db, monkeypatch):
    chiamate = []

    def spia(*a, **k):
        chiamate.append(1)
        raise AssertionError("l'API non deve toccare Trello né il login")

    monkeypatch.setattr(trello_mcp, "server_trello", spia)
    monkeypatch.setattr(trello_mcp, "apri_browser", spia)
    monkeypatch.setattr(trello_mcp, "aspetta_codice", spia)
    monkeypatch.setattr(webbrowser, "open", spia)
    n = _nuova()
    r = _azione(client, n, "approva")
    assert r.status_code == 200 and r.json()["stato"] == "approvata"
    assert r.json()["card"].startswith("card non creata")
    assert _riga(db, n)[0] == "approvata" and chiamate == []


def test_server_trello_senza_login_non_apre_il_browser(monkeypatch):
    aperti = []
    monkeypatch.setattr(webbrowser, "open", lambda *a, **k: aperti.append(a))
    server = trello_mcp.server_trello(login=False)
    auth = server.params["auth"]
    for gestore in (auth.context.redirect_handler, auth.context.callback_handler):
        with pytest.raises(RuntimeError, match="login Trello necessario"):
            asyncio.run(gestore("https://esempio.invalid"))
    assert aperti == []


def test_errore_di_trello_approvata_comunque(client, db, trello, monkeypatch):
    async def guasto(tool, argomenti):
        raise RuntimeError("Trello giù")

    monkeypatch.setattr(trello, "call_tool", guasto)
    n = _nuova()
    r = _azione(client, n, "approva")
    assert r.status_code == 200 and r.json()["stato"] == "approvata"
    assert r.json()["card"].startswith("card non creata") and "Trello giù" in r.json()["card"]
    assert _riga(db, n)[0] == "approvata"


def test_exception_group_annidato_mostra_la_causa(client, db, trello, monkeypatch):
    async def guasto(tool, argomenti):
        raise ExceptionGroup("unhandled errors in a TaskGroup", [
            ExceptionGroup("annidato", [RuntimeError("login Trello necessario: lancia python trello_mcp.py")]),
            ValueError("seconda"),
        ])

    monkeypatch.setattr(trello, "call_tool", guasto)
    n = _nuova()
    r = _azione(client, n, "approva")
    assert r.status_code == 200 and r.json()["stato"] == "approvata"
    assert r.json()["card"] == "card non creata: login Trello necessario: lancia python trello_mcp.py"


def test_timeout_di_trello_approvata_comunque(client, db, trello, monkeypatch):
    async def lento(tool, argomenti):
        await asyncio.sleep(1)

    monkeypatch.setattr(trello, "call_tool", lento)
    monkeypatch.setitem(CONFIG, "trello_timeout", 0.05)
    n = _nuova()
    r = _azione(client, n, "approva")
    assert r.status_code == 200 and r.json()["stato"] == "approvata"
    assert r.json()["card"].startswith("card non creata") and "non ha risposto" in r.json()["card"]
    assert _riga(db, n)[0] == "approvata"


def test_card_gia_presente_non_si_duplica(client, db, trello):
    n = _nuova()
    trello.card.append({"name": f"#{n} · Corsica · Completo · Mario Rossi", "url": "u"})
    r = _azione(client, n, "approva")
    assert r.json()["card"].startswith("card già presente") and trello.create == []


# --- log e recupero ------------------------------------------------------------------


def test_log_senza_dati_personali(client, db, trello, caplog):
    a, b = _nuova(), _nuova()
    with caplog.at_level(logging.INFO):
        _azione(client, a, "approva")
        _azione(client, b, "rifiuta", MOTIVO)
        _azione(client, a, "approva")  # 409
    righe = [r.getMessage() for r in caplog.records if r.name == "operatore"]
    assert righe == [
        f"operatore numero={a} azione=approva esito=approvata card=creata",
        f"operatore numero={b} azione=rifiuta esito=rifiutata card=-",
        f"operatore numero={a} azione=approva esito=409 card=-",
    ]
    for segreto in ("Mario", "Rossi", "example.com", "riservato-xyz", MOTIVO):
        assert segreto not in caplog.text


def test_sincronizza_recupera_la_card_mancante(client, db, monkeypatch):
    n = _nuova()  # token assente: approvata ma senza card
    assert _azione(client, n, "approva").json()["card"].startswith("card non creata")
    finto = TrelloFinto()

    @asynccontextmanager
    async def server(**_):
        yield finto

    monkeypatch.setattr(trello_mcp, "server_trello", server)
    asyncio.run(trello_mcp.sincronizza())
    assert [a["name"][:3] for a in finto.create] == [f"#{n} "[:3]]
