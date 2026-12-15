"""Tool sui dati strutturati: text-to-SQL in sola lettura (pattern di M3·L8).

La sicurezza sta nel codice, non nelle istruzioni:
- connessione in sola lettura (mode=ro)
- una sola istruzione, solo SELECT
- massimo CONFIG['limite_righe'] righe
Gli errori tornano come testo, così il modello può correggersi e riprovare.
"""

import logging
import sqlite3

from config import CONFIG
from modelli import Itinerario, Richiesta

log_richieste = logging.getLogger("richieste")


def esegui_select(sql: str) -> str:
    sql = sql.strip().rstrip(";").strip()
    if ";" in sql:
        return "Errore: una sola istruzione SQL per volta."
    if not sql.lower().startswith(("select", "with")):
        return "Errore: sono permesse solo query SELECT."
    uri = f"file:{CONFIG['db_path'].as_posix()}?mode=ro"
    try:
        con = sqlite3.connect(uri, uri=True)
        try:
            cur = con.execute(sql)
            colonne = [c[0] for c in cur.description]
            righe = cur.fetchmany(CONFIG["limite_righe"] + 1)
        finally:
            con.close()
    except sqlite3.Error as e:
        return f"Errore: {e}"

    if not righe:
        return "Nessun risultato."
    tagliato = len(righe) > CONFIG["limite_righe"]
    righe = righe[: CONFIG["limite_righe"]]
    testo = (
        " | ".join(colonne)
        + "\n"
        + "\n".join(" | ".join("" if v is None else str(v) for v in r) for r in righe)
    )
    if tagliato:
        testo += f"\n[Mostrate solo le prime {CONFIG['limite_righe']} righe: restringi la query.]"
    return testo


SQL_TESTI = """
SELECT i.titolo, 'riassunto', i.riassunto
  FROM itinerari i WHERE i.riassunto LIKE :p
UNION ALL
SELECT i.titolo, 'tappa: ' || t.nome, t.note
  FROM tappe t JOIN itinerari i ON i.id = t.itinerario_id
 WHERE t.note LIKE :p
UNION ALL
SELECT i.titolo, 'mezzo, tappa: ' || t.nome, m.mezzo
  FROM mezzi_tappa m
  JOIN tappe t ON t.itinerario_id = m.itinerario_id AND t.ordine = m.ordine
  JOIN itinerari i ON i.id = m.itinerario_id
 WHERE m.mezzo LIKE :p
UNION ALL
SELECT i.titolo, 'consiglio', c.testo
  FROM consigli c JOIN itinerari i ON i.id = c.itinerario_id
 WHERE c.testo LIKE :p
UNION ALL
SELECT i.titolo, 'documento', d.testo
  FROM documenti d JOIN itinerari i ON i.id = d.itinerario_id
 WHERE d.testo LIKE :p
UNION ALL
SELECT i.titolo, 'vaccinazione', v.testo
  FROM vaccinazioni v JOIN itinerari i ON i.id = v.itinerario_id
 WHERE v.testo LIKE :p
"""


def cerca_nei_testi(termine: str) -> str:
    """Cerca un termine in tutti i campi di testo, con una UNION ALL già scritta.

    Il termine passa come parametro (:p), mai dentro la stringa SQL:
    niente injection, e gli apostrofi non rompono la query.
    """
    termine = termine.strip()
    if not termine:
        return "Errore: termine vuoto."
    uri = f"file:{CONFIG['db_path'].as_posix()}?mode=ro"
    try:
        con = sqlite3.connect(uri, uri=True)
        try:
            righe = con.execute(SQL_TESTI, {"p": f"%{termine}%"}).fetchmany(
                CONFIG["limite_righe"] + 1
            )
        finally:
            con.close()
    except sqlite3.Error as e:
        return f"Errore: {e}"

    if not righe:
        return f"Nessun testo contiene '{termine}'."
    tagliato = len(righe) > CONFIG["limite_righe"]
    righe = righe[: CONFIG["limite_righe"]]
    testo = "itinerario | campo | testo\n" + "\n".join(" | ".join(r) for r in righe)
    if tagliato:
        testo += f"\n[Mostrate solo le prime {CONFIG['limite_righe']} righe: usa un termine più specifico.]"
    return testo


