"""CONFIG unico del progetto (come da M3·L2): tutti i parametri in un posto solo."""
import os
from pathlib import Path

BASE = Path(__file__).parent

CONFIG = {
    # --- dati ---
    "itinerari_json": BASE / "dati" / "itinerari.json",
    # itinerari.db sta nell'immagine (si crea con crea_db.py alla build); ITINERARI_DB per spostarlo
    "db_path": Path(os.environ.get("ITINERARI_DB", BASE / "dati" / "itinerari.db")),
    # indice Chroma: online sta sul volume (CHROMA_DIR); il default è il percorso di sempre
    "chroma_dir": Path(os.environ.get("CHROMA_DIR", BASE.parent / "chroma")),
    "corpus_dir": BASE / "corpus",
    # --- retrieval (da collegare in documenti.py) ---
    "collection": "ontheroad",
    "chunk_size": 500,
    "k": 4,
    # --- agente ---
    # Usa lo stesso modello dell'assistente di M3·L12.
    "modello": "gpt-5.6-luna",
    "max_turns": 10,
    "sessioni_db": Path(os.environ.get("SESSIONI_DB", BASE / "sessioni.db")),
    # --- critico dei numeri (M4·L12): interruttore per misurare con e senza ---
    "critico": True,
    "critico_giri": 2,  # revisioni massime, decise dal codice
    "critico_max_fonti": 15000,  # caratteri di fonti mandati al critico
    # --- richieste di pacchetti (M4: scrittura sotto approvazione) ---
    # online sta sul volume (RICHIESTE_DB), come SESSIONI_DB
    "richieste_db": Path(os.environ.get("RICHIESTE_DB", BASE / "dati" / "richieste.db")),
    # --- MCP Trello (M4·L8): token OAuth, fuori da git ---
    "mcp_token_dir": BASE.parent / ".mcp-token",
    "trello_board": "Richieste OnTheRoad",
    "trello_lista_nuove": "Nuove",
    # --- API (M5): configurazione dall'ambiente, default locali ---
    "origini_chat": [
        o.strip()
        for o in os.environ.get("ORIGINI_CHAT", "http://127.0.0.1:5500,http://localhost:5500").split(",")
        if o.strip()
    ],
    # secondi: con il critico una risposta può fare fino a 2 revisioni
    "api_timeout": float(os.environ.get("API_TIMEOUT", "90")),
    # /ask/stream: secondi tra un commento keep-alive e l'altro (sotto l'idle timeout del proxy)
    "sse_keepalive": 15,
    # rate limit di /ask per IP: finestra scorrevole
    "rate_limit_richieste": 10,
    "rate_limit_finestra": 60,  # secondi
    # rate limit di POST /richieste (pubblico), contatore separato da /ask
    "rate_limit_pacchetti": 5,
    "rate_limit_pacchetti_finestra": 600,  # secondi
    # backoffice /operatore/*: il limite conta anche le password sbagliate
    "rate_limit_operatore": 20,
    "rate_limit_operatore_finestra": 60,  # secondi
    # card Trello all'approvazione: oltre questo tempo la richiesta resta approvata senza card
    "trello_timeout": 20,
    # --- sicurezza query_db (M3·L8) ---
    "limite_righe": 50,
}


def prepara_cartelle() -> None:
    """Crea le cartelle dei dati se mancano (es. su un volume nuovo montato in /data)."""
    for cartella in (
        CONFIG["sessioni_db"].parent,
        CONFIG["richieste_db"].parent,
        CONFIG["db_path"].parent,
        CONFIG["chroma_dir"],
    ):
        cartella.mkdir(parents=True, exist_ok=True)
