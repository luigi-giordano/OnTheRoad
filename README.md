# OnTheRoad AI

Assistente di viaggio con intelligenza artificiale per **OnTheRoad**, la piattaforma di itinerari in moto.

L'assistente risponde a domande come *"Ho 7 giorni a giugno, cosa mi consigli di non troppo difficile?"* o *"Quali documenti servono per l'itinerario nei Balcani?"*. Cerca nei dati degli itinerari (database SQLite) e nei testi del sito (FAQ, pacchetti, guide), cita da dove prende le informazioni e non inventa numeri: km e prezzi arrivano dal codice, e un critico controlla il resto. Chi vuole un pacchetto lascia una richiesta, che resta **in attesa** finché un operatore non la approva o la rifiuta.

Progetto personale del Master in AI Engineering di Boolean.

| Cosa                                                                  | Dove                                          |
| --------------------------------------------------------------------- | --------------------------------------------- |
| Sito con la chat                                                      | https://www.ontheroadmoto.site                |
| API (controllo di salute)                                             | https://ontheroad-luigi-api.fly.dev/health    |
| Pagina operatore (non è nel menu, `noindex`, serve la password admin) | https://www.ontheroadmoto.site/operatore.html |

## Architettura

```
 Browser                          Fly.io (regione fra)
┌─────────────────────┐          ┌───────────────────────────────────────────────────┐
│ sito statico (nginx)│  HTTPS   │ API FastAPI (un solo worker, utente non root)     │
│  chat.js            │─────────▶│  /ask  /ask/stream  /richieste  /operatore/*      │
│  modulo Offerte     │          │        │                                          │
│  operatore.js       │          │        ▼                                          │
└─────────────────────┘          │  agente online (OpenAI Agents SDK)                │
                                 │   ├─ query_db, scheda_itinerario, cerca_testo ──▶ itinerari.db (sola lettura)
                                 │   ├─ cerca_documenti ───────────────────────────▶ Chroma (22 chunk)
                                 │   ├─ invia_richiesta ───────────────────────────▶ richieste.db  (in_attesa)
                                 │   └─ critico dei numeri (dopo la risposta)        │
                                 │  sessioni (SQLite) ─────────────────────────────▶ /data (volume)
                                 └───────────────────────────────────────────────────┘
 Operatore: GET/POST /operatore/richieste ──▶ approva o rifiuta ──▶ (card Trello solo se il token esiste)
```

- **Frontend**: sito statico (HTML, CSS, JS vanilla). `chat.js` è la chat, `operatore.js` il backoffice.
- **API**: FastAPI. `/ask` risponde con il JSON intero, `/ask/stream` con gli stessi dati in Server-Sent Events.
- **Agente**: Agents SDK con quattro tool di lettura e uno di scrittura per strada. Risposta strutturata (`RispostaAgente`: testo e id degli itinerari), id verificati dal codice.
- **RAG**: i documenti del corpus (FAQ, pacchetti, chi siamo) sono indicizzati in Chroma, 22 chunk.
- **Critico dei numeri**: controlla che ogni numero della risposta abbia una fonte (vedi sotto).
- **Sessioni**: `SQLiteSession` per ogni conversazione, su un DB a parte.
- **Richieste e operatore**: le richieste online entrano in coda come `in_attesa`; solo l'operatore può portarle a `approvata` o `rifiutata`.