def carica_itinerario(id_: str) -> Itinerario | None:
    """Costruisce un Itinerario dal DB, senza LLM: dati esatti per il frontend.

    Restituisce None se l'id non esiste. Se i dati nel DB sono incoerenti,
    Pydantic solleva ValidationError (meglio un errore che un dato sbagliato).
    """
    uri = f"file:{CONFIG['db_path'].as_posix()}?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    try:
        it = con.execute("SELECT * FROM itinerari WHERE id = ?", (id_,)).fetchone()
        if it is None:
            return None

        def lista(sql: str, *param) -> list[str]:
            return [r[0] for r in con.execute(sql, (id_, *param))]

        tappe = con.execute(
            "SELECT * FROM tappe WHERE itinerario_id = ? ORDER BY ordine", (id_,)
        ).fetchall()
        stops = [
            {
                "name": t["nome"],
                "km": t["km"],
                "hours": t["ore_guida"] or "",
                "nights": t["notti"],
                "notes": t["note"] or "",
                "transport": lista(
                    "SELECT mezzo FROM mezzi_tappa WHERE itinerario_id = ? AND ordine = ?"
                    " ORDER BY rowid",
                    t["ordine"],
                ),
                "photos": lista(
                    "SELECT url FROM foto_tappa WHERE itinerario_id = ? AND ordine = ?"
                    " ORDER BY posizione",
                    t["ordine"],
                ),
            }
            for t in tappe
        ]
        return Itinerario(
            id=it["id"],
            title=it["titolo"],
            country=it["paese"],
            duration=f"{it['giorni']} giorni",
            days=it["giorni"],
            distance=it["km_totali"],
            difficulty=it["difficolta"],
            season=it["stagione"] or "",
            cover=it["cover"] or "",
            summary=it["riassunto"] or "",
            stops=stops,
            documents=lista(
                "SELECT testo FROM documenti WHERE itinerario_id = ? ORDER BY rowid"
            ),
            vaccinations=lista(
                "SELECT testo FROM vaccinazioni WHERE itinerario_id = ? ORDER BY rowid"
            ),
            tips=lista(
                "SELECT testo FROM consigli WHERE itinerario_id = ? ORDER BY rowid"
            ),
        )
    finally:
        con.close()


def scheda_come_testo(id_: str) -> str:
    """Tutti i dati di un itinerario come testo, costruiti da carica_itinerario.

    Nessun SQL scritto dal modello: i dati arrivano sempre completi
    (tappe, mezzi, documenti, vaccinazioni, consigli).
    """
    it = carica_itinerario(id_.strip())
    if it is None:
        return (
            f"Errore: nessun itinerario con id '{id_}'. Usa query_db per trovare l'id."
        )
    righe = [
        f"{it.title} (id: {it.id})",
        f"Paese: {it.country} | {it.days} giorni | {it.distance} km | "
        f"difficoltà {it.difficulty} | stagione {it.season}",
        f"Riassunto: {it.summary}",
        "Tappe:",
    ]
    for n, t in enumerate(it.stops, start=1):
        mezzi = ", ".join(t.transport) or "—"
        ore = t.hours or "—"
        righe.append(
            f"  {n}. {t.name} — {t.km} km, {ore}, {t.nights} notti, mezzi: {mezzi}"
        )
        if t.notes:
            righe.append(f"     note: {t.notes}")
    for titolo, voci in (
        ("Documenti", it.documents),
        ("Vaccinazioni", it.vaccinations),
        ("Consigli", it.tips),
    ):
        righe.append(f"{titolo}:")
        righe.extend(f"  - {v}" for v in voci)
    return "\n".join(righe)


