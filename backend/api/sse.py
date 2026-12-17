"""Server-Sent Events di /ask/stream: formato degli eventi ed estrazione del testo.

L'agente online risponde con un output strutturato: i delta del modello sono frammenti
di `{"testo": "...", "itinerari": [...]}`. EstrattoreTesto ricava, in modo incrementale,
solo il valore del campo "testo" (con gli escape JSON già decodificati).
"""

import json

APERTURA = ": stream\n\n"
KEEPALIVE = ": keep-alive\n\n"
MARCATORE_AVVISO = "⚠"  # lo aggiunge con_critico quando il critico si arrende

ETICHETTE_TOOL = {
    "query_db": "Cerco nei dati degli itinerari…",
    "scheda_itinerario": "Leggo la scheda dell'itinerario…",
    "cerca_testo": "Cerco nei testi degli itinerari…",
    "cerca_documenti": "Consulto FAQ e guide…",
    "invia_richiesta": "Invio la tua richiesta…",
}
ETICHETTA_ALTRO = "Sto lavorando alla risposta…"
ETICHETTA_CRITICO = "Controllo i numeri…"


def etichetta_tool(nome: str | None) -> str:
    return ETICHETTE_TOOL.get(nome or "", ETICHETTA_ALTRO)


def evento(nome: str, dati: dict) -> str:
    """Un evento SSE: JSON su una sola riga (json.dumps esce gli a capo), riga vuota finale."""
    return f"event: {nome}\ndata: {json.dumps(dati, ensure_ascii=False)}\n\n"


def cambiata_dal_critico(streamato: str, finale: str) -> bool:
    """True se il critico ha cambiato il testo già mostrato. Il solo avviso "⚠ …" accodato
    quando il critico si arrende non è una correzione: l'avviso è già nel testo."""
    if finale == streamato:
        return False
    if finale.startswith(streamato) and MARCATORE_AVVISO in finale[len(streamato):]:
        return False
    return True


_SEMPLICI = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}
_SOSTITUTO = "\ufffd"


class EstrattoreTesto:
    """Estrae il valore di "testo" (chiave del livello 1) da un JSON che arriva a pezzi.

    `alimenta(frammento)` restituisce il testo nuovo decodificato (anche vuoto). Ciò che è
    incompleto a fine frammento (un `\\`, `\\u00`, un surrogato alto senza il basso) resta
    in attesa del frammento successivo. Finito il valore ignora tutto il resto.
    """

    def __init__(self) -> None:
        self._fase = "cerca"  # cerca -> dopo_chiave -> valore -> fatto
        self._profondita = 0
        self._in_stringa = False
        self._escape = False
        self._lettere: list[str] = []
        self._chiave: str | None = None  # stringa chiusa a livello 1, in attesa dei ':'
        self._esc = ""  # escape del valore in corso, es. "\\u00"
        self._alto: int | None = None  # surrogato alto in attesa del basso

    @property
    def finito(self) -> bool:
        return self._fase == "fatto"

    def alimenta(self, frammento: str) -> str:
        uscita: list[str] = []
        for ch in frammento:
            if self._fase == "cerca":
                self._cerca(ch)
            elif self._fase == "dopo_chiave":
                if ch == '"':
                    self._fase = "valore"
                elif not ch.isspace():
                    self._fase = "fatto"  # il valore non è una stringa: niente da mostrare
            elif self._fase == "valore":
                uscita.append(self._valore(ch))
            else:
                break
        return "".join(uscita)

    def _cerca(self, ch: str) -> None:
        if self._in_stringa:
            if self._escape:
                self._lettere.append(ch)
                self._escape = False
            elif ch == "\\":
                self._escape = True
            elif ch == '"':
                self._in_stringa = False
                self._chiave = "".join(self._lettere) if self._profondita == 1 else None
            else:
                self._lettere.append(ch)
        elif ch == '"':
            self._in_stringa, self._lettere, self._chiave = True, [], None
        elif ch == ":":
            if self._chiave == "testo" and self._profondita == 1:
                self._fase = "dopo_chiave"
            self._chiave = None
        elif ch in "{[":
            self._profondita += 1
            self._chiave = None
        elif ch in "}]":
            self._profondita -= 1
            self._chiave = None
        elif not ch.isspace():
            self._chiave = None

    def _scarica_alto(self) -> str:
        if self._alto is None:
            return ""
        self._alto = None
        return _SOSTITUTO

    def _valore(self, ch: str) -> str:
        if self._esc:
            self._esc += ch
            if self._esc[1] == "u":
                if len(self._esc) < 6:
                    return ""
                try:
                    punto = int(self._esc[2:], 16)
                except ValueError:
                    punto = None
                self._esc = ""
                return self._unicode(punto)
            semplice = _SEMPLICI.get(ch, ch)
            self._esc = ""
            return self._scarica_alto() + semplice
        if ch == "\\":
            self._esc = "\\"
            return ""
        if ch == '"':
            self._fase = "fatto"
            return self._scarica_alto()
        return self._scarica_alto() + ch

    def _unicode(self, punto: int | None) -> str:
        if punto is None:
            return self._scarica_alto() + _SOSTITUTO
        if 0xD800 <= punto <= 0xDBFF:
            prima = self._scarica_alto()
            self._alto = punto
            return prima
        if 0xDC00 <= punto <= 0xDFFF:
            if self._alto is None:
                return _SOSTITUTO
            alto, self._alto = self._alto, None
            return chr(0x10000 + ((alto - 0xD800) << 10) + (punto - 0xDC00))
        return self._scarica_alto() + chr(punto)
