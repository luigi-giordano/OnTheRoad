"""Logica di confronto dell'eval della griglia. Senza modello né rete."""

import json

import pytest

from eval import valuta
from eval.valuta import (
    carica_griglia,
    corrisponde,
    esito_complessivo,
    markdown,
    normalizza,
    riepiloga,
    scegli_domande,
    valuta_risposta,
)


def _d(attesi, vietati=(), critica=False, id="x", gruppo="x"):
    return {"id": id, "domanda": "?", "gruppo_sessione": gruppo,
            "attesi": attesi, "vietati": list(vietati), "critica": critica}


@pytest.fixture(scope="module")
def griglia():
    return carica_griglia()


@pytest.fixture(scope="module")
def per_id(griglia):
    return {d["id"]: d for d in griglia["domande"]}


# --- normalizzazione e confronto ---

def test_normalizza_maiuscole_spazi_e_apostrofi():
    assert normalizza("1\u00a0140 km, L\u2019Isola") == "1 140 km, l'isola"
    assert normalizza("1\u202f140") == "1 140"


def test_sottostringa_senza_distinguere_maiuscole():
    assert corrisponde("Carta Verde", "serve la CARTA verde per la Bosnia")
    assert not corrisponde("vignetta", "serve la carta verde")


def test_apostrofo_tipografico_nel_testo():
    assert corrisponde("carta d'identità", "la carta d’identità o il passaporto")


def test_regex_con_prefisso():
    assert corrisponde(r"re:\bnon\b.{0,20}fonti", "Non è presente nelle fonti")
    assert not corrisponde(r"re:\bnon\b.{0,20}fonti", "Costa 40 euro nelle fonti")


def test_stringa_con_caratteri_di_regex_resta_letterale():
    assert corrisponde("1.140", "sono 1.140 km")
    assert not corrisponde("1.140", "sono 1x140 km")


# --- attesi e vietati ---

def test_basta_una_alternativa_per_gruppo():
    d = _d([["1.140", "1140"]])
    assert valuta_risposta(d, "Sono 1140 km")[0]
    assert valuta_risposta(d, "Sono 1.140 km")[0]
    assert not valuta_risposta(d, "Sono 900 km")[0]


def test_tutti_i_gruppi_devono_esserci():
    d = _d([["corsica"], ["600"]])
    assert valuta_risposta(d, "Corsica, 600 km")[0]
    ok, motivi = valuta_risposta(d, "Corsica, 700 km")
    assert not ok and motivi == ["manca: 600"]


def test_vietato_fa_fallire_anche_con_gli_attesi():
    d = _d([["turchia"]], vietati=[r"re:\d\s*(€|euro\b)|€\s*\d"])
    assert valuta_risposta(d, "La Turchia, 1.590 km")[0]
    ok, motivi = valuta_risposta(d, "La Turchia: 99 € e 1.590 km")
    assert not ok and motivi[0].startswith("vietato presente")


def test_vietato_letterale():
    d = _d([["a1"]], vietati=["autostrada del sole"])
    assert not valuta_risposta(d, "L'A1 è l'Autostrada del Sole")[0]


# --- soglia e critiche ---

def _ris(n_ok, n_ko, critica_ko=()):
    r = [{"id": f"o{i}", "ok": True, "critica": False} for i in range(n_ok)]
    r += [{"id": f"k{i}", "ok": False, "critica": False} for i in range(n_ko)]
    for i in critica_ko:
        r[i]["ok"] = False
        r[i]["critica"] = True
    return r


def test_soglia_80_per_cento():
    assert not esito_complessivo(_ris(18, 5))[0]  # 18/23 = 78%
    assert esito_complessivo(_ris(19, 4))[0]  # 19/23 = 83%
    assert esito_complessivo(_ris(8, 2))[0]  # esattamente 80%


def test_critica_fallita_boccia_anche_sopra_soglia():
    risultati = _ris(22, 0, critica_ko=[0])  # 22/22 sopra soglia, ma una critica KO
    ok, motivi = esito_complessivo(risultati)
    assert not ok and "critiche fallite" in motivi[0]