# --- Richieste di pacchetti (M4) ---------------------------------------------
# Prezzi dei pacchetti know-how, come nel modulo della pagina Offerte.
# Decisione del 19/11: si vendono solo pacchetti a prezzo fisso, uguale per
# tutti gli itinerari; il vecchio price dell'itinerario è stato tolto.
PREZZI_PACCHETTI = {"Essenziale": 39, "Completo": 89, "Su misura": 249}

STATI = ("in_attesa", "approvata", "rifiutata")
_ELENCO_STATI = ", ".join(f"'{s}'" for s in STATI)

# DB nuovi: stato obbligatorio, senza default "approvata": un INSERT che lo
# dimentica resta 'in_attesa' e non può mai produrre una richiesta approvata.
SQL_CREA_RICHIESTE = f"""
CREATE TABLE IF NOT EXISTS richieste (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    creata       TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    name         TEXT NOT NULL,
    email        TEXT NOT NULL,
    itinerary_id TEXT NOT NULL,
    package      TEXT NOT NULL,
    prezzo_eur   INTEGER NOT NULL,
    message      TEXT NOT NULL,
    stato        TEXT NOT NULL DEFAULT 'in_attesa' CHECK (stato IN ({_ELENCO_STATI})),
    motivo       TEXT
)
"""

# Migrazione di un richieste.db vecchio: le righe esistenti sono richieste
# approvate dal terminale, quindi DEFAULT 'approvata' solo qui.
SQL_MIGRA_STATO = (
    f"ALTER TABLE richieste ADD COLUMN stato TEXT NOT NULL DEFAULT 'approvata'"
    f" CHECK (stato IN ({_ELENCO_STATI}))"
)
SQL_MIGRA_MOTIVO = "ALTER TABLE richieste ADD COLUMN motivo TEXT"


def apri_richieste_db() -> sqlite3.Connection:
    """Apre richieste.db con lo schema aggiornato (crea la tabella o migra un DB
    vecchio senza stato e motivo, senza perdere righe). Idempotente."""
    CONFIG["richieste_db"].parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(CONFIG["richieste_db"])
    try:
        con.execute(SQL_CREA_RICHIESTE)
        colonne = {r[1] for r in con.execute("PRAGMA table_info(richieste)")}
        if "stato" not in colonne:
            con.execute(SQL_MIGRA_STATO)
        if "motivo" not in colonne:
            con.execute(SQL_MIGRA_MOTIVO)
        con.commit()
    except Exception:
        con.close()
        raise
    return con


def salva_richiesta(r: Richiesta, stato: str = "in_attesa") -> int:
    """Salva una richiesta in richieste.db e restituisce il suo numero.

    Unica funzione del progetto che scrive: DB separato da itinerari.db,
    che resta in sola lettura. Il prezzo lo decide il codice, non il modello.
    Lo stato è esplicito: il terminale salva 'approvata' (dopo il sì
    dell'operatore), l'online 'in_attesa'. Il default è il più prudente.
    """
    if stato not in STATI:
        raise ValueError(f"stato non valido: {stato!r}")
    con = apri_richieste_db()
    try:
        cur = con.execute(
            "INSERT INTO richieste"
            " (name, email, itinerary_id, package, prezzo_eur, message, stato)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (r.name, r.email, r.itinerary_id, r.package,
             PREZZI_PACCHETTI[r.package], r.message, stato),
        )
        con.commit()
        return cur.lastrowid
    finally:
        con.close()


class ItinerarioInesistente(ValueError):
    """L'id dell'itinerario non è nel DB degli itinerari."""


