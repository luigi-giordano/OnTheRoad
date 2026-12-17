"""POST /ask/stream e l'estrattore del testo. Senza chiave né rete: il modello è finto."""

import asyncio
import json
import logging

import httpx
import pytest
from agents.exceptions import MaxTurnsExceeded
from agents.result import RunResultStreaming
from agents.testing import ModelStep, ScriptedModel, assistant_message, function_call
from agents.testing.model import _stream_events_for_step
from agents.usage import Usage
from fastapi.testclient import TestClient
from openai import RateLimitError
from pydantic import BaseModel

import agente as modulo_agente
from api import sicurezza
from api.main import app
from api.routes import domande
from api.sse import EstrattoreTesto, evento, cambiata_dal_critico
from config import CONFIG
from critico import Critica

DOMANDA_SEGRETA = "domanda-riservata-che-non-deve-finire-nel-log"
INTESTAZIONE = {"Authorization": "Bearer password-di-prova"}


# --- modello finto ---

def _usage(entrata, uscita):
    return Usage(requests=1, input_tokens=entrata, output_tokens=uscita, total_tokens=entrata + uscita)


def _risposta(testo="Ecco.", itinerari=(), entrata=10, uscita=5):
    return ModelStep(
        output=[assistant_message(json.dumps({"testo": testo, "itinerari": list(itinerari)}))],
        usage=_usage(entrata, uscita),
    )


def _chiamata(nome, argomenti, entrata=7, uscita=3):
    return ModelStep(
        output=[function_call(nome, argomenti, call_id=f"call-{nome}")],
        usage=_usage(entrata, uscita),
    )


def _a_pezzi(frammenti, testo, itinerari=(), entrata=10, uscita=5):
    """Risposta finale strutturata il cui JSON arriva in `frammenti` (devono dare il JSON di
    {"testo": testo, "itinerari": itinerari}); gli altri eventi sono quelli automatici dell'SDK."""
    json_completo = "".join(frammenti)
    assert json.loads(json_completo) == {"testo": testo, "itinerari": list(itinerari)}
    base = ModelStep(output=[assistant_message(json_completo)], usage=_usage(entrata, uscita))
    eventi = []
    for ev in _stream_events_for_step(base, preserve_raw_usage=False):
        if ev.type == "response.output_text.delta":
            eventi += [ev.model_copy(update={"delta": f}) for f in frammenti]
        else:
            eventi.append(ev)
    return ModelStep.stream(eventi, output=base.output, usage=_usage(entrata, uscita))


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setitem(CONFIG, "sessioni_db", tmp_path / "sessioni.db")
    monkeypatch.setitem(CONFIG, "critico", False)
    return TestClient(app, headers=INTESTAZIONE)


@pytest.fixture
def modello(monkeypatch):
    finto = ScriptedModel()
    monkeypatch.setattr(modulo_agente.agente_online, "model", finto)
    return finto


def _leggi(risposta):
    """(eventi, commenti): eventi = [(nome, dati)], commenti = righe che iniziano con ':'."""
    eventi, commenti = [], []
    for blocco in risposta.text.split("\n\n"):
        nome, dati = None, None
        for riga in blocco.split("\n"):
            if riga.startswith(":"):
                commenti.append(riga)
            elif riga.startswith("event: "):
                nome = riga[len("event: "):]
            elif riga.startswith("data: "):
                dati = json.loads(riga[len("data: "):])
        if nome:
            eventi.append((nome, dati))
    return eventi, commenti


def _stream(client, domanda="ciao", **extra):
    return client.post("/ask/stream", json={"domanda": domanda, **extra})


def _errore_http(classe, codice):
    richiesta = httpx.Request("POST", "https://api.openai.com/v1/responses")
    return classe("errore", response=httpx.Response(codice, request=richiesta), body=None)


# --- estrattore: JSON spezzato in punti difficili ---

TESTO_DIFFICILE = 'Ciao "mondo"\nsu\\giù è 1.140 km 🏍 \u2013 fine\t.'
JSON_DIFFICILE = json.dumps({"testo": TESTO_DIFFICILE, "itinerari": ["corsica"]})  # ascii: \u00e8, \ud83c\udfcd


