/* =========================================================
   OnTheRoad — chat.js
   Pannello chat flottante. Prova POST /ask/stream (testo che si scrive man mano,
   Server-Sent Events); se lo stream non parte usa POST /ask (risposta intera).
   Il testo del modello entra nella pagina solo con textContent.
   ========================================================= */
"use strict";

(() => {
  const KEY_PW = "otr_chat_pw"; // sessionStorage: sparisce a chiusura scheda
  const KEY_SESSIONE = "otr_chat_sessione"; // localStorage: la conversazione continua

  function sessioneId() {
    let id = localStorage.getItem(KEY_SESSIONE);
    if (!id) {
      id = crypto.randomUUID();
      localStorage.setItem(KEY_SESSIONE, id);
    }
    return id;
  }

  /* Il modello può scrivere **grassetto** e citare i documenti del RAG come
     [pacchetti-002]: nel sito si mostra il testo senza asterischi né riferimenti. */
  function senzaMarkdown(testo) {
    return String(testo)
      .replace(/\*\*(.+?)\*\*/g, "$1")
      .replace(/\s*\[[A-Za-z][\w]*(?:-[\w]+)*-\d+\]/g, "")
      .replace(/[ \t]+([.,;:!?])/g, "$1");
  }

  /* Per i render a metà risposta: toglie la coda che senzaMarkdown non può ancora capire
     (una citazione "[pacchetti-0" senza "]", un "**" aperto), così non lampeggia. */
  function senzaMarkdownParziale(testo) {
    let t = String(testo).replace(/\s*\[(?:[A-Za-z][\w-]*)?$/, "");
    if ((t.match(/\*\*/g) || []).length % 2) {
      const i = t.lastIndexOf("**");
      t = t.slice(0, i) + t.slice(i + 2);
    }
    return senzaMarkdown(t.replace(/\*$/, ""));
  }

  /* Parser SSE minimo: dal buffer ricevuto fin qui restituisce gli eventi completi
     ({nome, dati}) e il resto incompleto. Ignora i commenti (": keep-alive"). */
  function leggiBlocchi(buffer) {
    const blocchi = buffer.replace(/\r\n/g, "\n").split("\n\n");
    const resto = blocchi.pop();
    const eventi = [];
    blocchi.forEach((blocco) => {
      let nome = "message";
      const dati = [];
      blocco.split("\n").forEach((riga) => {
        if (!riga || riga.startsWith(":")) return;
        if (riga.startsWith("event:")) nome = riga.slice(6).trim();
        else if (riga.startsWith("data:")) dati.push(riga.slice(5).replace(/^ /, ""));
      });
      if (!dati.length) return;
      try {
        eventi.push({ nome, dati: JSON.parse(dati.join("\n")) });
      } catch {
        /* evento malformato: ignorato */
      }
    });
    return { eventi, resto };
  }

  function el(tag, cls, testo) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (testo != null) e.textContent = testo;
    return e;
  }

  function renderChat() {
    if (document.getElementById("chatPanel")) return;

    const apri = el("button", "chat-fab", "Chiedi all'assistente");
    apri.type = "button";
    apri.setAttribute("aria-expanded", "false");
    apri.setAttribute("aria-controls", "chatPanel");

    const pannello = el("section", "chat-panel");
    pannello.id = "chatPanel";
    pannello.hidden = true;
    pannello.setAttribute("aria-label", "Assistente di viaggio");

    const testa = el("div", "chat-head");
    testa.appendChild(el("strong", null, "Assistente OnTheRoad"));
    const nuova = el("button", "chat-link", "Nuova conversazione");
    nuova.type = "button";
    testa.appendChild(nuova);

    const log = el("div", "chat-log");
    log.setAttribute("aria-live", "polite");

    const stato = el("p", "chat-stato");
    stato.setAttribute("role", "status");

    const form = el("form", "chat-form");
    const pw = el("input");
    pw.type = "password";
    pw.placeholder = "Password della chat";
    pw.autocomplete = "off";
    pw.setAttribute("aria-label", "Password della chat");
    const testo = el("textarea");
    testo.rows = 2;
    testo.maxLength = 2000;
    testo.placeholder = "Scrivi la tua domanda…";
    testo.setAttribute("aria-label", "Domanda");
    const invia = el("button", "btn btn-accent btn-sm", "Invia");
    invia.type = "submit";
    form.append(pw, testo, invia);

    pannello.append(testa, log, stato, form);
    document.body.append(apri, pannello);

    function mostraPassword() {
      pw.hidden = !!sessionStorage.getItem(KEY_PW);
    }

    function bolla(chi, contenuto) {
      const b = el("div", "chat-msg chat-" + chi, contenuto);
      log.appendChild(b);
      log.scrollTop = log.scrollHeight;
      return b;
    }

    function linkItinerari(ids) {
      if (!ids || !ids.length) return;
      const box = el("div", "chat-link-box");
      ids.forEach((id) => {
        const it = Itineraries.byId(id);
        const a = el("a", "chat-itin", it ? it.title : id);
        a.href = "itinerario.html?id=" + encodeURIComponent(id);
        box.appendChild(a);
      });
      log.appendChild(box);
      log.scrollTop = log.scrollHeight;
    }

    function occupato(si) {
      invia.disabled = si;
      testo.disabled = si;
      pw.disabled = si;
      stato.textContent = si ? "Sto cercando la risposta…" : "";
    }

    apri.addEventListener("click", () => {
      const aperto = pannello.hidden;
      pannello.hidden = !aperto;
      apri.setAttribute("aria-expanded", String(aperto));
      if (aperto) (pw.hidden ? testo : pw).focus();
    });

    nuova.addEventListener("click", () => {
      localStorage.setItem(KEY_SESSIONE, crypto.randomUUID());
      log.replaceChildren();
      stato.textContent = "";
    });

    /* Invio: invia, Shift+Invio: a capo. Passa dal submit del form, quindi
       usa lo stesso gestore del bottone (stessi controlli: vuota, già occupato). */
    testo.addEventListener("keydown", (e) => {
      if (e.key !== "Enter" || e.shiftKey || e.isComposing) return;
      e.preventDefault();
      if (invia.disabled || !testo.value.trim()) return;
      form.requestSubmit();
    });

    /* Errori HTTP (stream o /ask): stessi messaggi di sempre. */
    function erroreHttp(status, retryAfter, domanda) {
      if (status === 401) {
        sessionStorage.removeItem(KEY_PW);
        pw.value = "";
        testo.value = domanda; // non perdere la domanda
        bolla("errore", "Password non corretta. Inseriscila di nuovo.");
      } else if (status === 422) {
        bolla("errore", "Domanda non valida (da 1 a 2000 caratteri).");
      } else {
        bolla("errore", messaggioErroreApi(status, retryAfter, "domande"));
      }
    }

    /* Ripiego: POST /ask, risposta intera. */
    async function rispostaIntera(password, domanda) {
      const r = await apiFetch("/ask", {
        method: "POST",
        headers: { Authorization: "Bearer " + password },
        body: { domanda, sessione: sessioneId() },
      });
      if (r.ok) {
        sessionStorage.setItem(KEY_PW, password); // salvata solo se accettata
        pw.value = "";
        bolla("assistente", senzaMarkdown(r.data.testo));
        linkItinerari(r.data.itinerari);
      } else {
        erroreHttp(r.status, r.retryAfter, domanda);
      }
    }

    /* POST /ask/stream. Restituisce "ripiego" se lo stream non è partito (rete, 404/405,
       risposta non SSE): il chiamante passa a /ask. Dopo il primo evento niente ripiego
       (la domanda è già nella sessione). */
    async function rispostaInStreaming(password, domanda) {
      const base = (window.ONTHEROAD_CONFIG || {}).API_URL || "";
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), API_TIMEOUT_MS);
      try {
        let res;
        try {
          res = await fetch(base + "/ask/stream", {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              Accept: "text/event-stream",
              Authorization: "Bearer " + password,
            },
            body: JSON.stringify({ domanda, sessione: sessioneId() }),
            signal: ctrl.signal,
          });
        } catch (err) {
          if (err && err.name === "AbortError") throw new Error("timeout");
          return "ripiego"; // rete: si prova /ask
        }
        if (res.status === 404 || res.status === 405) return "ripiego";
        if (!res.ok) {
          const ra = parseInt(res.headers.get("Retry-After"), 10);
          erroreHttp(res.status, Number.isFinite(ra) ? ra : null, domanda);
          return "gestito";
        }
        const tipo = res.headers.get("Content-Type") || "";
        if (!tipo.startsWith("text/event-stream") || !res.body) {
          if (res.body) res.body.cancel().catch(() => {});
          return "ripiego";
        }
        sessionStorage.setItem(KEY_PW, password); // l'API ha accettato la password
        pw.value = "";

        const lettore = res.body.getReader();
        const decoder = new TextDecoder("utf-8");
        let buffer = "";
        let fumetto = null;
        let accumulato = "";
        let concluso = false;
        let ricevuto = false; // almeno un evento arrivato: da qui in poi mai il ripiego su /ask
        let programmato = false;

        function disegna() {
          if (programmato) return;
          programmato = true;
          requestAnimationFrame(() => {
            programmato = false;
            if (concluso || !fumetto) return;
            fumetto.textContent = senzaMarkdownParziale(accumulato);
            log.scrollTop = log.scrollHeight;
          });
        }

        function gestisci(ev) {
          ricevuto = true;
          const d = ev.dati || {};
          if (ev.nome === "stato" && typeof d.messaggio === "string") {
            stato.textContent = d.messaggio;
          } else if (ev.nome === "delta" && typeof d.testo === "string") {
            if (!fumetto) {
              fumetto = bolla("assistente", "");
              stato.textContent = "";
            }
            accumulato += d.testo;
            disegna();
          } else if (ev.nome === "fine") {
            concluso = true;
            if (!fumetto) fumetto = bolla("assistente", "");
            fumetto.textContent = senzaMarkdown(d.testo || "");
            if (d.corretto) {
              fumetto.after(el("p", "chat-nota", "Risposta corretta dopo il controllo dei numeri"));
            }
            linkItinerari(d.itinerari);
            log.scrollTop = log.scrollHeight;
          } else if (ev.nome === "errore") {
            concluso = true;
            bolla("errore", typeof d.messaggio === "string" ? d.messaggio : "Errore interno del servizio.");
          }
        }

        log.setAttribute("aria-busy", "true"); // niente annunci a ogni pezzo di testo
        try {
          while (!concluso) {
            let lettura;
            try {
              lettura = await lettore.read();
            } catch (err) {
              // Dopo il primo evento qualsiasi errore (reset, timeout) è una connessione
              // interrotta: il testo parziale resta, nessun ripiego. Prima, come sempre.
              if (ricevuto) break;
              throw err && err.name === "AbortError" ? new Error("timeout") : err;
            }
            const { value, done } = lettura;
            if (done) break;
            buffer += decoder.decode(value, { stream: true });
            const { eventi, resto } = leggiBlocchi(buffer);
            buffer = resto;
            eventi.forEach(gestisci);
          }
        } finally {
          log.removeAttribute("aria-busy");
          lettore.cancel().catch(() => {});
        }
        if (!concluso) bolla("errore", "Connessione interrotta. Riprova.");
        return "gestito";
      } finally {
        clearTimeout(timer);
      }
    }

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const domanda = testo.value.trim();
      if (!domanda || invia.disabled) return;

      let password = sessionStorage.getItem(KEY_PW);
      if (!password) {
        password = pw.value;
        if (!password) {
          stato.textContent = "Inserisci la password della chat.";
          pw.focus();
          return;
        }
      }

      bolla("utente", domanda);
      testo.value = "";
      occupato(true);
      try {
        if ((await rispostaInStreaming(password, domanda)) === "ripiego") {
          await rispostaIntera(password, domanda);
        }
      } catch (err) {
        bolla(
          "errore",
          err.message === "timeout"
            ? "La risposta ha richiesto troppo tempo. Riprova."
            : messaggioErroreApi(0, null, "domande")
        );
      } finally {
        occupato(false);
        mostraPassword();
        (pw.hidden ? testo : pw).focus();
      }
    });

    mostraPassword();
  }

  window.renderChat = renderChat;
  renderChat(); // gli script stanno a fine pagina: il body c'è già
})();