def metti_in_coda(r: Richiesta) -> tuple[int, int]:
    """Strada online: controlla l'itinerario e salva la richiesta 'in_attesa'.

    La usano l'endpoint POST /richieste e il tool invia_richiesta. Restituisce
    (numero, prezzo); il prezzo lo decide PREZZI_PACCHETTI. Nel log: numero,
    pacchetto ed esito, mai nome, email o messaggio.
    """
    if carica_itinerario(r.itinerary_id) is None:
        log_richieste.info("richiesta numero=- pacchetto=%s esito=itinerario_inesistente", r.package)
        raise ItinerarioInesistente(r.itinerary_id)
    numero = salva_richiesta(r, "in_attesa")
    log_richieste.info("richiesta numero=%d pacchetto=%s esito=in_attesa", numero, r.package)
    return numero, PREZZI_PACCHETTI[r.package]


class RichiestaNonTrovata(LookupError):
    """Nessuna richiesta con quel numero."""


class RichiestaGiaGestita(ValueError):
    """La richiesta non è più 'in_attesa': approvata o rifiutata da qualcuno."""


_COLONNE_RICHIESTA = (
    "id AS numero, creata, itinerary_id AS itinerario_id, package AS pacchetto,"
    " prezzo_eur, name AS nome, email, message AS messaggio, stato, motivo"
)


def _con_titolo(riga: sqlite3.Row) -> dict:
    d = dict(riga)
    it = carica_itinerario(d["itinerario_id"])
    d["itinerario_titolo"] = it.title if it else d["itinerario_id"]
    return d


def elenco_richieste(stato: str) -> list[dict]:
    """Le richieste in un dato stato, dalla più vecchia, con il titolo dell'itinerario."""
    if stato not in STATI:
        raise ValueError(f"stato non valido: {stato!r}")
    con = apri_richieste_db()
    con.row_factory = sqlite3.Row
    try:
        righe = con.execute(
            f"SELECT {_COLONNE_RICHIESTA} FROM richieste WHERE stato = ? ORDER BY id", (stato,)
        ).fetchall()
    finally:
        con.close()
    return [_con_titolo(r) for r in righe]


def leggi_richiesta(numero: int) -> dict | None:
    con = apri_richieste_db()
    con.row_factory = sqlite3.Row
    try:
        riga = con.execute(
            f"SELECT {_COLONNE_RICHIESTA} FROM richieste WHERE id = ?", (numero,)
        ).fetchone()
    finally:
        con.close()
    return _con_titolo(riga) if riga else None


def cambia_stato(numero: int, nuovo_stato: str, motivo: str | None = None) -> None:
    """Porta una richiesta da 'in_attesa' ad 'approvata' o 'rifiutata'.

    Atomico: UPDATE ... WHERE id=? AND stato='in_attesa' e controllo delle righe
    toccate, così due approvazioni insieme non passano entrambe. Unico modo
    online di uscire da 'in_attesa': lo usano solo gli endpoint dell'operatore.
    """
    if nuovo_stato not in ("approvata", "rifiutata"):
        raise ValueError(f"stato non valido: {nuovo_stato!r}")
    con = apri_richieste_db()
    try:
        cur = con.execute(
            "UPDATE richieste SET stato = ?, motivo = ? WHERE id = ? AND stato = 'in_attesa'",
            (nuovo_stato, motivo, numero),
        )
        con.commit()
        if cur.rowcount == 1:
            return
        esiste = con.execute("SELECT 1 FROM richieste WHERE id = ?", (numero,)).fetchone()
    finally:
        con.close()
    if esiste is None:
        raise RichiestaNonTrovata(numero)
    raise RichiestaGiaGestita(numero)


def riepilogo_richiesta(r: Richiesta) -> str:
    """Il testo che vede chi approva: costruito dal codice e dal DB, non dal modello."""
    it = carica_itinerario(r.itinerary_id)
    titolo = it.title if it else f"⚠ itinerario inesistente: '{r.itinerary_id}'"
    return (
        f"  Itinerario: {titolo}\n"
        f"  Pacchetto:  {r.package} — €{PREZZI_PACCHETTI[r.package]}\n"
        f"  Cliente:    {r.name} <{r.email}>\n"
        f"  Messaggio:  {r.message or '—'}"
    )
