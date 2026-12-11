/* Nudge - shared client. Same-origin API calls only; no external requests. */
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const page = document.body.dataset.page;
  const MAX_SUBMISSION = 4000;

  /* ---------- helpers ---------- */
  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }

  async function api(path, opts) {
    const res = await fetch(path, Object.assign({ headers: { "Content-Type": "application/json" } }, opts || {}));
    let body = null;
    try { body = await res.json(); } catch (e) { body = null; }
    if (!res.ok) {
      const msg = body && body.detail ? (typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail)) : res.statusText;
      const err = new Error(msg);
      err.status = res.status;
      throw err;
    }
    return body;
  }

  function store(key, value) {
    try {
      if (value === undefined) return window.localStorage.getItem(key);
      window.localStorage.setItem(key, value);
    } catch (e) { /* storage blocked: work without it */ }
    return null;
  }

  function sessionId() {
    let id = store("nudge_session");
    if (!id || !/^[A-Za-z0-9_-]{6,64}$/.test(id)) {
      const bytes = new Uint8Array(8);
      window.crypto.getRandomValues(bytes);
      id = "s-" + Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
      store("nudge_session", id);
    }
    return id;
  }

  async function runtime(target) {
    const node = $(target || "runtime");
    try {
      const h = await api("/api/health");
      if (node) node.textContent = h.llm_reachable ? "AI running offline on this computer" : "Offline backup mode (AI model not started)";
      return h;
    } catch (e) {
      if (node) node.textContent = "Can't reach Nudge on this computer";
      return null;
    }
  }

  function deviceId() {
    let id = store("nudge_anon_device");
    if (!id || !/^[A-Za-z0-9-]{8,64}$/.test(id)) {
      id = window.crypto.randomUUID ? window.crypto.randomUUID() : sessionId().replace(/_/g, "-") + "-dev";
      store("nudge_anon_device", id);
    }
    return id;
  }

  async function loadSheets(select, preferId) {
    const data = await api("/api/worksheets");
    const sheets = data.worksheets;
    const pick = [preferId, data.active_worksheet_id].find((w) => w && sheets.some((x) => x.worksheet_id === w)) || (sheets[0] && sheets[0].worksheet_id);
    select.textContent = "";
    sheets.forEach((w) => {
      const o = el("option", null, w.title);
      o.value = w.worksheet_id;
      if (w.worksheet_id === pick) o.selected = true;
      select.appendChild(o);
    });
    return { sheets, sheetId: pick, active: data.active_worksheet_id };
  }

  /* ---------- student ---------- */
  // Nudge buttons map onto the NudgeAI ladder: Ask = Level 1, Show me how = Level 2, Explain differently = Level 3.
  const LEVEL_OF = { ask: 1, show_how: 2, explain_differently: 3 };

  async function student() {
    const select = $("subject");
    let sheets = [];
    let sheetId = null;
    let activeSeen = null;
    const s = { original: "", taskId: null, taskText: "", mode: "ask", explainCount: 0, usedHelp: false, last: null, busy: false };

    function sheet() { return sheets.find((w) => w.worksheet_id === sheetId); }
    function renderSolved() { $("solved-n").textContent = store("nudge_solved_solo") || "0"; }

    function renderExamples() {
      const box = $("examples");
      box.textContent = "";
      (sheet() ? sheet().tasks : []).forEach((t) => {
        const b = el("button", "chip", "Task " + t.number);
        b.type = "button";
        b.title = t.text;
        b.addEventListener("click", () => { $("question").value = t.text; s.taskId = t.task_id; s.taskText = t.text; $("question").focus(); });
        box.appendChild(b);
      });
    }

    function show(which) {
      $("ask-card").hidden = which !== "ask";
      $("nudge-card").hidden = which !== "nudge";
      $("done-card").hidden = which !== "done";
    }

    function setBusy(on) {
      s.busy = on;
      $("thinking").hidden = !on;
      ["ask-btn", "got-it", "more-help", "new-q"].forEach((id) => { $(id).disabled = on; });
    }

    function showError(msg) {
      $("error").hidden = !msg;
      $("error").textContent = msg || "";
    }

    function renderSteps() {
      const steps = $("steps");
      steps.textContent = "";
      const dot = (on) => { steps.appendChild(el("i", on ? "on" : "")); };
      dot(true); dot(s.usedHelp); dot(s.explainCount > 0);
      let text = "asked";
      if (s.usedHelp) text = "shown how";
      if (s.explainCount > 0) text = "explained again" + (s.explainCount > 1 ? " ×" + s.explainCount : "");
      steps.appendChild(el("span", null, text));
    }

    function pushHistory(text) {
      if (!text) return;
      $("history").hidden = false;
      $("history-list").appendChild(el("li", null, text));
    }

    function render(out) {
      const r = out.result || {};
      if (s.last) pushHistory(s.last.result && s.last.result.micro_check_prompt);
      s.last = out;
      let expl = r.nudge_text || "";
      if (r.rule_or_twin_example) expl += "\n\n" + r.rule_or_twin_example;
      $("explanation").hidden = !expl;
      $("explanation").textContent = expl;
      $("explanation").style.whiteSpace = "pre-wrap";
      $("nudge-q").textContent = r.micro_check_prompt || "What's the first thing you'd try?";
      $("more-help").textContent = s.usedHelp ? "Explain differently" : "Show me how";
      $("teacher-hint").hidden = s.explainCount < 3;
      $("sources").textContent = "";
      renderSteps();
      show("nudge");
    }

    async function ask(mode) {
      if (s.busy) return;
      showError("");
      if (mode === "ask") {
        s.original = $("question").value.trim();
        if (!s.original) { showError("Type what you're stuck on first. Even half a sentence is fine."); return; }
        if (s.taskId && s.original !== s.taskText) s.taskId = null;  // edited text = free question
        s.explainCount = 0; s.usedHelp = false; s.last = null;
        $("history-list").textContent = ""; $("history").hidden = true;
      }
      const level = LEVEL_OF[mode];
      const body = { worksheet_id: sheetId, level: level, attempt: s.original };
      if (s.taskId) { body.task_id = s.taskId; body.attempt = mode === "ask" ? "" : "I read the task and I am still stuck on how to start it."; }
      else { body.task_id = "free"; body.free_question = s.original; }
      setBusy(true);
      try {
        const out = await api("/api/nudge", { method: "POST", body: JSON.stringify(body) });
        if (mode === "show_how") s.usedHelp = true;
        if (mode === "explain_differently") s.explainCount += 1;
        s.mode = mode;
        render(out);
        if (s.taskId) {
          // anonymous radar ping: only worksheet, task, level and a random device id leave this device
          api("/api/radar/ping", { method: "POST", body: JSON.stringify({ worksheet_id: sheetId, task_id: s.taskId, level: out.result.level, anon_device_id: deviceId() }) }).catch(() => {});
        }
      } catch (e) {
        showError(e.status === 428 ? e.message : "Nudge couldn't answer just now (" + e.message + "). Try again in a moment.");
      } finally {
        setBusy(false);
      }
    }

    function gotIt() {
      const solo = !s.usedHelp;
      if (solo) store("nudge_solved_solo", String(Number(store("nudge_solved_solo") || 0) + 1));
      renderSolved();
      $("done-title").textContent = solo ? "You got it yourself." : "You got it.";
      $("done-text").textContent = solo ? "After just one question. That one's yours." : "No answer handed over. That one's yours too.";
      show("done");
    }

    function reset() {
      $("question").value = "";
      $("history-list").textContent = ""; $("history").hidden = true;
      s.last = null; s.usedHelp = false; s.explainCount = 0; s.taskId = null;
      show("ask");
      $("question").focus();
    }

    async function reload(preferId) {
      ({ sheets, sheetId, active: activeSeen } = await loadSheets(select, preferId));
      renderExamples();
    }

    $("ask-btn").addEventListener("click", () => ask("ask"));
    $("question").addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) ask("ask"); });
    $("more-help").addEventListener("click", () => ask(s.usedHelp ? "explain_differently" : "show_how"));
    $("got-it").addEventListener("click", gotIt);
    $("new-q").addEventListener("click", reset);
    $("again").addEventListener("click", reset);
    select.addEventListener("change", () => { sheetId = select.value; renderExamples(); reset(); });

    renderSolved();
    runtime();
    try { await reload(); } catch (e) { showError("Can't load worksheets. Is Nudge running on this computer?"); }
    setInterval(async () => {
      try {
        const c = await api("/api/classroom");
        if (c.active_worksheet_id && c.active_worksheet_id !== activeSeen) await reload(c.active_worksheet_id);
      } catch (e) { /* keep current worksheet */ }
    }, 3000);
  }

  /* ---------- teacher ---------- */
  function bar(label, total, parts, max) {
    const row = el("div", "bar-row");
    const head = el("div", "bar-head");
    head.appendChild(el("span", null, label));
    head.appendChild(el("b", null, total));
    row.appendChild(head);
    const b = el("div", "bar");
    parts.forEach(([n, color]) => {
      const sp = el("span");
      sp.style.width = (max ? (100 * n) / max : 0) + "%";
      sp.style.background = color;
      b.appendChild(sp);
    });
    row.appendChild(b);
    return row;
  }

  async function teacher() {
    const select = $("subject");
    let sheets = [];
    let sheetId = null;

    async function renderJoin() {
      $("qr").src = "/api/qr.svg?scale=8";
      try { $("join-url").textContent = (await api("/api/join")).join_url.replace("/student.html", "/nudge/student.html"); } catch (e) { $("join-url").textContent = ""; }
    }

    function taskLabel(tid) {
      const w = sheets.find((x) => x.worksheet_id === sheetId);
      const t = w && w.tasks.find((x) => x.task_id === tid);
      return t ? "Task " + t.number + " · " + (t.text.length > 48 ? t.text.slice(0, 48) + "…" : t.text) : tid;
    }

    async function poll() {
      try {
        const st = await api("/api/radar/" + encodeURIComponent(sheetId));
        $("s-active").textContent = st.active_devices;
        $("s-turns").textContent = st.tasks.reduce((n, t) => n + t.stuck, 0);
        $("s-blocked").textContent = st.tasks.filter((t) => t.share >= 0.4).length;
        $("s-unsupported").textContent = st.tasks.reduce((n, t) => n + t.l3, 0);
        const box = $("topics");
        box.textContent = "";
        $("topics-legend").hidden = false;
        const max = Math.max(st.class_size, 1);
        st.tasks.forEach((t) => box.appendChild(bar(taskLabel(t.task_id), t.stuck + " / " + st.class_size, [[t.l1, "#2A4BD7"], [t.l2, "#8FA6F5"], [t.l3, "#1F2430"]], max)));
        const alertBox = $("traps");
        alertBox.textContent = "";
        if (st.alert) {
          alertBox.appendChild(el("p", "alert-hot", "PAUSE & RE-EXPLAIN AT BOARD: " + st.alert.stuck + " of " + st.alert.class_size + " students stuck on " + taskLabel(st.alert.task_id).split(" · ")[0]));
        } else {
          alertBox.appendChild(el("p", "empty", "No task needs a class-wide re-explanation right now."));
        }
        if (st.simulated) alertBox.appendChild(el("p", "small muted", "DEMO CLASS SIMULATION active · live phones are added on top"));
      } catch (e) { /* keep last numbers */ }
    }

    async function load(preferId) {
      ({ sheets, sheetId } = await loadSheets(select, preferId));
      poll();
    }

    select.addEventListener("change", async () => {
      sheetId = select.value;
      try { await api("/api/classroom/active", { method: "POST", body: JSON.stringify({ worksheet_id: sheetId }) }); } catch (e) { /* ignore */ }
      poll();
    });
    $("simulate").addEventListener("click", async () => { await api("/api/radar/simulate", { method: "POST", body: JSON.stringify({ worksheet_id: sheetId }) }); poll(); });
    $("reset").addEventListener("click", async () => { await api("/api/radar/reset", { method: "POST", body: JSON.stringify({ worksheet_id: sheetId }) }); poll(); });
    const drop = $("drop"), file = $("file");
    async function upload(f) {
      const fd = new FormData();
      fd.append("file", f);
      $("upload-msg").textContent = "Reading " + f.name + " on this laptop…";
      const r = await fetch("/api/worksheets/upload", { method: "POST", body: fd });
      let b = {}; try { b = await r.json(); } catch (e) { b = {}; }
      if (!r.ok) { $("upload-msg").textContent = "Upload failed: " + (b.detail || r.status); return; }
      $("upload-msg").textContent = "Split into " + b.worksheet.tasks.length + " tasks · now live for the class";
      await load(b.active_worksheet_id);
    }
    drop.addEventListener("click", () => file.click());
    file.addEventListener("change", (e) => { if (e.target.files[0]) upload(e.target.files[0]); });
    ["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
    ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
    drop.addEventListener("drop", (e) => { if (e.dataTransfer.files[0]) upload(e.dataTransfer.files[0]); });

    runtime();
    setInterval(runtime, 15000);
    renderJoin();
    await load();
    setInterval(poll, 2000);
  }

  if (page === "student") student();
  else if (page === "teacher") teacher();
  else runtime();
})();
