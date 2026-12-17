"""Password e rate limit di /ask. Senza chiave né rete: il modello è finto."""

import json

import pytest
from agents.testing import ModelStep, ScriptedModel, assistant_message
from agents.usage import Usage
from fastapi.testclient import TestClient

import agente as modulo_agente
from api import sicurezza
from api.main import app
from config import CONFIG
from conftest import HEADER_ADMIN, HEADER_OK

CORPO = {"domanda": "ciao"}
MSG_401 = "Accesso non autorizzato."


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setitem(CONFIG, "sessioni_db", tmp_path / "sessioni.db")
    monkeypatch.setitem(CONFIG, "critico", False)
    return TestClient(app)  # senza header di default


@pytest.fixture
def modello(monkeypatch):
    finto = ScriptedModel()
    monkeypatch.setattr(modulo_agente.agente_online, "model", finto)
    return finto


def _risposta():
    return ModelStep(
        output=[assistant_message(json.dumps({"testo": "Ok.", "itinerari": []}))],
        usage=Usage(requests=1, input_tokens=1, output_tokens=1, total_tokens=2),
    )


def test_health_aperta_senza_password(client):
    assert client.get("/health").status_code == 200


@pytest.mark.parametrize("header", [
    {},
    {"Authorization": "Bearer sbagliata"},
    {"Authorization": "Basic password-di-prova"},
    {"Authorization": "password-di-prova"},
    {"Authorization": "Bearer"},
])
def test_ask_401(client, modello, header):
    r = client.post("/ask", json=CORPO, headers=header)
    assert r.status_code == 401
    assert r.headers["WWW-Authenticate"] == "Bearer"
    assert r.json()["detail"] == MSG_401  # stesso messaggio: non dice cosa manca
    assert modello.calls == ()


@pytest.mark.parametrize("valore", [None, ""])
def test_ask_503_senza_password_configurata(client, modello, monkeypatch, valore):
    if valore is None:
        monkeypatch.delenv("PASSWORD_APP")
    else:
        monkeypatch.setenv("PASSWORD_APP", valore)
    for header in (HEADER_OK, {"Authorization": "Bearer "}, {}):
        r = client.post("/ask", json=CORPO, headers=header)
        assert r.status_code == 503
    assert modello.calls == ()


def test_ask_200_con_password_giusta(client, modello):
    modello.extend([_risposta()])
    r = client.post("/ask", json=CORPO, headers=HEADER_OK)
    assert r.status_code == 200 and r.json()["testo"] == "Ok."


def test_password_non_ascii_non_esplode(client, modello):
    r = client.post("/ask", json=CORPO, headers={"Authorization": "Bearer pàssword-è".encode("utf-8")})
    assert r.status_code == 401


def test_rate_limit_11esima_429(client, modello):
    modello.extend([_risposta() for _ in range(10)])
    for _ in range(10):
        assert client.post("/ask", json=CORPO, headers=HEADER_OK).status_code == 200
    r = client.post("/ask", json=CORPO, headers=HEADER_OK)
    assert r.status_code == 429
    assert 1 <= int(r.headers["Retry-After"]) <= CONFIG["rate_limit_finestra"]
    assert "troppe" in r.json()["detail"]


def test_ip_diversi_limiti_separati(client, modello):
    modello.extend([_risposta() for _ in range(11)])
    a = {**HEADER_OK, "Fly-Client-IP": "1.1.1.1"}
    b = {**HEADER_OK, "Fly-Client-IP": "2.2.2.2"}
    for _ in range(10):
        assert client.post("/ask", json=CORPO, headers=a).status_code == 200
    assert client.post("/ask", json=CORPO, headers=a).status_code == 429
    assert client.post("/ask", json=CORPO, headers=b).status_code == 200


def test_senza_password_non_consuma_il_limite(client, modello):
    modello.extend([_risposta()])
    for _ in range(20):
        assert client.post("/ask", json=CORPO, headers={"Authorization": "Bearer no"}).status_code == 401
    assert client.post("/ask", json=CORPO, headers=HEADER_OK).status_code == 200


