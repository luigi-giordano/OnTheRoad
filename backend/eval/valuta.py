"""Eval automatica della griglia (docs/domande.md, sezione "Eval automatica").

Esegue le domande di eval/griglia.json sull'agente online VERO (POST /ask in-process,
come in produzione), confronta ogni risposta con attesi e vietati e restituisce
exit code 1 se passa meno dell'80% o se fallisce una domanda critica.

Da backend/:
    python -m eval.valuta                      (tutta la griglia)
    python -m eval.valuta --solo 1,9a,9b       (poche domande, in locale)

Sessioni, richieste e rate limit: DB temporanei, mai quelli veri.
La logica di confronto (prime funzioni) e' pura: la provano i test senza modello.
"""

import argparse
import json
import os
import re
import secrets
import sys
import tempfile
import time
import uuid
from pathlib import Path

GRIGLIA = Path(__file__).with_name("griglia.json")
SOGLIA = 0.8
PREFISSO_REGEX = "re:"
ATTESA_RIPROVA_S = 5


# --- confronto (puro, senza modello) ---------------------------------------------------


def normalizza(testo: str) -> str:
    """Minuscole, spazi non separabili come spazi, apostrofi e virgolette tipografici dritti."""
    for strano, normale in (
        ("\u00a0", " "), ("\u202f", " "), ("\u2009", " "),
        ("\u2019", "'"), ("\u2018", "'"), ("\u201c", '"'), ("\u201d", '"'),
    ):
        testo = testo.replace(strano, normale)
    return testo.lower()


def corrisponde(pattern: str, testo: str) -> bool:
    """`re:...` = regex (search, senza distinguere maiuscole); altrimenti sottostringa."""
    t = normalizza(testo)
    if pattern.startswith(PREFISSO_REGEX):
        return re.search(pattern[len(PREFISSO_REGEX):], t, re.IGNORECASE | re.DOTALL) is not None
    return normalizza(pattern) in t


def valuta_risposta(domanda: dict, testo: str) -> tuple[bool, list[str]]:
    """(ok, motivi). Ogni gruppo di `attesi` vuole almeno una alternativa; nessun `vietati`."""
    motivi = []
    for gruppo in domanda["attesi"]:
        if not any(corrisponde(alt, testo) for alt in gruppo):
            motivi.append("manca: " + " | ".join(gruppo))
    for vietato in domanda["vietati"]:
        if corrisponde(vietato, testo):
            motivi.append("vietato presente: " + vietato)
    return not motivi, motivi


def esito_complessivo(risultati: list[dict], soglia: float = SOGLIA) -> tuple[bool, list[str]]:
    """(ok, motivi): passate/totale >= soglia e nessuna domanda critica fallita."""
    motivi = []
    totale = len(risultati)
    passate = sum(1 for r in risultati if r["ok"])
    if totale == 0:
        return False, ["nessuna domanda eseguita"]
    if passate / totale < soglia:
        motivi.append(f"passate {passate}/{totale} ({passate / totale:.0%}), soglia {soglia:.0%}")
    critiche = [r["id"] for r in risultati if r["critica"] and not r["ok"]]
    if critiche:
        motivi.append("critiche fallite: " + ", ".join(critiche))
    return not motivi, motivi


def carica_griglia(percorso: Path = GRIGLIA) -> dict:
    """Legge e valida la griglia. ValueError (in italiano) se non e' valida."""
    dati = json.loads(Path(percorso).read_text(encoding="utf-8"))
    domande = dati.get("domande")
    if not domande:
        raise ValueError("la griglia non ha domande")
    visti = set()
    for d in domande:
        for campo in ("id", "domanda", "gruppo_sessione", "attesi", "vietati", "critica"):
            if campo not in d:
                raise ValueError(f"domanda {d.get('id', '?')}: manca il campo '{campo}'")
        if d["id"] in visti:
            raise ValueError(f"id duplicato: {d['id']}")
        visti.add(d["id"])
        if not d["attesi"] or any(not g for g in d["attesi"]):
            raise ValueError(f"domanda {d['id']}: ogni gruppo di 'attesi' deve avere alternative")
        for pattern in [alt for g in d["attesi"] for alt in g] + list(d["vietati"]):
            if pattern.startswith(PREFISSO_REGEX):
                try:
                    re.compile(pattern[len(PREFISSO_REGEX):])
                except re.error as e:
                    raise ValueError(f"domanda {d['id']}: regex non valida {pattern!r} ({e})")
    return dati


def scegli_domande(domande: list[dict], solo: list[str] | None) -> tuple[list[dict], list[str]]:
    """Domande da eseguire, in ordine di file, e id aggiunti perche' precedono nello stesso
    gruppo di sessione (un follow-up da solo non ha senso). `solo` None = tutte."""
    if not solo:
        return list(domande), []
    ids = {d["id"] for d in domande}
    sconosciuti = [s for s in solo if s not in ids]
    if sconosciuti:
        raise ValueError("id non in griglia: " + ", ".join(sconosciuti))
    scelte, aggiunte = [], []
    for i, d in enumerate(domande):
        if d["id"] in solo:
            for prima in domande[:i]:
                if prima["gruppo_sessione"] == d["gruppo_sessione"] and prima["id"] not in solo \
                        and prima["id"] not in aggiunte:
                    aggiunte.append(prima["id"])
    for d in domande:
        if d["id"] in solo or d["id"] in aggiunte:
            scelte.append(d)
    return scelte, aggiunte


