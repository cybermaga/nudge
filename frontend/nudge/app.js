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

  async function loadPacks(select) {
    const { packs } = await api("/api/packs");
    const q = new URLSearchParams(window.location.search).get("course");
    const saved = store("nudge_course");
    const pick = [q, saved].find((c) => c && packs.some((p) => p.course_id === c)) || (packs[0] && packs[0].course_id);
    select.textContent = "";
    packs.forEach((p) => {
      const o = el("option", null, p.title);
      o.value = p.course_id;
      if (p.course_id === pick) o.selected = true;
      select.appendChild(o);
    });
    return { packs, course: pick };
  }

  /* ---------- student ---------- */
  // Until the backend supports `mode`, the request also carries a plain-language instruction.
  const SHOW_HOW_NOTE = "\n\n(The student is still stuck and pressed \"Show me how\". Explain the general method step by step using a similar example with different numbers or a different case. Do not solve the student's own task or state its final result. End with one question that hands it back.)";
  const VARIANT_NOTES = [
    "\n\n(The student still doesn't get it. Explain the same method again in much simpler words and shorter sentences. Do not solve the student's own task.)",
    "\n\n(The student still doesn't get it. Break the method into very small steps and give only the first one or two. Do not solve the student's own task.)",
    "\n\n(The student still doesn't get it. Show the method on a different similar example. Do not solve the student's own task.)",
    "\n\n(The student still doesn't get it. Explain the idea with an everyday picture or analogy. Do not solve the student's own task.)",
  ];

  async function student() {
    const sid = sessionId();
    const select = $("subject");
    let packs = [];
    let course = null;
    const s = { original: "", mode: "ask", explainCount: 0, usedHelp: false, last: null, busy: false };

    function pack() { return packs.find((p) => p.course_id === course); }

    function renderSolved() { $("solved-n").textContent = store("nudge_solved_solo") || "0"; }

    function renderExamples() {
      const box = $("examples");
      box.textContent = "";
      (pack() ? pack().presets : []).forEach((preset) => {
        const b = el("button", "chip", preset.label.replace(/\s*\(.*\)\s*$/, ""));
        b.type = "button";
        b.addEventListener("click", () => { $("question").value = preset.text; $("question").focus(); });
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
      const dot = (on) => { const i = el("i", on ? "on" : ""); steps.appendChild(i); };
      dot(true);
      dot(s.usedHelp);
      dot(s.explainCount > 0);
      let text = "asked";
      if (s.usedHelp) text = "shown how";
      if (s.explainCount > 0) text = "explained again" + (s.explainCount > 1 ? " ×" + s.explainCount : "");
      steps.appendChild(el("span", null, text));
    }

    function renderSources(ids) {
      const box = $("sources");
      box.textContent = "";
      const p = pack();
      if (!p || !ids || !ids.length) return;
      box.appendChild(el("span", "small muted", "From your material"));
      ids.forEach((sid2) => {
        const src = p.sources.find((x) => x.source_id === sid2);
        if (!src) return;
        const d = el("details", "source");
        const sum = el("summary");
        sum.appendChild(el("b", null, src.source_id + " "));
        sum.appendChild(document.createTextNode(src.title));
        d.appendChild(sum);
        d.appendChild(el("p", null, src.text));
        box.appendChild(d);
      });
    }

    function pushHistory(text) {
      if (!text) return;
      $("history").hidden = false;
      $("history-list").appendChild(el("li", null, text));
    }

    function render(out, mode) {
      const r = out.result || {};
      if (s.last) pushHistory(s.last.result && s.last.result.socratic_question);
      s.last = out;
      let expl = r.explanation || (mode !== "ask" ? r.critique : "");
      if (r.grounding_status === "answer_fishing_blocked") {
        expl = "I can't hand you the answer, but you're closer than you think. Let's get you there.";
      }
      $("explanation").hidden = !expl;
      $("explanation").textContent = expl || "";
      $("nudge-q").textContent = r.socratic_question || "What's the first thing you'd try?";
      $("more-help").textContent = s.usedHelp ? "Explain differently" : "Show me how";
      $("teacher-hint").hidden = s.explainCount < 3;
      renderSteps();
      renderSources(r.cited_sources);
      show("nudge");
    }

    async function ask(mode) {
      if (s.busy) return;
      showError("");
      if (mode === "ask") {
        s.original = $("question").value.trim();
        if (!s.original) { showError("Type what you're stuck on first. Even half a sentence is fine."); return; }
        s.explainCount = 0; s.usedHelp = false; s.last = null;
        $("history-list").textContent = ""; $("history").hidden = true;
      }
      let note = "";
      let variant = 0;
      if (mode === "show_how") { s.usedHelp = true; note = SHOW_HOW_NOTE; }
      if (mode === "explain_differently") { variant = s.explainCount % VARIANT_NOTES.length; s.explainCount += 1; note = VARIANT_NOTES[variant]; }
      s.mode = mode;
      setBusy(true);
      try {
        const out = await api("/api/sparring/evaluate", {
          method: "POST",
          body: JSON.stringify({
            course_id: course, session_id: sid, student_handle: "",
            submission: (s.original + note).slice(0, MAX_SUBMISSION),
            mode: mode, variant: variant,
          }),
        });
        render(out, mode);
      } catch (e) {
        showError("Nudge couldn't answer just now (" + e.message + "). Try again in a moment.");
      } finally {
        setBusy(false);
      }
    }

    async function gotIt() {
      const solo = !s.usedHelp;
      if (solo) store("nudge_solved_solo", String(Number(store("nudge_solved_solo") || 0) + 1));
      renderSolved();
      $("done-title").textContent = solo ? "You got it yourself." : "You got it.";
      $("done-text").textContent = solo ? "After just one question. That one's yours." : "No answer handed over. That one's yours too.";
      show("done");
      const topic = s.last && s.last.result && s.last.result.topic;
      try {
        await api("/api/sparring/resolved", { method: "POST", body: JSON.stringify({ course_id: course, session_id: sid, topic: topic || "", after_mode: s.mode }) });
      } catch (e) { /* older backend without /resolved: counting stays local */ }
    }

    function reset() {
      $("question").value = "";
      $("history-list").textContent = ""; $("history").hidden = true;
      s.last = null; s.usedHelp = false; s.explainCount = 0;
      show("ask");
      $("question").focus();
    }

    $("ask-btn").addEventListener("click", () => ask("ask"));
    $("question").addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) ask("ask"); });
    $("more-help").addEventListener("click", () => ask(s.usedHelp ? "explain_differently" : "show_how"));
    $("got-it").addEventListener("click", gotIt);
    $("new-q").addEventListener("click", reset);
    $("again").addEventListener("click", reset);
    select.addEventListener("change", () => { course = select.value; store("nudge_course", course); renderExamples(); reset(); });

    renderSolved();
    runtime();
    try {
      ({ packs, course } = await loadPacks(select));
      renderExamples();
    } catch (e) {
      showError("Can't load subjects. Is Nudge running on this computer?");
    }
  }

  /* ---------- teacher ---------- */
  const TRAP_TEXT = {
    cherry_picking: "Only using the evidence that fits",
    correlation_vs_causation: "Mixing up “happens together” and “causes”",
    unverified_assumption: "A step without evidence",
    strawman: "Arguing against a weaker version",
    false_dichotomy: "Seeing only two options",
  };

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
    let course = null;
    let timer = null;

    async function renderJoin() {
      $("qr").src = "/api/qr.svg?course=" + encodeURIComponent(course) + "&scale=8";
      try {
        const j = await api("/api/join?course=" + encodeURIComponent(course));
        $("join-url").textContent = j.join_url;
      } catch (e) { $("join-url").textContent = ""; }
    }

    function renderTopics(stats) {
      const box = $("topics");
      box.textContent = "";
      const topics = Array.isArray(stats.topic_counts) ? stats.topic_counts : [];
      $("topics-legend").hidden = !topics.length;
      if (!topics.length) {
        box.appendChild(el("p", "empty", "No topics yet. They appear here as soon as students ask and the backend sends topic labels."));
        return;
      }
      const sorted = topics.slice().sort((a, b) => (b.show_how + b.explain_differently) - (a.show_how + a.explain_differently) || b.asks - a.asks).slice(0, 6);
      const max = Math.max(...sorted.map((t) => (t.asks || 0) + (t.show_how || 0) + (t.explain_differently || 0)), 1);
      sorted.forEach((t) => {
        const total = (t.asks || 0) + (t.show_how || 0) + (t.explain_differently || 0);
        box.appendChild(bar(t.topic, total, [[t.asks || 0, "#2A4BD7"], [t.show_how || 0, "#8FA6F5"], [t.explain_differently || 0, "#1F2430"]], max));
      });
    }

    function renderTraps(stats) {
      const box = $("traps");
      box.textContent = "";
      const entries = Object.entries(stats.fallacy_counts || {}).filter(([k]) => TRAP_TEXT[k]).sort((a, b) => b[1] - a[1]);
      if (!entries.length) { box.appendChild(el("p", "empty", "No thinking traps spotted yet.")); return; }
      const max = Math.max(...entries.map((e) => e[1]), 1);
      entries.forEach(([k, n]) => box.appendChild(bar(TRAP_TEXT[k], n, [[n, "#2A4BD7"]], max)));
    }

    async function poll() {
      try {
        const st = await api("/api/hub/stats?course_id=" + encodeURIComponent(course));
        const sc = st.status_counts || {};
        $("s-active").textContent = st.active_students;
        $("s-turns").textContent = st.total_turns;
        $("s-blocked").textContent = sc.answer_fishing_blocked || 0;
        $("s-unsupported").textContent = (sc.unsupported_leap || 0) + (sc.contradicts_source || 0);
        renderTopics(st);
        renderTraps(st);
      } catch (e) { /* keep last numbers; runtime pill shows reachability */ }
    }

    function start() {
      if (timer) clearInterval(timer);
      renderJoin();
      poll();
      timer = setInterval(poll, 4000);
    }

    select.addEventListener("change", () => { course = select.value; store("nudge_course", course); start(); });
    runtime();
    setInterval(runtime, 15000);
    ({ course } = await loadPacks(select));
    start();
  }

  if (page === "student") student();
  else if (page === "teacher") teacher();
  else runtime();
})();