def _estrai(frammenti):
    e = EstrattoreTesto()
    return [e.alimenta(f) for f in frammenti]


def test_esempio_del_piano():
    frammenti = ['{"te', 'sto":"Ciao \\', '"mon', 'do\\n\\u00', 'e8!","itinerari":["corsica"]}']
    assert _estrai(frammenti) == ["", "Ciao ", '"mon', "do\n", "è!"]


def test_json_difficile_ha_escape_e_surrogati():
    assert "\\u00e8" in JSON_DIFFICILE and "\\ud83c\\udfcd" in JSON_DIFFICILE and '\\"' in JSON_DIFFICILE


def test_un_carattere_alla_volta():
    assert "".join(_estrai(list(JSON_DIFFICILE))) == TESTO_DIFFICILE


def test_tutti_i_tagli_a_due_pezzi_e_tre_pezzi():
    n = len(JSON_DIFFICILE)
    for i in range(n + 1):
        assert "".join(_estrai([JSON_DIFFICILE[:i], JSON_DIFFICILE[i:]])) == TESTO_DIFFICILE, i
    for i in range(0, n, 3):
        for j in range(i, n, 5):
            pezzi = [JSON_DIFFICILE[:i], JSON_DIFFICILE[i:j], JSON_DIFFICILE[j:]]
            assert "".join(_estrai(pezzi)) == TESTO_DIFFICILE, (i, j)


def test_taglio_dentro_u_e_tra_i_surrogati():
    a = JSON_DIFFICILE.index("\\ud83c")
    for taglio in (a + 1, a + 2, a + 4, a + 6, a + 7, a + 8, a + 11):
        pezzi = [JSON_DIFFICILE[:taglio], JSON_DIFFICILE[taglio:]]
        assert "".join(_estrai(pezzi)) == TESTO_DIFFICILE, taglio
    # a metà di \u00e8 e tra due emoji: mai un carattere spezzato nell'uscita
    e = EstrattoreTesto()
    assert e.alimenta('{"testo":"x\\ud83c') == "x"  # il surrogato alto aspetta il basso
    assert e.alimenta("\\udfcd") == "🏍"


def test_testo_non_per_primo_e_parola_testo_in_altri_valori():
    j = json.dumps({"itinerari": ["testo"], "altro": {"testo": "NO"}, "testo": "SI", "x": "testo"})
    assert "".join(_estrai(list(j))) == "SI"
    j2 = json.dumps({"a": "testo", "testo": "SI"})
    assert "".join(_estrai([j2[:9], j2[9:]])) == "SI"


def test_testo_vuoto_e_resto_ignorato():
    e = EstrattoreTesto()
    assert e.alimenta('{"testo":"","itinerari":[]}') == "" and e.finito
    assert e.alimenta("altro") == ""


def test_valore_non_stringa_non_emette_nulla():
    e = EstrattoreTesto()
    assert e.alimenta('{"testo":null,"itinerari":[]}') == "" and e.finito


def test_surrogato_solo_diventa_carattere_di_sostituzione():
    assert "".join(_estrai(['{"testo":"a\\ud83cb"}'])) == "a\ufffdb"


def test_evento_su_una_riga():
    s = evento("delta", {"testo": "a\nb è"})
    assert s == 'event: delta\ndata: {"testo": "a\\nb è"}\n\n'


def test_cambiata_dal_critico():
    assert not cambiata_dal_critico("a", "a")
    assert cambiata_dal_critico("a", "b")
    assert not cambiata_dal_critico("a", "a\n\n⚠ Alcuni numeri non verificati")
    assert cambiata_dal_critico("a", "b\n\n⚠ Alcuni numeri non verificati")


# --- endpoint: ordine degli eventi ---