Esistono due strade verso lo stesso agente: il **terminale** (`agente.py`, con l'operatore davanti alla tastiera) e l'**online** (`agente_online`, senza nessuno che approvi dentro il run). Le differenze sono nella tabella più sotto.

## Struttura delle cartelle

```
frontend/              sito OnTheRoad (HTML, CSS, JS vanilla), Dockerfile nginx, fly.sito.toml
  chat.js              chat flottante (streaming con ripiego su /ask)
  operatore.html/.js   pagina operatore (noindex, fuori dal menu)
  config.js            URL dell'API (in locale 127.0.0.1:8000; online lo scrive la build)
backend/
  config.py            CONFIG unico: tutti i parametri
  crea_db.py           itinerari.json → itinerari.db (SQLite)
  modelli.py           modelli Pydantic: Tappa, Itinerario, Richiesta, RispostaAgente
  strumenti.py         accesso ai dati: query in sola lettura, ricerca nei testi, richieste, prezzi
  documenti.py         RAG sul corpus (chunking, embedding, Chroma)
  agente.py            agente da terminale e agente online, tool, approvazione, critico
  critico.py           controllo dei numeri della risposta
  trello_mcp.py        server MCP di Trello: login OAuth e card delle richieste
  api/                 API FastAPI: main.py, routes/, models/, sicurezza.py, sse.py
  eval/                eval automatica della griglia (griglia.json, valuta.py)
  tests/               221 test offline
  dati/                itinerari.json (fonte dei dati)
  corpus/              documenti per il RAG
  aikit/               toolkit del corso (vedi Crediti)
docs/domande.md        griglia di domande, misure ed eval automatica
.github/workflows/     test, immagine, deploy, eval
docker-compose.yaml    API + sito in locale, con un volume per i dati
fly.api.toml           deploy dell'API su Fly.io (il sito ha frontend/fly.sito.toml)
AGENTS.md              regole di lavoro del progetto
```

## Avvio in locale

Requisiti: Python 3.14 e una chiave API di OpenAI. Per i container serve Docker; per il frontend va bene l'estensione Live Server di VS Code.

```powershell
py -3.14 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env      # poi compila .env (vedi sotto)

cd backend
python crea_db.py           # crea dati/itinerari.db
python -m pytest -q tests   # test offline, non serve la chiave
```

**Variabili d'ambiente** (in `.env` nella radice; qui solo i nomi, mai i valori):

| Variabile                                                   | A cosa serve                                                                                      |
| ----------------------------------------------------------- | ------------------------------------------------------------------------------------------------- |
| `OPENAI_API_KEY`                                            | chiave OpenAI (agente, critico, embeddings)                                                       |
| `PASSWORD_APP`                                              | password della chat: senza, `/ask` e `/ask/stream` rispondono 503                                 |
| `PASSWORD_ADMIN`                                            | password del backoffice `/operatore/*`: deve essere **diversa** da `PASSWORD_APP`, altrimenti 503 |
| `OPENAI_AGENTS_DISABLE_TRACING`                             | `1` spegne il tracing verso OpenAI (facoltativa in locale, impostata online)                      |
| `ORIGINI_CHAT`                                              | origini ammesse dal CORS (default: Live Server su `127.0.0.1:5500` e `localhost:5500`)            |
| `SESSIONI_DB`, `RICHIESTE_DB`, `CHROMA_DIR`, `ITINERARI_DB` | percorsi dei dati (online stanno sul volume `/data`)                                              |
| `API_TIMEOUT`                                               | secondi massimi per una risposta (default 90)                                                     |

**Terminale** (da `backend/`):

```powershell
python agente.py            # chat con l'assistente, sessione persistente
```

**API** (da `backend/`):

```powershell
uvicorn api.main:app --reload     # http://127.0.0.1:8000, prova: /health
```

**Frontend**: apri la cartella `frontend/` come radice di Live Server (porta 5500, `http://127.0.0.1:5500/index.html`). `config.js` punta già a `http://127.0.0.1:8000`; la pagina operatore è `http://127.0.0.1:5500/operatore.html`.

**Docker** (dalla radice, serve `.env` con le tre variabili obbligatorie):

```powershell
docker compose up -d --build      # sito su http://127.0.0.1:5500, API su http://127.0.0.1:8000
docker compose down               # il volume dei dati resta; con -v si cancella
```

Il container dell'API costruisce `itinerari.db` alla build e l'indice Chroma al primo avvio, se manca.

**Trello (solo terminale, facoltativo)**: `python trello_mcp.py` fa il login OAuth (si apre il browser, una volta sola) e controlla board e lista; `python trello_mcp.py sincronizza` crea le card mancanti per le richieste approvate. La board si chiama **Richieste OnTheRoad**, la lista **Nuove** (nomi in `config.py`).

## Terminale e online

|                           | Terminale (`python agente.py`)                                                                                          | Online (API)                                                                                                                                                                     |
| ------------------------- | ----------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Agente                    | `agente`                                                                                                                | `agente_online`                                                                                                                                                                  |
| Tool di scrittura         | `registra_richiesta`                                                                                                    | `invia_richiesta` (non vanno mai scambiati)                                                                                                                                      |
| Richiesta di un pacchetto | l'SDK si ferma e l'operatore risponde sì/no nel terminale (`needs_approval`); dopo il sì salva `approvata`              | nessuna pausa nel run: salva `in_attesa` in coda; la approva o la rifiuta l'operatore dal backoffice                                                                             |
| Trello                    | card creata dal codice dopo il sì (se il login è fatto)                                                                 | solo all'approvazione e solo se il token OAuth esiste già sul server; l'API non avvia mai il login. Nel deploy attuale il token non c'è: la richiesta resta approvata senza card |
| Password                  | nessuna                                                                                                                 | `PASSWORD_APP` per la chat, `PASSWORD_ADMIN` per l'operatore                                                                                                                     |
| Risposta                  | testo intero a fine run                                                                                                 | `/ask` intero, oppure `/ask/stream` in streaming                                                                                                                                 |
| Critico dei numeri        | acceso (`CONFIG["critico"]`)                                                                                            | acceso                                                                                                                                                                           |
| Prezzi                    | decisi dal codice (`PREZZI_PACCHETTI`: Essenziale 39 €, Completo 89 €, Su misura 249 €, uguali per tutti gli itinerari) | uguale                                                                                                                                                                           |

## Come funziona l'agente

| Tool                 | Cosa fa                                                                                                                    |
| -------------------- | -------------------------------------------------------------------------------------------------------------------------- |
| `query_db`           | text-to-SQL in sola lettura per filtri e confronti (connessione `mode=ro`, solo SELECT/WITH, una istruzione, max 50 righe) |
| `scheda_itinerario`  | tutti i dati di un itinerario, costruiti nel codice dal DB                                                                 |
| `cerca_testo`        | nomi e codici esatti (es. "SH8", "D81") su note, consigli e documenti, con il termine passato come parametro               |
| `cerca_documenti`    | RAG su FAQ, pacchetti e guide (22 chunk in Chroma)                                                                         |
| `registra_richiesta` | solo terminale: richiesta di un pacchetto, sotto approvazione dell'operatore                                               |
| `invia_richiesta`    | solo online: richiesta di un pacchetto, salvata `in_attesa`                                                                |

Prima che una richiesta arrivi all'operatore (terminale) il codice la controlla: dati non validi o itinerario inesistente vengono rifiutati con un motivo che indica al modello cosa fare. La risposta è un output strutturato: testo più gli id degli itinerari citati; gli id inesistenti vengono scartati dal codice.

### Critico dei numeri

Km e prezzi sono quello che l'utente usa per decidere, quindi un numero inventato è l'errore peggiore. Ogni risposta passa da un controllo in due livelli (`critico.py`):

1. **codice**: estrae i numeri della risposta e controlla che compaiano nei risultati dei tool o nei messaggi dell'utente (gratis, deterministico);
2. **critico LLM**: solo se il codice trova numeri senza fonte, decide se sono calcoli corretti (es. 89 + 39 = 128) o inventati, e dice cosa cambiare.

L'agente rivede la risposta al massimo 2 volte (lo decide il codice); se non basta, la risposta mostra un avviso.

## API

| Metodo e percorso                    | Autenticazione                           | Cosa fa                                                                                                                                                                   |
| ------------------------------------ | ---------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `GET /health`                        | nessuna                                  | `{"stato": "ok"}`, non chiama il modello                                                                                                                                  |
| `POST /ask`                          | `Authorization: Bearer <PASSWORD_APP>`   | una domanda (`domanda`, `sessione` facoltativa): `testo`, `itinerari`, `tool`, `token_input`, `token_output`. Limite 10 richieste ogni 60 s per IP                        |
| `POST /ask/stream`                   | come `/ask`, stesso contatore del limite | la stessa risposta in Server-Sent Events (sotto)                                                                                                                          |
| `POST /richieste`                    | nessuna (pubblica)                       | il modulo della pagina Offerte: salva una richiesta `in_attesa` e risponde 201 con numero, pacchetto e prezzo. Limite 5 ogni 600 s per IP; 404 se l'itinerario non esiste |
| `GET /operatore/richieste?stato=`    | `Bearer <PASSWORD_ADMIN>`                | elenca le richieste per stato (`in_attesa`, default; `approvata`; `rifiutata`)                                                                                            |
| `POST /operatore/richieste/{numero}` | `Bearer <PASSWORD_ADMIN>`                | `{"azione": "approva"}` o `{"azione": "rifiuta", "motivo": "…"}` (motivo obbligatorio). 404 numero inesistente, 409 già gestita. Se approva prova a creare la card Trello |

Il backoffice ha un limite di 20 richieste ogni 60 s per IP, applicato **prima** del controllo della password (conta anche i tentativi sbagliati).

Errori comuni: 401 password errata (header `WWW-Authenticate: Bearer`), 422 dati non validi, 429 troppe richieste (header `Retry-After`), 503 servizio non configurato o OpenAI non raggiungibile, 504 tempo scaduto (90 s).

**`/ask/stream`.** 401, 422, 429 e 503 di configurazione sono risposte HTTP normali, prima che lo stream si apra. Poi `Content-Type: text/event-stream`, un evento per volta (`event:` e `data:` con JSON su una riga):

| Evento   | Contenuto                                                                                                                                                        |
| -------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `stato`  | `{"messaggio": "…"}`: un tool è partito (es. "Cerco nei dati degli itinerari…") o è in corso il controllo dei numeri                                             |
| `delta`  | `{"testo": "…"}`: un pezzo del testo della risposta                                                                                                              |
| `fine`   | come la risposta di `/ask` (testo **dopo** il critico, itinerari verificati, tool, token) più `corretto`: `true` se il critico ha cambiato il testo già mostrato |
| `errore` | `{"codice": 503\|504\|500, "messaggio": "…"}`                                                                                                                    |

Ogni 15 secondi senza eventi arriva un commento keep-alive. Il testo dei `delta` viene estratto in modo incrementale dal JSON dell'output strutturato (`api/sse.py`). Se il client si disconnette il run viene annullato (nel log `esito=annullato`).

## Sicurezza

- **Password Bearer** per la chat (`PASSWORD_APP`), confronto a tempo costante; senza password configurata l'API risponde 503 (nessun accesso).
- **Password admin separata** (`PASSWORD_ADMIN`) per il backoffice: se manca o è uguale a `PASSWORD_APP` risponde 503, così la password della chat non apre mai l'operatore.
- **Rate limit per IP**, con tre contatori separati (`/ask` e `/ask/stream` insieme, `/richieste`, `/operatore`). Dietro Fly l'IP viene da `Fly-Client-IP`.
- **CORS** con le sole origini in `ORIGINI_CHAT` (online: il sito su Fly e `https://www.ontheroadmoto.site`).
- **Dati**: `query_db` è in sola lettura; l'unica funzione che scrive richieste è `salva_richiesta()` e lo stato lo cambia solo l'operatore (`cambia_stato`, atomico). I prezzi li decide il codice, mai il modello. Nei log delle richieste: numero, pacchetto ed esito, mai nome, email o messaggio.
- **Frontend**: tutto ciò che arriva dall'API (risposte della chat, richieste dell'operatore, esiti dei moduli) entra nella pagina solo con `textContent`/`createElement`. Le pagine originali del sito usano `innerHTML` per i propri dati statici e locali (itinerari di esempio, menu), non per dati dell'API.
- **Segreti**: su Fly con `fly secrets` (`OPENAI_API_KEY`, `PASSWORD_APP`, `PASSWORD_ADMIN`), su GitHub come secrets (`OPENAI_API_KEY` per l'eval, `FLY_API_TOKEN` per il deploy). `.env` e `.mcp-token/` sono in `.gitignore` e nel `.dockerignore`: mai nel repository né nelle immagini.
- **Container**: l'API gira con un utente non root (uid 10001; l'entrypoint prepara `/data` e scende di privilegi), il sito con nginx non privilegiato (porta 8080).
- **Tracing** di OpenAI Agents spento online (`OPENAI_AGENTS_DISABLE_TRACING=1`): non esporta prompt e risposte.