def test_finestra_scorrevole_e_pulizia(client, modello, monkeypatch):
    ora = [1000.0]
    monkeypatch.setattr(sicurezza.time, "monotonic", lambda: ora[0])
    sicurezza.azzera_limiti()  # riparte dall'orologio finto
    modello.extend([_risposta() for _ in range(12)])
    for _ in range(10):
        assert client.post("/ask", json=CORPO, headers=HEADER_OK).status_code == 200
    assert client.post("/ask", json=CORPO, headers=HEADER_OK).status_code == 429
    ora[0] += CONFIG["rate_limit_finestra"] + 1
    # un altro IP fa scattare la pulizia: l'IP vecchio sparisce dalla memoria
    altro = {**HEADER_OK, "Fly-Client-IP": "9.9.9.9"}
    assert client.post("/ask", json=CORPO, headers=altro).status_code == 200
    assert list(sicurezza.limita_richieste.richieste) == ["9.9.9.9"]
    assert client.post("/ask", json=CORPO, headers=HEADER_OK).status_code == 200


def test_preflight_cors_accetta_authorization(client):
    origine = CONFIG["origini_chat"][0]
    r = client.options("/ask", headers={
        "Origin": origine,
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "authorization,content-type",
    })
    assert r.status_code == 200
    assert "authorization" in r.headers["access-control-allow-headers"].lower()


# --- CORS del sito (M5·5): preflight, origini e header esposti ---

ORIGINE = "http://127.0.0.1:5500"


def test_default_ammette_live_server_su_entrambi_gli_host():
    assert {"http://127.0.0.1:5500", "http://localhost:5500"} <= set(CONFIG["origini_chat"])


@pytest.mark.parametrize("origine", ["http://127.0.0.1:5500", "http://localhost:5500"])
def test_preflight_richieste(client, origine):
    r = client.options("/richieste", headers={
        "Origin": origine,
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type",
    })
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] == origine


def test_429_espone_retry_after_al_browser(client, modello, monkeypatch):
    modello.extend([_risposta()])
    monkeypatch.setitem(CONFIG, "rate_limit_richieste", 1)
    sicurezza.azzera_limiti()
    headers = {**HEADER_OK, "Origin": ORIGINE}
    assert client.post("/ask", json=CORPO, headers=headers).status_code == 200
    r = client.post("/ask", json=CORPO, headers=headers)
    assert r.status_code == 429
    assert r.headers["access-control-allow-origin"] == ORIGINE
    assert "retry-after" in r.headers["access-control-expose-headers"].lower()


def test_origine_non_ammessa_senza_header_cors(client):
    r = client.options("/richieste", headers={
        "Origin": "http://evil.example",
        "Access-Control-Request-Method": "POST",
    })
    assert "access-control-allow-origin" not in r.headers


# --- CORS del backoffice (pagina operatore del sito) ---

@pytest.mark.parametrize("percorso,metodo", [
    ("/operatore/richieste", "GET"),
    ("/operatore/richieste/1", "POST"),
])
def test_preflight_operatore_accetta_authorization(client, percorso, metodo):
    r = client.options(percorso, headers={
        "Origin": ORIGINE,
        "Access-Control-Request-Method": metodo,
        "Access-Control-Request-Headers": "authorization,content-type",
    })
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] == ORIGINE
    assert "authorization" in r.headers["access-control-allow-headers"].lower()


def test_429_operatore_espone_retry_after_al_browser(client, tmp_path, monkeypatch):
    monkeypatch.setitem(CONFIG, "richieste_db", tmp_path / "richieste.db")
    monkeypatch.setitem(CONFIG, "rate_limit_operatore", 1)
    sicurezza.azzera_limiti()
    headers = {**HEADER_ADMIN, "Origin": ORIGINE}
    assert client.get("/operatore/richieste", headers=headers).status_code == 200
    r = client.get("/operatore/richieste", headers=headers)
    assert r.status_code == 429
    assert r.headers["access-control-allow-origin"] == ORIGINE
    assert "retry-after" in r.headers["access-control-expose-headers"].lower()