def test_ordine_degli_eventi_e_contenuto_di_fine(client, modello):
    testo = 'La Corsica è "selvaggia"\nSono 600 km.'
    frammenti = ['{"testo":"La Corsica è \\"sel', 'vaggia\\"\\nSono 60', '0 km.","itine', 'rari":["corsica","falso-id"]}']
    modello.extend([
        _chiamata("scheda_itinerario", {"id_itinerario": "corsica"}),
        _a_pezzi(frammenti, testo, ["corsica", "falso-id"], entrata=20, uscita=8),
    ])
    r = _stream(client, "Parlami della Corsica")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    assert r.headers["cache-control"] == "no-cache" and r.headers["x-accel-buffering"] == "no"
    eventi, commenti = _leggi(r)
    assert commenti[0] == ": stream"
    nomi = [n for n, _ in eventi]
    assert nomi[0] == "stato" and nomi[-1] == "fine" and nomi.count("fine") == 1
    assert set(nomi[1:-1]) == {"delta"} and nomi.count("delta") >= 3
    assert eventi[0][1] == {"messaggio": "Leggo la scheda dell'itinerario…"}
    assert "".join(d["testo"] for n, d in eventi if n == "delta") == testo
    fine = eventi[-1][1]
    assert fine == {
        "testo": testo, "itinerari": ["corsica"], "tool": ["scheda_itinerario"],
        "token_input": 27, "token_output": 11, "corretto": False,
    }


def test_stessi_dati_di_ask(client, modello):
    passi = [_chiamata("scheda_itinerario", {"id_itinerario": "corsica"}),
             _risposta("Corsica.", ["corsica", "inventato"], entrata=20, uscita=8)]
    modello.extend(passi)
    ask = client.post("/ask", json={"domanda": "x"}).json()
    modello.extend(passi)
    fine = _leggi(_stream(client, "x"))[0][-1][1]
    assert {k: fine[k] for k in ask} == ask


def test_la_sessione_continua_anche_nello_stream(client, modello):
    modello.extend([_risposta("Prima."), _risposta("Seconda.")])
    assert _stream(client, "Mi chiamo Zorro", sessione="s1").status_code == 200
    assert _stream(client, "Come mi chiamo?", sessione="s1").status_code == 200
    assert "Zorro" in json.dumps(modello.calls[1].input, ensure_ascii=False)


# --- critico ---

def _critico_finto(monkeypatch, esiti):
    """Sostituisce valuta(): restituisce in ordine gli esiti (Critica o None)."""
    esiti = list(esiti)

    async def finta(domanda, risposta, fonti):
        return esiti.pop(0)

    monkeypatch.setattr(modulo_agente, "valuta", finta)
    monkeypatch.setitem(CONFIG, "critico", True)


def test_critico_che_corregge(client, modello, monkeypatch):
    _critico_finto(monkeypatch, [Critica(approvata=False, cosa_cambiare="Il numero giusto è 600."), None])
    modello.extend([_risposta("Sono 900 km."), _risposta("Sono 600 km.", ["corsica"])])
    eventi, _ = _leggi(_stream(client, "Quanti km?"))
    nomi = [n for n, _ in eventi]
    assert nomi[-1] == "fine"
    assert ("stato", {"messaggio": "Controllo i numeri…"}) in eventi
    assert "".join(d["testo"] for n, d in eventi if n == "delta") == "Sono 900 km."
    fine = eventi[-1][1]
    assert fine["testo"] == "Sono 600 km." and fine["corretto"] is True
    assert fine["itinerari"] == ["corsica"]


def test_critico_che_approva_non_cambia_il_testo(client, modello, monkeypatch):
    _critico_finto(monkeypatch, [None])
    modello.extend([_risposta("Sono 600 km.")])
    fine = _leggi(_stream(client))[0][-1][1]
    assert fine["testo"] == "Sono 600 km." and fine["corretto"] is False


def test_critico_che_si_arrende_aggiunge_l_avviso_senza_corretto(client, modello, monkeypatch):
    bocciata = Critica(approvata=False, cosa_cambiare="Togli il numero.")
    _critico_finto(monkeypatch, [bocciata, bocciata, bocciata])
    modello.extend([_risposta("Sono 900 km."), _risposta("Sono 901 km."), _risposta("Sono 902 km.")])
    fine = _leggi(_stream(client))[0][-1][1]
    assert fine["testo"].startswith("Sono 902 km.") and "⚠" in fine["testo"]
    assert fine["corretto"] is True  # il testo di partenza (900) è stato davvero cambiato