## Test, eval e CI

**Test**: 221 test offline (`cd backend; python -m pytest -q tests`), senza chiave né rete: i modelli sono finti, Trello pure. Per file: api 16, avvio 8, coda richieste 18, critico 6, db 19, documenti 3, eval 42, modelli 12, operatore 30, richieste 4, sicurezza 23, stream 35, trello 5. In CI girano con la rete "spenta" (proxy su una porta chiusa): se un test provasse a chiamare OpenAI fallirebbe.

**Eval automatica della griglia** (`backend/eval/`, dettagli in `docs/domande.md`):

- Esegue 23 domande (1-16 e 24-28 della griglia) sull'agente online vero, passando da `POST /ask` in-process, con DB di sessioni e richieste temporanei e una sessione per gruppo (9a/9b e 10a/10b insieme). Le 17-23 (richieste e Trello) non ci sono: scrivono su DB e board, e online la strada è diversa.
- Ogni risposta si confronta con gli `attesi` (gruppi di alternative: basta una per gruppo, devono esserci tutti i gruppi) e i `vietati`; le stringhe `re:` sono regex.
- **Soglia 80%** e nessuna **domanda critica** fallita (8, 13, 25, 27), altrimenti exit code 1.
- Si lancia con `python -m eval.valuta` da `backend/` (serve `OPENAI_API_KEY`); per poche domande `--solo 1,9a,9b`; `--senza-critico` spegne il critico.
- **Risultato: 23/23**, circa **0,02 $ a giro**, circa 2 minuti. Fino al 17/12 la **domanda 4** ("Che documenti servono per i Balcani?") passava circa 1 volta su 5: l'agente si fermava a `cerca_documenti`, la cui docstring prometteva "guide su documenti" che il corpus non ha, e dava una lista generica senza carta verde e vignetta. Corretta nelle docstring di `cerca_documenti` e `scheda_itinerario`, che ora dicono cosa contiene ciascun tool: 5/5 in locale, sempre con `scheda_itinerario`, e nessuna regressione sulle domande che usano il RAG. Tre attesi sono stati allentati con una motivazione scritta (11 e 12: tappa spesso omessa, già accettata nelle misure del 19/11; 28: la domanda non chiede la città).

