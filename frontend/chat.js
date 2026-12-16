/* =========================================================
   OnTheRoad — chat.js
   Pannello chat flottante, collegato a POST /ask.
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
        } else if (r.status === 401) {
          sessionStorage.removeItem(KEY_PW);
          pw.value = "";
          testo.value = domanda; // non perdere la domanda
          bolla("errore", "Password non corretta. Inseriscila di nuovo.");
        } else if (r.status === 422) {
          bolla("errore", "Domanda non valida (da 1 a 2000 caratteri).");
        } else {
          bolla("errore", messaggioErroreApi(r.status, r.retryAfter, "domande"));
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