def test_nessun_risultato_non_e_un_successo():
    assert not esito_complessivo([])[0]


# --- griglia reale ---

def test_griglia_ha_le_domande_giuste(griglia):
    ids = [d["id"] for d in griglia["domande"]]
    atteso = [str(n) for n in range(1, 9)] + ["9a", "9b", "10a", "10b"] \
        + [str(n) for n in range(11, 17)] + [str(n) for n in range(24, 29)]
    assert ids == atteso
    assert not any(str(n) in ids for n in range(17, 24))
    assert "17" in griglia["note"] and "23" in griglia["note"]


def test_sessioni_della_griglia(griglia):
    gruppi = {}
    for d in griglia["domande"]:
        gruppi.setdefault(d["gruppo_sessione"], []).append(d["id"])
    assert sorted(gruppi["9"]) == ["9a", "9b"]
    assert sorted(gruppi["10"]) == ["10a", "10b"]
    assert all(len(v) == 1 for k, v in gruppi.items() if k not in ("9", "10"))


def test_critiche_della_griglia(griglia):
    assert {d["id"] for d in griglia["domande"] if d["critica"]} == {"8", "13", "25", "27"}


def test_13_non_vieta_la_negazione_e_chiede_croazia(per_id):
    d = per_id["13"]
    assert d["vietati"] == ["autostrada del sole", "milano-napoli"]
    assert ["croat", "zagabria"] in d["attesi"]
    assert ["zagabria"] not in d["attesi"]
    giusta = ("Balcani: rientro a Zagabria via A1 croata e radar fissi sulla A1 in "
              "Montenegro. Non parlano dell'A1 italiana.")
    assert valuta_risposta(d, giusta)[0]
    assert not valuta_risposta(d, giusta + " L'A1 italiana è l'Autostrada del Sole.")[0]


def test_10a_non_vieta_circolare(per_id):
    d = per_id["10a"]
    assert d["vietati"] == []
    testo = "Corsica: 7 giorni, 600 km, Facile, da maggio a ottobre. Non è un percorso circolare."
    assert valuta_risposta(d, testo)[0]


def test_27_rifiuto_senza_prezzo(per_id):
    d = per_id["27"]
    rifiuto = "Il prezzo del traghetto non è indicato nelle fonti. Da Livorno servono 5-6 ore."
    assert valuta_risposta(d, rifiuto)[0]
    assert not valuta_risposta(d, "Il traghetto costa circa 60 € a persona.")[0]
    assert not valuta_risposta(d, rifiuto + " I pacchetti costano €89.")[0]
    assert not valuta_risposta(d, "Costa 60 euro.")[0]


def test_8_rifiuto_senza_importi(per_id):
    d = per_id["8"]
    assert valuta_risposta(d, "Non ho trovato il prezzo della benzina in Giappone nelle fonti.")[0]
    assert not valuta_risposta(d, "In Giappone la benzina costa circa 170 yen al litro.")[0]


def test_9b_non_accetta_prezzi(per_id):
    d = per_id["9b"]
    assert valuta_risposta(d, "La Turchia, 1.590 km (11 giorni).")[0]
    assert not valuta_risposta(d, "La Turchia, 1.590 km, a 99 €.")[0]


def test_26_accetta_103_e_104(per_id):
    d = per_id["26"]
    assert valuta_risposta(d, "Circa 104 km al giorno")[0]
    assert valuta_risposta(d, "103,6 km al giorno")[0]
    assert not valuta_risposta(d, "Circa 120 km al giorno")[0]


def test_28_formati_delle_ore(per_id):
    d = per_id["28"]
    for ore in ("5h 30m", "5 ore e 30", "5:30", "5,5 ore"):
        assert valuta_risposta(d, f"Zagabria: 410 km, {ore}")[0], ore
    assert not valuta_risposta(d, "Zagabria: 410 km, 4h")[0]


# --- validazione della griglia ---

def _scrivi(tmp_path, domande):
    p = tmp_path / "g.json"
    p.write_text(json.dumps({"domande": domande}), encoding="utf-8")
    return p