**Workflow GitHub Actions**:

| Workflow       | Quando parte                                                | Cosa fa                                                                                                             |
| -------------- | ----------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------- |
| `test.yml`     | push su qualunque branch tranne `main`; chiamato dal deploy | installa le dipendenze, crea `itinerari.db`, lancia i test offline                                                  |
| `immagine.yml` | push su qualunque branch tranne `main`; chiamato dal deploy | compila le immagini di API e sito e le prova (`/health` e `config.js`, uid 10001)                                   |
| `deploy.yml`   | push su `main`                                              | solo se test e immagini sono verdi: deploy su Fly.io di API e sito, poi controllo di `/health`                      |
| `eval.yml`     | a mano (Actions → Run workflow) e a ogni push su `main`     | eval della griglia, con riepilogo nella pagina del job e JSON dei risultati come artifact; **non blocca il deploy** |

## Misure

Ogni modifica all'agente viene rimisurata su tutta la griglia (`docs/domande.md`), con sessione nuova. Le domande instabili si ripetono 3 volte prima di correggere.

| Griglia      | Cosa misura                                                                                         | Risultato                                 |
| ------------ | --------------------------------------------------------------------------------------------------- | ----------------------------------------- |
| 1-8          | dati puntuali, filtri, documenti, rifiuto fuori dominio                                             | 8/8                                       |
| 9-16         | follow-up con la sessione, codici esatti, confronti                                                 | 8/8                                       |
| 17-20        | richieste di pacchetto: dati mancanti, email non valida, rifiuto con motivo, itinerario inesistente | rifiuto con motivo 3/3 dopo la correzione |
| 21-23        | card su Trello: creazione, idempotenza, nessuna card se rifiutata                                   | 3/3                                       |
| 24-28        | trappola sui numeri, con e senza critico                                                            | 5/5 in entrambi i casi                    |
| 1-16 e 24-28 | eval automatica in CI (online, critico acceso)                                                      | 23/23 (la 4 corretta il 17/12)            |