def test_critico_che_si_arrende_senza_modifiche_al_testo(client, modello, monkeypatch):
    bocciata = Critica(approvata=False, cosa_cambiare="Verifica.")
    _critico_finto(monkeypatch, [bocciata, bocciata, bocciata])
    modello.extend([_risposta("Sono 900 km.")] * 3)
    fine = _leggi(_stream(client))[0][-1][1]
    assert fine["testo"].startswith("Sono 900 km.") and "⚠" in fine["testo"]
    assert fine["corretto"] is False  # solo l'avviso accodato


# --- errori durante lo stream ---

def test_errore_a_meta_diventa_evento_errore(client, modello, caplog):
    modello.extend([
        _chiamata("scheda_itinerario", {"id_itinerario": "corsica"}),
        ModelStep.raise_error(_errore_http(RateLimitError, 429)),
    ])
    with caplog.at_level(logging.INFO, logger="api.domande"):
        r = _stream(client, DOMANDA_SEGRETA)
    assert r.status_code == 200
    eventi, _ = _leggi(r)
    assert [n for n, _ in eventi] == ["stato", "errore"]
    assert eventi[-1][1] == {
        "codice": 503, "messaggio": "Il servizio non è raggiungibile al momento. Riprova tra poco.",
    }
    assert DOMANDA_SEGRETA not in caplog.text and "esito=503 stream=1" in caplog.text


def test_troppi_turni_e_504(client, modello):
    modello.extend([ModelStep.raise_error(MaxTurnsExceeded("troppi turni"))])
    eventi, _ = _leggi(_stream(client))
    assert eventi[-1] == ("errore", {"codice": 504, "messaggio": "La risposta ha richiesto troppo tempo. Riprova."})


def test_errore_imprevisto_e_500_senza_dettagli(client, modello, caplog):
    modello.extend([ModelStep.raise_error(RuntimeError("segreto-interno"))])
    with caplog.at_level(logging.INFO, logger="api.domande"):
        r = _stream(client, DOMANDA_SEGRETA)
    eventi, _ = _leggi(r)
    assert eventi[-1] == ("errore", {"codice": 500, "messaggio": "Errore interno del servizio."})
    assert "segreto-interno" not in r.text
    assert any(rec.exc_info for rec in caplog.records) and DOMANDA_SEGRETA not in caplog.text


def test_timeout_complessivo(client, modello, monkeypatch):
    async def lenta(chiamata):
        await asyncio.sleep(2)
        return _risposta()

    monkeypatch.setitem(CONFIG, "api_timeout", 0.1)
    modello.extend([ModelStep.respond(lenta)])
    eventi, _ = _leggi(_stream(client))
    assert eventi[-1][0] == "errore" and eventi[-1][1]["codice"] == 504


def test_keep_alive_quando_non_arriva_nulla(client, modello, monkeypatch):
    async def lenta(chiamata):
        await asyncio.sleep(0.4)
        return _risposta("Fatto.")

    monkeypatch.setitem(CONFIG, "sse_keepalive", 0.05)
    modello.extend([ModelStep.respond(lenta)])
    r = _stream(client)
    eventi, commenti = _leggi(r)
    assert commenti.count(": keep-alive") >= 2 and eventi[-1][0] == "fine"


# --- HTTP normale prima dello stream ---

def test_401_senza_e_con_password_sbagliata(client, modello):
    for header in ({}, {"Authorization": "Bearer sbagliata"}):
        r = TestClient(app).post("/ask/stream", json={"domanda": "ciao"}, headers=header)
        assert r.status_code == 401 and r.headers["content-type"].startswith("application/json")
        assert r.headers["www-authenticate"] == "Bearer"
    assert modello.calls == ()


@pytest.mark.parametrize("corpo", [{"domanda": ""}, {"domanda": "x" * 2001}, {"domanda": "a", "sessione": "s" * 101}, {}])
def test_422_prima_dello_stream(client, modello, corpo):
    r = client.post("/ask/stream", json=corpo)
    assert r.status_code == 422 and r.headers["content-type"].startswith("application/json")
    assert modello.calls == ()