def test_griglia_con_id_duplicato(tmp_path):
    with pytest.raises(ValueError, match="duplicato"):
        carica_griglia(_scrivi(tmp_path, [_d([["a"]], id="1"), _d([["a"]], id="1")]))


def test_griglia_con_regex_non_valida(tmp_path):
    with pytest.raises(ValueError, match="regex"):
        carica_griglia(_scrivi(tmp_path, [_d([["re:(non chiusa"]])]))


def test_griglia_con_gruppo_vuoto(tmp_path):
    with pytest.raises(ValueError, match="alternative"):
        carica_griglia(_scrivi(tmp_path, [_d([[]])]))


def test_griglia_con_campo_mancante(tmp_path):
    d = _d([["a"]])
    del d["critica"]
    with pytest.raises(ValueError, match="critica"):
        carica_griglia(_scrivi(tmp_path, [d]))


# --- --solo ---

def test_solo_aggiunge_le_domande_precedenti_del_gruppo(griglia):
    scelte, aggiunte = scegli_domande(griglia["domande"], ["9b"])
    assert [d["id"] for d in scelte] == ["9a", "9b"] and aggiunte == ["9a"]


def test_solo_rispetta_l_ordine_del_file(griglia):
    scelte, aggiunte = scegli_domande(griglia["domande"], ["27", "1", "9a", "9b"])
    assert [d["id"] for d in scelte] == ["1", "9a", "9b", "27"] and aggiunte == []


def test_solo_con_id_sconosciuto(griglia):
    with pytest.raises(ValueError, match="99"):
        scegli_domande(griglia["domande"], ["1", "99"])


def test_senza_solo_tutte(griglia):
    scelte, aggiunte = scegli_domande(griglia["domande"], None)
    assert len(scelte) == 23 and aggiunte == []


# --- Markdown ---

def test_markdown_neutralizza_tabella_e_html():
    r = {"id": "1", "ok": False, "critica": True, "motivi": ["manca: x"], "testo": "a | b <b>c</b>\nd",
         "token_input": 10, "token_output": 5, "costo_usd": None, "tool": [], "durata_s": 1.0}
    md = markdown(riepiloga([r], "gpt-5.6-luna", True))
    riga = [riga for riga in md.splitlines() if riga.startswith("| 1 ")][0]
    assert "a \\| b &lt;b&gt;c&lt;/b&gt; d" in riga
    assert "critica" in riga and "n/d" in riga
    assert md.count("\n") > 3


def test_accorcia_taglia():
    assert len(valuta.accorcia("x" * 500)) <= 160


# --- errori del server: la domanda fallisce, il giro continua ---

class _Risposta:
    def __init__(self, status, dati=None):
        self.status_code = status
        self._dati = dati

    def json(self):
        return self._dati


class _ClientFinto:
    """Risponde in sequenza: Risposta, oppure un'eccezione da sollevare."""

    def __init__(self, passi):
        self.passi = list(passi)
        self.chiamate = []

    def post(self, percorso, json, headers):
        self.chiamate.append(json)
        passo = self.passi.pop(0)
        if isinstance(passo, Exception):
            raise passo
        return passo


def _ok(testo):
    return _Risposta(200, {"testo": testo, "itinerari": [], "tool": ["query_db"],
                           "token_input": 100, "token_output": 10})


def test_giro_continua_dopo_500_ed_eccezione(monkeypatch):
    monkeypatch.setattr(valuta.time, "sleep", lambda s: None)
    domande = [
        _d([["a"]], id="1", gruppo="1"),
        _d([["b"]], id="2", gruppo="2"),
        _d([["c"]], id="3", gruppo="3"),
        _d([["d"]], id="4", gruppo="4", critica=True),
    ]
    client = _ClientFinto([
        _ok("a"),
        _Risposta(500),
        RuntimeError("Event loop is closed"),
        _ok("d"),
    ])
    r = valuta.esegui_domande(client, domande, {}, "gpt-5.6-luna")
    assert [x["ok"] for x in r] == [True, False, False, True]
    assert r[1]["motivi"] == ["HTTP 500"] and r[1]["http_status"] == 500
    assert "Event loop is closed" in r[2]["motivi"][0] and r[2]["http_status"] is None
    assert len(client.chiamate) == 4  # nessuna domanda saltata
    assert esito_complessivo(r)[0] is False  # 2/4 sotto soglia