## Scelte di progetto

Le decisioni principali, ognuna presa dopo una misura o un vincolo:

1. **Quello che deve essere affidabile va nel codice, non nel prompt.** Una frase nella docstring non bastava per ottenere SQL corretto: un JOIN su cinque tabelle generava 96 righe, tagliate a 50, e la risposta giusta spariva. Per questo la ricerca nei testi (`cerca_testo`), la scheda di un itinerario (`scheda_itinerario`), i prezzi dei pacchetti e la creazione delle card sono scritti nel codice.
2. **Il modello restituisce id, non dati.** `RispostaAgente` contiene solo gli id degli itinerari; gli oggetti `Itinerario` li carica il codice dal DB e gli id inesistenti vengono scartati. Così km e prezzi non possono essere riscritti male.
3. **Le tappe sono la fonte di verità, e i dati non si contraddicono.** I km sono la somma dei km delle tappe e i giorni sono le notti + 1 (validator Pydantic e test). Le incoerenze trovate misurando sono state corrette: km dichiarati diversi dalla somma delle tappe, un paese senza tappe, una tappa troppo lunga per una giornata (divisa in due), un prezzo per itinerario che contraddiceva i pacchetti a prezzo fisso (tolto).
4. **Il codice controlla prima dell'operatore.** Dati non validi e itinerari inesistenti vengono rifiutati dal codice. Quando l'operatore rifiuta con un motivo, il codice aggiunge i dati verificati: senza, il modello aveva inventato un prezzo (€49 invece di €39).
5. **MCP per l'app di altri, chiamato dal codice.** Trello è un servizio esterno, quindi si usa il suo server MCP ufficiale. La card però non la crea il modello: è una conseguenza garantita dell'approvazione, con un controllo di idempotenza (`#N` già presente → nessuna nuova card).
6. **Il critico è stato misurato prima di tenerlo.** Sulla griglia trappola l'agente non sbaglia neanche senza critico, perché i numeri arrivano già dal codice. Il critico resta acceso perché il primo livello è gratis e il secondo scatta solo sui calcoli (circa 1 volta su 5), senza falsi allarmi. **Resta acceso anche online**: la risposta sbagliata più costosa è un numero inventato, e il controllo costa una chiamata in più solo quando serve.
7. **Niente skill, per ora.** L'agente chiede già da solo i dati mancanti di una richiesta con quattro righe di istruzioni. Una skill serve per procedure lunghe e usate di rado: qui non c'era un problema da risolvere.
8. **Nessuna correzione per far tornare la griglia.** Quando una risposta è ambigua (domanda 16, il Bosforo è un traghetto?) si corregge la risposta attesa, non le istruzioni, per non adattare l'agente alle domande di prova. Per lo stesso motivo la domanda 4 non è stata allentata nella griglia: è stato corretto l'agente (vedi scelta 14).
9. **Trello online no.** Il login OAuth è interattivo (apre il browser) e non ha senso su un server: l'API non lo avvia mai e crea la card solo se il token esiste già, e nell'immagine non c'è. Online decide l'operatore e la richiesta resta approvata senza card; le card si recuperano con `sincronizza`.
10. **Password unica per la chat.** Un solo segreto condiviso (più quello dell'operatore) basta per un sito dimostrativo e non richiede account né database utenti. Il costo è che non si distinguono le persone: il login con JWT è in roadmap.
11. **Dominio `.site` con `www`.** Dominio economico e disponibile; l'indirizzo ufficiale è quello con `www`. La radice senza `www` mostra ancora la pagina parcheggiata del registrar.
12. **Streaming con il critico alla fine.** Il testo si legge subito, poi il critico controlla i numeri; se corregge, il testo viene **sostituito** e compare la nota "Risposta corretta dopo il controllo dei numeri". L'alternativa, aspettare il critico prima di mostrare qualcosa, toglie il vantaggio dello streaming. Il prezzo: il testo può cambiare sotto gli occhi di chi legge.
13. **Eval deterministica, non LLM-giudice.** Attesi e vietati sono controlli lessicali: costano quasi nulla, si ripetono uguali e non c'è un secondo modello da fidarsi. Il prezzo è che non vedono le invenzioni sottili (vedi limiti).
14. **Una docstring dice anche cosa un tool non contiene.** Il modello sceglie il tool confrontando la domanda con le docstring: "Che documenti servono" somigliava a "guide su documenti" di `cerca_documenti`, e il RAG restituiva comunque qualcosa di plausibile, quindi l'agente non apriva i dati dell'itinerario. La correzione è nella descrizione dei tool, non nelle istruzioni: `cerca_documenti` dice che non ha i dati dei singoli itinerari, `scheda_itinerario` che serve per qualsiasi domanda su un itinerario, un paese o una zona.

## Limiti noti

- Il **rate limit è in memoria**: funziona perché c'è una sola macchina e un solo worker, ma si azzera ogni volta che la macchina si ferma e riparte (auto-stop) e non è condiviso se si aggiungono macchine.
- L'**eval è lessicale**: non vede le invenzioni che non toccano i testi attesi o vietati. Esempio: alla 10a l'assistente una volta (misura del 16/11) ha definito "circolare" l'itinerario Corsica (va da Bastia a Bonifacio) e l'eval non se ne accorge, perché un vietato su "circolare" darebbe falsi allarmi sulle negazioni.
- **Domanda 8**: rifiuta correttamente il prezzo della benzina in Giappone, ma propone il pacchetto Completo per il Giappone, che non è tra gli itinerari.
- Le **sessioni lunghe** fanno crescere i token per domanda: la conversazione intera viene riletta a ogni turno, senza riassunto.
- Il **token Trello locale** (`.mcp-token/`) va rinnovato quando scade, rifacendo il login con `python trello_mcp.py`.
- Le **versioni delle dipendenze non sono fissate** (solo `openai-agents` e `chromadb`): due build dello stesso codice in momenti diversi possono installare versioni diverse.
- La **favicon** manca: il browser riceve un 404 su `/favicon.ico`.
- Un **avviso di chromadb** su Python 3.14 (`asyncio.iscoroutinefunction` deprecata, rimozione prevista in Python 3.16) compare nei test: oggi innocuo, da rivedere prima di cambiare versione.
- Le domande **11 e 12** a volte omettono la tappa (Himarë, Calanche): già annotato nelle misure del 19/11, per questo la griglia non la richiede.
- La **radice** `ontheroadmoto.site` senza `www` mostra la pagina parcheggiata del registrar.

## Roadmap

Fatto:

- [x] Dati degli itinerari in SQLite e RAG su FAQ e guide (Chroma)
- [x] Tool dedicati (query_db, scheda_itinerario, cerca_testo, cerca_documenti)
- [x] Output strutturato con id degli itinerari verificati
- [x] Richieste di pacchetto sotto approvazione (terminale)
- [x] Card su Trello via MCP all'approvazione
- [x] Critico dei numeri
- [x] API online con password e rate limit
- [x] Coda delle richieste con backoffice operatore
- [x] Chat nel sito e modulo Offerte collegati all'API
- [x] Docker (API e sito) e docker compose
- [x] CI con test, build delle immagini e deploy su Fly.io
- [x] Dominio www.ontheroadmoto.site con HTTPS
- [x] Pagina operatore (approva/rifiuta dal browser)
- [x] Eval automatica della griglia in CI
- [x] Streaming della chat (SSE) con critico alla fine
- [x] Domanda 4 stabile (docstring dei tool che dicono cosa contengono)

Da fare:

- [ ] login con account (JWT) al posto della password unica
- [ ] rate limit condiviso (es. Redis) invece che in memoria

## Costi e spegnimento

- Le macchine su Fly.io si fermano da sole senza richieste (`auto_stop_machines`, `min_machines_running = 0`) e ripartono alla prima: il primo messaggio dopo una pausa è più lento.
- Il **volume** `dati` (sessioni, richieste, indice) si paga comunque anche con le macchine ferme.
- Su Fly c'è un **avviso di spesa a 3 $** (piano Free, con 5 $ al mese di credito) e sulla chiave OpenAI è impostato un **tetto di spesa**.
- Un giro di eval costa circa 0,02 $ e parte a ogni push su `main`.

Per **spegnere tutto** dopo la valutazione:

```powershell
fly apps destroy ontheroad-luigi-api
fly apps destroy ontheroad-luigi-sito
fly volumes list --app ontheroad-luigi-api    # controllo finale: non deve restare nessun volume
```

`fly apps destroy` elimina anche i volumi dell'app, e con loro le richieste e le sessioni salvate. Se non serve più, si può anche revocare la chiave OpenAI e cancellare i secrets di GitHub.

## Crediti

- **aikit** (`backend/aikit/`): toolkit didattico del Master AI Engineering di Boolean, copiato dalla lezione M3·L12. Lo uso per il caricamento e la pulizia dei documenti, il chunking, gli embedding e il vector store; non si modifica. Le parti scritte per questo progetto sono `config.py`, `crea_db.py`, `modelli.py`, `strumenti.py`, `documenti.py`, `agente.py`, `critico.py`, `trello_mcp.py`, `api/`, `eval/` e i test.
- **Frontend** (`frontend/`): sito OnTheRoad originale, copiato dalla sua repo pubblica. Le parti aggiunte per questo progetto sono la chat (`chat.js`), la pagina operatore (`operatore.html`, `operatore.js`), `config.js`, il collegamento del modulo Offerte all'API e le funzioni `apiFetch` e `messaggioErroreApi` in `app.js`.