# --- uscite -------------------------------------------------------------------------------


def accorcia(testo: str, n: int = 160) -> str:
    """Per il Markdown: una riga, senza | ne' HTML, tagliata a n caratteri."""
    t = " ".join(testo.split())
    if len(t) > n:
        t = t[: n - 1].rstrip() + "…"
    return t.replace("|", "\\|").replace("<", "&lt;").replace(">", "&gt;")


def tabella_terminale(risultati: list[dict]) -> str:
    righe = [f"{'#':<5}{'esito':<6}{'crit':<5}{'tool':>5}{'tok in':>9}{'tok out':>9}{'sec':>7}  note"]
    for r in risultati:
        righe.append(
            f"{r['id']:<5}{'OK' if r['ok'] else 'KO':<6}{'*' if r['critica'] else '':<5}"
            f"{len(r['tool']):>5}{r['token_input']:>9}{r['token_output']:>9}{r['durata_s']:>7.1f}"
            f"  {'; '.join(r['motivi'])}"
        )
    return "\n".join(righe)


def markdown(riepilogo: dict) -> str:
    righe = [
        "## Eval della griglia",
        "",
        f"Modello `{riepilogo['modello']}`, critico {'acceso' if riepilogo['critico'] else 'spento'}: "
        f"**{riepilogo['passate']}/{riepilogo['totale']}** "
        f"({'OK' if riepilogo['ok'] else 'FALLITA'}; soglia {riepilogo['soglia']:.0%}).",
        "",
        "| # | esito | risposta | token in/out | costo |",
        "| --- | --- | --- | --- | --- |",
    ]
    for r in riepilogo["risultati"]:
        esito = "✅" if r["ok"] else ("❌ **critica**" if r["critica"] else "❌")
        costo = f"${r['costo_usd']:.4f}" if r["costo_usd"] is not None else "n/d"
        cella = accorcia(r["testo"]) or "(nessuna risposta)"
        if r["motivi"]:
            cella += " — _" + accorcia("; ".join(r["motivi"]), 200) + "_"
        righe.append(
            f"| {r['id']} | {esito} | {cella} | {r['token_input']}/{r['token_output']} | {costo} |"
        )
    totale = riepilogo["costo_totale_usd"]
    righe += [
        "",
        f"Token {riepilogo['token_input']}/{riepilogo['token_output']}, "
        f"costo stimato {'$%.4f' % totale if totale is not None else 'n/d'} "
        "(per difetto: i token del critico LLM non sono inclusi).",
    ]
    if riepilogo["motivi"]:
        righe += ["", "**Esito:** " + accorcia("; ".join(riepilogo["motivi"]), 300)]
    return "\n".join(righe) + "\n"


# --- esecuzione (agente vero) --------------------------------------------------------------


def _costo(modello: str, token_in: int, token_out: int) -> float | None:
    try:
        from aikit.llm_client import cost_usd

        return cost_usd(modello, token_in, token_out)
    except KeyError:
        return None  # modello senza prezzo in PRICING


def chiedi(client, d: dict, sessione: str, intestazione: dict, modello: str) -> dict:
    """Una domanda a POST /ask. Qualsiasi errore (eccezione o status != 200) e' una domanda
    fallita con il motivo scritto: il giro continua. Un solo retry su 429/503."""
    inizio = time.perf_counter()
    r = {
        "id": d["id"], "domanda": d["domanda"], "critica": d["critica"], "ok": False,
        "motivi": [], "http_status": None, "testo": "", "itinerari": [], "tool": [],
        "token_input": 0, "token_output": 0, "costo_usd": None, "durata_s": 0.0,
    }
    try:
        for tentativo in (1, 2):
            risposta = client.post(
                "/ask", json={"domanda": d["domanda"], "sessione": sessione}, headers=intestazione
            )
            if risposta.status_code in (429, 503) and tentativo == 1:
                time.sleep(ATTESA_RIPROVA_S)
                continue
            break
        r["http_status"] = risposta.status_code
        if risposta.status_code != 200:
            r["motivi"] = [f"HTTP {risposta.status_code}"]
        else:
            dati = risposta.json()
            r.update(
                testo=dati["testo"], itinerari=dati["itinerari"], tool=dati["tool"],
                token_input=dati["token_input"], token_output=dati["token_output"],
            )
            r["costo_usd"] = _costo(modello, r["token_input"], r["token_output"])
            r["ok"], r["motivi"] = valuta_risposta(d, r["testo"])
    except Exception as e:  # noqa: BLE001 - il giro deve continuare qualunque cosa succeda
        r["ok"], r["motivi"] = False, [f"errore: {type(e).__name__}: {e}"[:200]]
    r["durata_s"] = round(time.perf_counter() - inizio, 2)
    return r