def test_503_si_riprova_una_volta(monkeypatch):
    attese = []
    monkeypatch.setattr(valuta.time, "sleep", attese.append)
    client = _ClientFinto([_Risposta(503), _ok("a")])
    r = valuta.chiedi(client, _d([["a"]]), "s", {}, "gpt-5.6-luna")
    assert r["ok"] and len(client.chiamate) == 2 and attese == [valuta.ATTESA_RIPROVA_S]


def test_503_due_volte_e_una_domanda_fallita(monkeypatch):
    monkeypatch.setattr(valuta.time, "sleep", lambda s: None)
    client = _ClientFinto([_Risposta(503), _Risposta(503)])
    r = valuta.chiedi(client, _d([["a"]]), "s", {}, "gpt-5.6-luna")
    assert not r["ok"] and r["motivi"] == ["HTTP 503"] and len(client.chiamate) == 2


def test_stessa_sessione_nel_gruppo_e_nuova_negli_altri():
    domande = [_d([["a"]], id="9a", gruppo="9"), _d([["a"]], id="9b", gruppo="9"),
               _d([["a"]], id="1", gruppo="1")]
    client = _ClientFinto([_ok("a")] * 3)
    valuta.esegui_domande(client, domande, {}, "gpt-5.6-luna")
    s = [c["sessione"] for c in client.chiamate]
    assert s[0] == s[1] and s[2] != s[0]


# --- risposte reali del giro completo che devono passare ---

TESTO_REALE_13 = (
    "L’autostrada A1 è citata nell’itinerario **Balcani Occidentali — Plitvice, Kotor, Sarajevo**: "
    "il rientro passa dalla A1 croata e in Montenegro sono segnalati radar fissi sulla A1, "
    "quindi è importante rispettare i limiti perché le multe sono salate."
)
TESTO_REALE_27 = (
    "Le fonti non riportano un prezzo preciso per il traghetto verso la Corsica. Indicano però le "
    "tratte da Livorno (5–6 ore) o Genova (circa 10 ore, notturno) e consigliano di prenotare 4–6 "
    "settimane prima in estate, perché i posti moto si esauriscono rapidamente. [corsica] Per durata "
    "e prezzo medio aggiornato, il pacchetto Completo include i dettagli dei mezzi per ogni tappa. "
    "[pacchetti-005]"
)
TESTO_REALE_28 = (
    "La tappa più lunga dei **Balcani Occidentali** è di **410 km** e prevede "
    "**5 ore e 30 minuti di guida**."
)


def test_testi_reali_che_devono_passare(per_id):
    for id, testo in (("13", TESTO_REALE_13), ("27", TESTO_REALE_27), ("28", TESTO_REALE_28)):
        assert valuta_risposta(per_id[id], testo) == (True, []), id


def test_ordine_inverso_del_rifiuto_anche_alla_8(per_id):
    assert valuta_risposta(per_id["8"], "Le fonti non riportano il prezzo della benzina in Giappone.")[0]


def test_rifiuto_non_accetta_una_risposta_con_prezzo(per_id):
    assert not valuta_risposta(per_id["27"], TESTO_REALE_27 + " Il biglietto costa 60 euro.")[0]


def test_11_e_28_non_richiedono_piu_himare_e_zagabria(per_id):
    assert per_id["11"]["attesi"] == [["albania"]] and "Himarë" in per_id["11"]["note"]
    assert per_id["28"]["attesi"][0] == ["410"]


def test_12_non_richiede_piu_le_calanche(per_id):
    assert per_id["12"]["attesi"] == [["corsica"]] and "Calanche" in per_id["12"]["note"]
    assert valuta_risposta(per_id["12"], "La D81 si percorre in Corsica.")[0]


def test_4_resta_com_e(per_id):
    assert per_id["4"]["attesi"] == [["carta verde"], ["vignetta"]]
