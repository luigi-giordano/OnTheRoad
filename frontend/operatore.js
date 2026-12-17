/* =========================================================
   OnTheRoad — operatore.js
   Backoffice: elenco richieste, approva / rifiuta.
   I dati del server entrano nella pagina solo con textContent.
   ========================================================= */
"use strict";

(() => {
  const KEY_PW = "otr_operatore_pw"; // sessionStorage; diversa da quella della chat
  const STATI = ["in_attesa", "approvata", "rifiutata"];
  const ETICHETTE = { in_attesa: "In attesa", approvata: "Approvata", rifiutata: "Rifiutata" };

  const $login = document.getElementById("loginForm");
  const $loginBtn = document.getElementById("loginBtn");
  const $pw = document.getElementById("pw");
  const $pannello = document.getElementById("pannello");
  const $filtro = document.getElementById("filtro");
  const $lista = document.getElementById("lista");
  const $esito = document.getElementById("esito");

  let occupato = false;

  function el(tag, cls, testo) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (testo != null) e.textContent = testo;
    return e;
  }

  function esito(testi, errore) {
    $esito.replaceChildren();
    $esito.className = testi.length ? (errore ? "form-esito form-esito-errore" : "form-esito") : "";
    testi.forEach((t) => $esito.appendChild(el("p", null, t)));
  }

  function mostra(autenticato) {
    $login.hidden = autenticato;
    $pannello.hidden = !autenticato;
  }

  function disconnetti(messaggio) {
    sessionStorage.removeItem(KEY_PW);
    $lista.replaceChildren();
    $pw.value = "";
    mostra(false);
    esito(messaggio ? [messaggio] : [], true);
  }

  /* Testo per gli errori; 401 gestito a parte (chi chiama). */
  function testoErrore(r, contesto) {
    if (r.status === 404) return "Richiesta non trovata.";
    if (r.status === 409) return "La richiesta è già stata gestita.";
    if (r.status === 422) {
      return contesto === "azione"
        ? "Dati non validi: per rifiutare serve un motivo (max 500 caratteri)."
        : "Filtro non valido.";
    }
    return messaggioErroreApi(r.status, r.retryAfter, "richieste");
  }

  function testoEccezione(err) {
    return err.message === "timeout"
      ? "La risposta ha richiesto troppo tempo. Riprova."
      : messaggioErroreApi(0, null, "richieste");
  }

  function intestazione(password) {
    return { Authorization: "Bearer " + password };
  }

  /* Una GET per stato. "tutte" = tre GET in parallelo, unite per numero decrescente. */
  async function scarica(password, filtro) {
    const stati = filtro === "tutte" ? STATI : [filtro];
    const risposte = await Promise.all(
      stati.map((s) =>
        apiFetch("/operatore/richieste?stato=" + encodeURIComponent(s), {
          headers: intestazione(password),
        })
      )
    );
    const KO = risposte.find((r) => !r.ok);
    if (KO) return { errore: KO };
    const righe = risposte.flatMap((r) => (Array.isArray(r.data) ? r.data : []));
    righe.sort((a, b) => b.numero - a.numero);
    return { righe };
  }

  function riga(testa, valore) {
    const p = el("p");
    p.appendChild(el("strong", null, testa + ": "));
    p.appendChild(document.createTextNode(valore));
    return p;
  }

  function renderRichiesta(r) {
    const card = el("article", "card op-req");

    const testa = el("div", "op-testa");
    testa.appendChild(el("strong", null, "Richiesta n. " + r.numero));
    testa.appendChild(el("span", "badge op-stato-" + (STATI.includes(r.stato) ? r.stato : "in_attesa"),
      ETICHETTE[r.stato] || r.stato));
    testa.appendChild(el("span", "muted", r.creata));
    card.appendChild(testa);

    const dati = el("div", "op-dati");
    dati.appendChild(riga("Itinerario", r.itinerario_titolo));
    dati.appendChild(riga("Pacchetto", r.pacchetto + " — €" + r.prezzo_eur));
    dati.appendChild(riga("Cliente", r.nome + " (" + r.email + ")"));
    if (r.messaggio) dati.appendChild(riga("Note", r.messaggio));
    if (r.motivo) dati.appendChild(riga("Motivo", r.motivo));
    card.appendChild(dati);

    if (r.stato === "in_attesa") card.appendChild(azioni(r.numero));
    return card;
  }

  function azioni(numero) {
    const box = el("div");
    const barra = el("div", "op-azioni");
    const approva = el("button", "btn btn-accent btn-sm", "Approva");
    approva.type = "button";
    const rifiuta = el("button", "btn btn-outline btn-sm", "Rifiuta");
    rifiuta.type = "button";
    barra.append(approva, rifiuta);
    box.appendChild(barra);

    approva.addEventListener("click", () => agisci(numero, "approva", null));

    rifiuta.addEventListener("click", () => {
      if (box.querySelector(".op-rifiuto")) return;
      const form = el("div", "op-rifiuto");
      const campo = el("div", "field");
      const etichetta = el("label", null, "Motivo del rifiuto (obbligatorio)");
      const id = "motivo-" + numero;
      etichetta.htmlFor = id;
      const testo = el("textarea");
      testo.id = id;
      testo.rows = 3;
      testo.maxLength = 500;
      campo.append(etichetta, testo);
      const errore = el("p", "field-error");
      const conferma = el("button", "btn btn-accent btn-sm", "Conferma rifiuto");
      conferma.type = "button";
      const annulla = el("button", "btn btn-outline btn-sm", "Annulla");
      annulla.type = "button";
      const bottoni = el("div", "op-azioni");
      bottoni.append(conferma, annulla);
      form.append(campo, errore, bottoni);
      box.appendChild(form);
      testo.focus();

      annulla.addEventListener("click", () => form.remove());
      conferma.addEventListener("click", () => {
        const motivo = testo.value.trim();
        if (!motivo) {
          errore.textContent = "Scrivi il motivo del rifiuto.";
          testo.focus();
          return;
        }
        errore.textContent = "";
        agisci(numero, "rifiuta", motivo);
      });
    });
    return box;
  }

  function bloccaBottoni(si) {
    document.querySelectorAll("#pannello button, #pannello select").forEach((b) => (b.disabled = si));
  }

  async function carica(conMessaggio) {
    const password = sessionStorage.getItem(KEY_PW);
    if (!password) return disconnetti();
    const filtro = $filtro.value;
    let r;
    try {
      r = await scarica(password, filtro);
    } catch (err) {
      esito([testoEccezione(err)], true);
      return false;
    }
    if (r.errore) {
      if (r.errore.status === 401) {
        disconnetti("Password non corretta. Inseriscila di nuovo.");
      } else {
        esito([testoErrore(r.errore, "elenco")], true); // l'elenco precedente resta
      }
      return false;
    }
    $lista.replaceChildren();
    if (!r.righe.length) $lista.appendChild(el("p", "muted", "Nessuna richiesta."));
    r.righe.forEach((x) => $lista.appendChild(renderRichiesta(x)));
    if (!conMessaggio) esito([], false);
    return true;
  }

  async function agisci(numero, azione, motivo) {
    if (occupato) return;
    const password = sessionStorage.getItem(KEY_PW);
    if (!password) return disconnetti();
    occupato = true;
    bloccaBottoni(true);
    esito(["Operazione in corso…"], false);
    let ricarica = false;
    try {
      const body = motivo ? { azione, motivo } : { azione };
      const r = await apiFetch("/operatore/richieste/" + encodeURIComponent(numero), {
        method: "POST",
        headers: intestazione(password),
        body,
      });
      if (r.ok) {
        const d = r.data || {};
        const testi = [
          "Richiesta n. " + numero + (d.stato === "approvata" ? " approvata." : " rifiutata."),
        ];
        if (d.card) testi.push(String(d.card));
        esito(testi, false);
        ricarica = true;
      } else if (r.status === 401) {
        disconnetti("Password non corretta. Inseriscila di nuovo.");
        return;
      } else {
        esito([testoErrore(r, "azione")], true);
        ricarica = r.status === 404 || r.status === 409; // elenco da aggiornare
      }
    } catch (err) {
      esito([testoEccezione(err)], true);
    } finally {
      occupato = false;
      bloccaBottoni(false);
    }
    if (ricarica) await carica(true);
  }

  $login.addEventListener("submit", async (e) => {
    e.preventDefault();
    if ($loginBtn.disabled || !$pw.value) return;
    const password = $pw.value;
    $loginBtn.disabled = true;
    esito(["Controllo in corso…"], false);
    try {
      const r = await apiFetch("/operatore/richieste?stato=in_attesa", {
        headers: intestazione(password),
      });
      if (r.ok) {
        sessionStorage.setItem(KEY_PW, password); // salvata solo se accettata
        $pw.value = "";
        $filtro.value = "in_attesa";
        mostra(true);
        esito([], false);
        await carica(false);
      } else if (r.status === 401) {
        $pw.value = "";
        esito(["Password non corretta."], true);
      } else {
        esito([testoErrore(r, "elenco")], true);
      }
    } catch (err) {
      esito([testoEccezione(err)], true);
    } finally {
      $loginBtn.disabled = false;
    }
  });

  $filtro.addEventListener("change", () => carica(false));
  document.getElementById("aggiorna").addEventListener("click", () => carica(false));
  document.getElementById("esci").addEventListener("click", () => disconnetti());

  if (sessionStorage.getItem(KEY_PW)) {
    mostra(true);
    carica(false);
  } else {
    mostra(false);
  }
})();