def esegui_domande(client, domande: list[dict], intestazione: dict, modello: str) -> list[dict]:
    """Le domande nell'ordine; una sessione per gruppo_sessione."""
    sessioni: dict[str, str] = {}
    risultati = []
    for d in domande:
        sid = sessioni.setdefault(
            d["gruppo_sessione"], f"eval-{d['gruppo_sessione']}-{uuid.uuid4().hex[:8]}"
        )
        r = chiedi(client, d, sid, intestazione, modello)
        print(f"  {d['id']:<4} {'OK' if r['ok'] else 'KO'}  {r['durata_s']:5.1f}s", flush=True)
        risultati.append(r)
    return risultati


def esegui(domande: list[dict], critico: bool = True) -> list[dict]:
    """POST /ask in-process su un solo client (un solo event loop per tutto il giro)."""
    from fastapi.testclient import TestClient

    import documenti
    from config import CONFIG

    temporanea = Path(tempfile.mkdtemp(prefix="eval-"))
    CONFIG["sessioni_db"] = temporanea / "sessioni.db"
    CONFIG["richieste_db"] = temporanea / "richieste.db"
    CONFIG["critico"] = critico
    CONFIG["rate_limit_richieste"] = 10**6  # un solo client, in locale: niente 429 inutili
    password = secrets.token_hex(16)
    os.environ["PASSWORD_APP"] = password

    costruito, n_chunk, _ = documenti.assicura_indice()
    print(f"indice Chroma: {n_chunk} chunk ({'costruito ora' if costruito else 'gia presente'})")

    from api.main import app

    # `with`: un solo loop e un solo lifespan. Il lifespan crea solo cartelle (quelle di CONFIG,
    # gia' puntate alla cartella temporanea per sessioni e richieste) e assicura l'indice.
    with TestClient(app, raise_server_exceptions=False) as client:
        return esegui_domande(
            client, domande, {"Authorization": f"Bearer {password}"}, CONFIG["modello"]
        )


def riepiloga(risultati: list[dict], modello: str, critico: bool) -> dict:
    ok, motivi = esito_complessivo(risultati)
    costi = [r["costo_usd"] for r in risultati]
    return {
        "modello": modello, "critico": critico, "soglia": SOGLIA, "ok": ok, "motivi": motivi,
        "totale": len(risultati), "passate": sum(1 for r in risultati if r["ok"]),
        "token_input": sum(r["token_input"] for r in risultati),
        "token_output": sum(r["token_output"] for r in risultati),
        "costo_totale_usd": None if any(c is None for c in costi) else sum(costi),
        "risultati": risultati,
    }


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(errors="replace")
    # Prima di importare agents/api: niente tracing verso OpenAI (in locale e' acceso di default).
    os.environ.setdefault("OPENAI_AGENTS_DISABLE_TRACING", "1")
    p = argparse.ArgumentParser(description="Eval automatica della griglia sull'agente online.")
    p.add_argument("--solo", help="id separati da virgola, es. 1,9a,9b")
    p.add_argument("--out", default="eval-risultati.json", help="file JSON dei risultati")
    p.add_argument("--griglia", default=str(GRIGLIA), help="file della griglia")
    p.add_argument("--senza-critico", action="store_true", help="spegne il critico dei numeri")
    args = p.parse_args(argv)

    try:
        domande, aggiunte = scegli_domande(
            carica_griglia(Path(args.griglia))["domande"],
            [s.strip() for s in args.solo.split(",") if s.strip()] if args.solo else None,
        )
    except (ValueError, OSError, json.JSONDecodeError) as e:
        print(f"Griglia non valida: {e}", file=sys.stderr)
        return 2
    if aggiunte:
        print("Aggiunte per la sessione (domande precedenti del gruppo): " + ", ".join(aggiunte))

    from dotenv import load_dotenv

    load_dotenv()
    from config import CONFIG

    if not os.environ.get("OPENAI_API_KEY"):
        print("Manca OPENAI_API_KEY (variabile d'ambiente o .env).", file=sys.stderr)
        return 2
    if not CONFIG["db_path"].exists():
        print(f"Manca {CONFIG['db_path']}: esegui crea_db.py.", file=sys.stderr)
        return 2

    critico = not args.senza_critico
    risultati = esegui(domande, critico)
    riepilogo = riepiloga(risultati, CONFIG["modello"], critico)

    print("\n" + tabella_terminale(risultati))
    print(f"\nPassate {riepilogo['passate']}/{riepilogo['totale']} — "
          f"token {riepilogo['token_input']}/{riepilogo['token_output']} — costo stimato "
          f"{'$%.4f' % riepilogo['costo_totale_usd'] if riepilogo['costo_totale_usd'] is not None else 'n/d'}")
    print("ESITO: " + ("OK" if riepilogo["ok"] else "FALLITA — " + "; ".join(riepilogo["motivi"])))

    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(riepilogo, ensure_ascii=False, indent=2), encoding="utf-8")
    sommario = os.environ.get("GITHUB_STEP_SUMMARY")
    if sommario:
        with open(sommario, "a", encoding="utf-8") as f:
            f.write(markdown(riepilogo))
    return 0 if riepilogo["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