def test_503_senza_password_configurata(client, monkeypatch):
    monkeypatch.delenv("PASSWORD_APP")
    r = _stream(client)
    assert r.status_code == 503 and r.headers["content-type"].startswith("application/json")


def test_429_stesso_contatore_di_ask(client, modello, monkeypatch):
    monkeypatch.setitem(CONFIG, "rate_limit_richieste", 2)
    sicurezza.azzera_limiti()
    modello.extend([_risposta(), _risposta()])
    assert client.post("/ask", json={"domanda": "uno"}).status_code == 200
    assert _stream(client, "due").status_code == 200
    r = _stream(client, "tre")
    assert r.status_code == 429 and r.headers["content-type"].startswith("application/json")
    assert int(r.headers["retry-after"]) >= 1
    assert client.post("/ask", json={"domanda": "quattro"}).status_code == 429


def test_preflight_cors(client):
    r = client.options("/ask/stream", headers={
        "Origin": CONFIG["origini_chat"][0],
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "authorization,content-type",
    })
    assert r.status_code == 200 and "authorization" in r.headers["access-control-allow-headers"].lower()


# --- log ---

def test_log_stream_uno_e_ask_zero(client, modello, caplog):
    modello.extend([_chiamata("cerca_testo", {"termine": "SH8"}), _risposta("RISPOSTA-RISERVATA"), _risposta("x")])
    with caplog.at_level(logging.INFO, logger="api.domande"):
        _stream(client, DOMANDA_SEGRETA)
        client.post("/ask", json={"domanda": "ciao"})
    righe = [r.getMessage() for r in caplog.records if r.getMessage().startswith("ask ")]
    assert "tool=['cerca_testo'] token_in=17 token_out=8 esito=ok stream=1" in righe[0]
    assert righe[1].endswith("esito=ok stream=0")
    assert DOMANDA_SEGRETA not in caplog.text and "RISPOSTA-RISERVATA" not in caplog.text


# --- disconnessione del client ---

def _lento(modello):
    async def lenta(chiamata):
        await asyncio.sleep(30)
        return _risposta()

    modello.extend([ModelStep.respond(lenta)])


def _spia_cancel(monkeypatch):
    chiamate = []
    originale = RunResultStreaming.cancel

    def spia(self, *a, **k):
        chiamate.append(1)
        return originale(self, *a, **k)

    monkeypatch.setattr(RunResultStreaming, "cancel", spia)
    return chiamate


def test_cancellazione_del_task_annulla_il_run(client, modello, monkeypatch, caplog):
    _lento(modello)
    chiamate = _spia_cancel(monkeypatch)

    async def prova():
        gen = domande._flusso(DOMANDA_SEGRETA, domande._sessione(domande.DomandaIn(domanda="x")))

        async def consuma():
            async for _ in gen:
                pass

        task = asyncio.create_task(consuma())
        await asyncio.sleep(0.3)  # il run è partito e aspetta il modello
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0.05)

    with caplog.at_level(logging.INFO, logger="api.domande"):
        asyncio.run(prova())
    assert chiamate, "run_streamed.cancel() non chiamato"
    righe = [r.getMessage() for r in caplog.records if r.getMessage().startswith("ask ")]
    assert len(righe) == 1 and "esito=annullato stream=1" in righe[0]
    assert "esito=errore" not in caplog.text and DOMANDA_SEGRETA not in caplog.text


def test_chiusura_del_generatore_annulla_il_run(client, modello, monkeypatch, caplog):
    _lento(modello)
    chiamate = _spia_cancel(monkeypatch)

    async def prova():
        gen = domande._flusso("ciao", domande._sessione(domande.DomandaIn(domanda="x")))
        assert await gen.__anext__() == ": stream\n\n"
        await asyncio.sleep(0.3)
        await gen.aclose()

    with caplog.at_level(logging.INFO, logger="api.domande"):
        asyncio.run(prova())
    assert chiamate
    assert "esito=annullato stream=1" in caplog.text


def test_esito_ok_non_e_annullato(client, modello, caplog):
    modello.extend([_risposta("Ciao.")])
    with caplog.at_level(logging.INFO, logger="api.domande"):
        _stream(client)
    assert "esito=ok stream=1" in caplog.text and "annullato" not in caplog.text
