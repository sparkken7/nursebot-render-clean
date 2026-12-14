(() => {
  "use strict";
  const role = document.body.dataset.role;
  const $ = (id) => document.getElementById(id);
  const log = $("log"), notice = $("notice"), dot = $("dot"), statusText = $("statusText"), reconnectBtn = $("reconnect");
  let token = null, ws = null, connected = false, busy = false, closingOnPurpose = false;
  let patientName = "Pacientas", currentBubble = null;
  let activeScenario = "", currentMode = "", questions = [], editingQuestion = null, savingAnswer = false;
  let storageError = "", deletingQuestion = null;

  function applyQuestionState(m) {
    const scenario = m.sarasas_scenarijus || m.scenarijus;
    if (scenario && scenario !== activeScenario) return;
    questions = Array.isArray(m.klausimai) ? m.klausimai : [];
    storageError = m.saugyklos_klaida || "";
    deletingQuestion = null;
    renderQuestions();
  }

  function instructorSend(data) {
    if (!connected || !ws || ws.readyState !== WebSocket.OPEN) {
      showNotice("Ryšys su serveriu nutrūko. Prisijunkite iš naujo.", "err");
      return false;
    }
    ws.send(JSON.stringify(data));
    return true;
  }

  function renderQuestions() {
    if (role !== "instruktorius") return;
    const list = $("unmatchedList");
    list.replaceChildren();
    if (!questions.length || storageError) {
      const empty = document.createElement("p");
      empty.textContent = storageError || (connected ? "Neatpažintų klausimų nėra." : "Prisijunkite, kad matytumėte klausimus.");
      list.appendChild(empty);
    }
    questions.forEach(q => {
      const item = document.createElement("div"); item.className = "unmatched-item";
      const context = document.createElement("span"); context.className = "status";
      context.textContent = `Scenarijus: ${q.scenarijus} · Klausta kartų: ${q.kiekis} · ${fmtTime(q.laikas)}${q.atsakyta ? " · Atsakymas pridėtas" : ""}`;
      const text = document.createElement("p"); text.textContent = q.klausimas;
      const button = document.createElement("button"); button.type = "button"; button.className = "ghost";
      button.textContent = q.atsakyta ? "Ištrinti ištrintus klausimus" : "Pridėti atsakymą";
      button.disabled = !connected || !!storageError || savingAnswer || !!deletingQuestion || (!q.atsakyta && currentMode !== "intent");
      button.addEventListener("click", () => {
        if (q.atsakyta) {
          if (window.confirm("Visam laikui ištrinti šio klausimo atsakytus įrašus? Pridėtas atsakymas liks išsaugotas.")) {
            if (instructorSend({ veiksmas: "istrinti_klausima", id: q.id, scenarijus: activeScenario })) {
              deletingQuestion = q.id; renderQuestions();
            }
          }
          return;
        }
        editingQuestion = { id: q.id, scenarijus: activeScenario };
        $("answerForm").reset(); $("answerStatus").textContent = "";
        $("answerContext").textContent = `Aktyvus scenarijus: ${activeScenario}. Klausimas: ${q.klausimas}`;
        $("answerForm").classList.remove("hidden");
        $("keywords").focus();
      });
      item.append(context, text, button); list.appendChild(item);
    });
    $("downloadQuestions").disabled = !connected || !!storageError;
    $("saveAnswer").disabled = !connected || savingAnswer || currentMode !== "intent";
    $("cancelAnswer").disabled = savingAnswer;
  }

  function showNotice(text, kind) {
    if (!text) { notice.classList.add("hidden"); return; }
    notice.textContent = text; notice.className = "notice " + (kind || "warn");
  }
  function setStatus(state, text) {
    dot.className = "dot " + (state === "on" ? "on" : state === "off" ? "off" : "");
    statusText.textContent = text;
  }
  function addMsg(cls, who, text, extra) {
    const e = $("empty"); if (e) e.remove();
    const d = document.createElement("div"); d.className = "msg " + cls;
    if (who) { const w = document.createElement("span"); w.className = "who"; w.textContent = who;
      if (extra) { const s = document.createElement("span"); s.className = "sid"; s.textContent = extra; w.appendChild(s); }
      d.appendChild(w); }
    const t = document.createElement("span"); t.className = "txt"; t.textContent = text; d.appendChild(t);
    log.appendChild(d); log.scrollTop = log.scrollHeight; return d;
  }

  fetch("/busena").then(r => r.json()).then(b => {
    showMode(b.rezimas);
    if (!b.paruosta) { $("setup").textContent = "Konfigūracija nebaigta: " + (b.pranesimas || ""); $("setup").classList.remove("hidden"); }
  }).catch(() => { $("setup").textContent = "Nepavyko patikrinti serverio būsenos."; $("setup").classList.remove("hidden"); });

  function showMode(mode) {
    currentMode = mode;
    if ($("mode")) $("mode").textContent = mode === "intent" ? "Taisyklių" : mode === "openai" ? "OpenAI" : "Nežinomas";
  }

  $("tokenForm").addEventListener("submit", (e) => {
    e.preventDefault(); token = $("token").value; $("token").value = ""; connect();
  });
  reconnectBtn.addEventListener("click", () => token && connect());

  function connect() {
    if (ws) { closingOnPurpose = true; try { ws.close(); } catch (_) {} }
    closingOnPurpose = false;
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const path = role === "studentas" ? "/pacientas" : "/stebejimas";
    setStatus("", "Jungiamasi…"); reconnectBtn.classList.add("hidden"); showNotice("");
    const sock = new WebSocket(`${proto}//${location.host}${path}?tokenas=${encodeURIComponent(token)}`);
    ws = sock;
    sock.onopen = () => { if (ws !== sock) return; connected = true; setStatus("on", "Prisijungta");
      $("tokenForm").classList.add("hidden"); updateControls(); };
    sock.onmessage = (ev) => { if (ws !== sock) return; let m; try { m = JSON.parse(ev.data); } catch (_) { return; } handle(m); };
    sock.onclose = (ev) => {
      if (ws !== sock) return; connected = false; busy = false;
      if (role === "instruktorius" && savingAnswer) {
        savingAnswer = false;
        $("answerStatus").textContent = "Ryšys nutrūko. Patikrinkite sąrašą prisijungę iš naujo prieš kartodami išsaugojimą.";
      }
      deletingQuestion = null;
      updateControls();
      if (closingOnPurpose) return;
      setStatus("off", "Ryšys nutrūko");
      if (ev.code === 1008) {
        showNotice("Neteisingas prieigos kodas. Įveskite jį dar kartą.", "err");
        token = null; $("tokenForm").classList.remove("hidden");
      } else { showNotice("Ryšys su serveriu nutrūko. Bandykite prisijungti iš naujo.", "err"); reconnectBtn.classList.remove("hidden"); }
    };
  }

  // ---------- Student ----------
  let synthOk = "speechSynthesis" in window, ltVoice = null;
  function pickVoice() {
    if (!synthOk) return;
    const vs = speechSynthesis.getVoices();
    ltVoice = vs.find(v => (v.lang || "").toLowerCase().startsWith("lt")) || null;
    const info = $("ttsInfo"); if (!info) return;
    if (vs.length && !ltVoice) { info.textContent = "Lietuviško balso naršyklėje nerasta — atsakymai bus skaitomi numatytuoju balsu arba tik rodomi tekstu."; info.classList.remove("hidden"); }
    else info.classList.add("hidden");
  }
  function speak(text) {
    if (!synthOk) return;
    const u = new SpeechSynthesisUtterance(text); u.lang = "lt-LT"; u.rate = 0.85; if (ltVoice) u.voice = ltVoice;
    speechSynthesis.speak(u);
  }

  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  let rec = null, listening = false;

  function updateControls() {
    if (role !== "studentas") { $("scenarioSelect").disabled = !connected; renderQuestions(); return; }
    $("send").disabled = !connected || busy;
    $("talk").disabled = !connected || busy || !SR;
  }

  function sendText(text) {
    text = (text || "").trim();
    if (!text || !connected || busy) return;
    if (!ws || ws.readyState !== WebSocket.OPEN) {
      showNotice("Ryšys su serveriu nutrūko. Prisijunkite iš naujo.", "err"); return;
    }
    if (text.length > 4000) {
      showNotice("Žinutė per ilga. Įveskite iki 4000 simbolių.", "err"); return;
    }
    ws.send(JSON.stringify({ tekstas: text }));
    addMsg("studentas", "Jūs", text);
    busy = true; currentBubble = null; updateControls();
  }

  if (role === "studentas") {
    if (!synthOk) { $("ttsInfo").textContent = "Ši naršyklė nepalaiko kalbos sintezės — atsakymai bus rodomi tik tekstu."; $("ttsInfo").classList.remove("hidden"); }
    else { pickVoice(); speechSynthesis.onvoiceschanged = pickVoice; }
    if (!SR) showNotice("Ši naršyklė nepalaiko kalbos atpažinimo. Naudokite Chrome arba Edge, arba rašykite tekstu.", "warn");

    $("sendForm").addEventListener("submit", (e) => { e.preventDefault(); const v = $("text").value; if (connected && !busy && v.trim()) { $("text").value = ""; sendText(v); } });

    $("talk").addEventListener("click", () => {
      if (!SR) return;
      if (listening && rec) { rec.stop(); return; }
      if (synthOk) speechSynthesis.cancel();
      rec = new SR(); rec.lang = "lt-LT"; rec.interimResults = false; rec.maxAlternatives = 1;
      rec.onstart = () => { listening = true; $("talk").classList.add("listening"); $("talk").textContent = "Klausoma… (spauskite, kad sustabdytumėte)"; };
      rec.onend = () => { listening = false; $("talk").classList.remove("listening"); $("talk").textContent = "🎤 Kalbėti"; };
      rec.onresult = (ev) => { for (let i = ev.resultIndex; i < ev.results.length; i++) if (ev.results[i].isFinal) sendText(ev.results[i][0].transcript); };
      rec.onerror = (ev) => {
        const msgs = { "not-allowed": "Mikrofono naudoti neleista. Leiskite prieigą naršyklės nustatymuose.",
          "service-not-allowed": "Mikrofono naudoti neleista. Leiskite prieigą naršyklės nustatymuose.",
          "audio-capture": "Mikrofonas nerastas arba neveikia.",
          "network": "Kalbos atpažinimui reikia interneto ryšio. Patikrinkite ryšį.",
          "no-speech": "Nieko neišgirdau. Pabandykite dar kartą.",
          "language-not-supported": "Lietuvių kalbos atpažinimas šioje naršyklėje nepalaikomas." };
        if (ev.error !== "aborted") showNotice(msgs[ev.error] || "Kalbos atpažinimo klaida.", "err");
      };
      try { rec.start(); } catch (_) {
        showNotice("Nepavyko įjungti mikrofono. Bandykite dar kartą arba rašykite tekstu.", "err");
      }
    });
  } else {
    setInterval(() => {
      if (connected && !savingAnswer && !deletingQuestion && ws?.readyState === WebSocket.OPEN) {
        instructorSend({ veiksmas: "atnaujinti" });
      }
    }, 10000);
    $("downloadQuestions").addEventListener("click", () => instructorSend({ veiksmas: "parsisiusti" }));
    $("cancelAnswer").addEventListener("click", () => {
      editingQuestion = null; $("answerForm").classList.add("hidden");
    });
    $("answerForm").addEventListener("submit", e => {
      e.preventDefault();
      if (!editingQuestion || savingAnswer) return;
      const keywords = $("keywords").value, answer = $("patientAnswer").value;
      if (!keywords.trim() || !answer.trim() || [...keywords].length > 200 || [...answer].length > 200) {
        $("answerStatus").textContent = "Abu laukai turi būti netušti ir ne ilgesni nei 200 simbolių."; return;
      }
      if (instructorSend({
        veiksmas: "prideti_atsakyma", ...editingQuestion, raktai: keywords, atsakymas: answer,
      })) {
        savingAnswer = true; $("answerStatus").textContent = "Saugoma…"; renderQuestions();
      }
    });
    $("scenarioSelect").addEventListener("change", (e) => {
      if (connected) ws.send(JSON.stringify({ scenarijus: e.target.value }));
    });
  }

  const fmtTime = (t) => { const d = t ? new Date(t) : new Date(); return isNaN(d) ? String(t) : d.toLocaleTimeString("lt-LT", { hour: "2-digit", minute: "2-digit", second: "2-digit" }); };
  const sesLabel = (s) => "#" + String(s ?? "").slice(0, 6);

  function handle(m) {
    switch (m.tipas) {
      case "sakinys": {
        if (role !== "studentas") return;
        if (!currentBubble) currentBubble = addMsg("pacientas", patientName + ":", m.tekstas);
        else { const t = currentBubble.querySelector(".txt"); t.textContent += " " + m.tekstas; log.scrollTop = log.scrollHeight; }
        speak(m.tekstas); break;
      }
      case "pabaiga": busy = false; currentBubble = null; updateControls(); break;
      case "klaida":
        addMsg("sys", null, m.tekstas || "Įvyko klaida.");
        if (role === "instruktorius" && savingAnswer) {
          savingAnswer = false; $("answerStatus").textContent = m.tekstas || "Nepavyko išsaugoti atsakymo.";
        }
        deletingQuestion = null;
        busy = false; currentBubble = null; updateControls(); break;
      case "busena": {
        showMode(m.rezimas);
        const sc = m.scenarijus || "jonas";
        activeScenario = sc;
        patientName = sc.charAt(0).toUpperCase() + sc.slice(1);
        if (role === "studentas") { $("scenario").textContent = "Scenarijus: " + sc; }
        else {
          if (Array.isArray(m.klausimai)) applyQuestionState(m);
          const sel = $("scenarioSelect"); sel.replaceChildren();
          (Array.isArray(m.scenarijai) ? m.scenarijai : []).forEach(n => { const o = document.createElement("option"); o.value = n; o.textContent = n; sel.appendChild(o); });
          if (!sel.options.length) { const o = document.createElement("option"); o.textContent = "Scenarijų nėra"; sel.appendChild(o); sel.disabled = true; }
          else { sel.value = sc; sel.disabled = !connected; }
          addMsg("sys", null, "Aktyvus scenarijus: " + sc);
        }
        break;
      }
      case "zinute": {
        if (role !== "instruktorius") return;
        const st = m.autorius === "studentas";
        addMsg(st ? "studentas" : "pacientas", (st ? "Studentas" : "Pacientas") + " · " + fmtTime(m.laikas), m.tekstas, sesLabel(m.sesija));
        break;
      }
      case "prisijungimas":
        if (role === "instruktorius") addMsg("sys", null, `Sesija ${sesLabel(m.sesija)} ${m.prisijunges ? "prisijungė" : "atsijungė"} · ${fmtTime()}`);
        break;
      case "neatpazintas_klausimas":
        if (role !== "instruktorius") return;
        addMsg("unmatched", "Neatpažintas klausimas · " + fmtTime(m.laikas), m.klausimas, sesLabel(m.sesija));
        applyQuestionState(m); break;
      case "neatpazinti_klausimai":
        if (role === "instruktorius") applyQuestionState(m);
        break;
      case "atsakymas_pridetas":
        if (role !== "instruktorius") return;
        savingAnswer = false; editingQuestion = null;
        $("answerForm").classList.add("hidden"); $("answerForm").reset();
        showNotice(m.tekstas, "ok"); renderQuestions(); break;
      case "klausimu_failas": {
        if (role !== "instruktorius") return;
        const url = URL.createObjectURL(new Blob([m.tekstas], { type: "text/plain;charset=utf-8" }));
        const link = document.createElement("a"); link.href = url; link.download = `neatpazinti_klausimai_${m.scenarijus}.txt`;
        document.body.appendChild(link); link.click(); link.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1000); break;
      }
    }
  }

  window.addEventListener("pagehide", () => {
    if (synthOk) speechSynthesis.cancel();
    if (rec) try { rec.abort(); } catch (_) {}
    closingOnPurpose = true; if (ws) try { ws.close(); } catch (_) {}
    token = null;
  });
})();
