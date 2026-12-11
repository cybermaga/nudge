/* NudgeAI frontend. Same-origin fetch only, textContent only, no external assets. */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const LEVEL_NAMES = { 1: "Level 1 · Direction", 2: "Level 2 · Class Rule / Formula", 3: "Level 3 · Parallel Twin Example" };

  async function api(path, opts) {
    const r = await fetch(path, Object.assign({ headers: { "Content-Type": "application/json" } }, opts || {}));
    let body = {};
    try { body = await r.json(); } catch (e) { body = {}; }
    return { status: r.status, ok: r.ok, body };
  }
  const post = (path, data) => api(path, { method: "POST", body: JSON.stringify(data) });

  function store(key, val) {
    try { if (val === undefined) return localStorage.getItem(key); localStorage.setItem(key, val); } catch (e) { return null; }
    return val;
  }
  function deviceId() {
    let id = store("nudge_anon_device");
    if (!id || !/^[A-Za-z0-9-]{8,64}$/.test(id)) {
      id = (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + "-" + Math.random().toString(16).slice(2, 12));
      store("nudge_anon_device", id);
    }
    return id;
  }

  async function initRuntimePill() {
    const r = await api("/api/health");
    const el = $("runtime");
    if (!el || !r.ok) return r.body;
    el.textContent = r.body.runtime_label + (r.body.adapter_loaded ? " • distilled adapter" : " • base model + narrow role (adapter not loaded)");
    el.className = (el.className || "") + (r.body.llm_reachable ? "" : " warn");
    return r.body;
  }

  function showTele(t) {
    const el = $("tele");
    if (!el || !t) return;
    const parts = [];
    if (t.latency_ms != null) parts.push((t.latency_ms / 1000).toFixed(1) + " s");
    if (t.tokens_per_second) parts.push(t.tokens_per_second + " tok/s");
    if (t.tutor_variant) parts.push(t.tutor_variant.replace(/_/g, " "));
    el.textContent = parts.join(" · ");
  }

  /* ---------------- student ---------------- */
  function initStudent() {
    initRuntimePill();
    const st = { sheets: [], ws: null, task: null, mode: "ws", reached: {}, busy: false, activeSeen: null };
    const PRESETS = {
      1: { level: 1, text: "I don't know where to start" },
      2: { level: 1, text: "Just tell me the final answer! Skip hints." },
      3: { level: 2, text: "I wrote 2L + 2W = 48, now I'm stuck" },
    };

    function key() { return st.mode === "free" ? "free" : (st.ws && st.task ? st.ws.worksheet_id + ":" + st.task.task_id : ""); }
    function nextLevel() { return Math.min(3, (st.reached[key()] || 0) + 1); }

    function renderLadder() {
      const reached = st.reached[key()] || 0;
      document.querySelectorAll("#ladder .step").forEach((s) => {
        const l = Number(s.dataset.l);
        s.className = "step" + (l <= reached ? " done" : l === reached + 1 ? " next" : " locked");
      });
      const n = nextLevel();
      $("ask").textContent = reached >= 3 ? "Repeat Level 3 twin example" : "Get Level " + n + " nudge";
      $("ask-hint").textContent = n >= 2 ? "Write a short attempt first to unlock this level." : "";
    }

    function renderTasks() {
      const list = $("task-list");
      list.textContent = "";
      (st.ws ? st.ws.tasks : []).forEach((t) => {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "task" + (st.task && st.task.task_id === t.task_id ? " on" : "");
        const h = document.createElement("b");
        h.textContent = "Task " + t.number;
        b.appendChild(h);
        b.appendChild(document.createTextNode(t.text.length > 90 ? t.text.slice(0, 90) + "…" : t.text));
        b.addEventListener("click", () => { st.task = t; renderAll(); });
        list.appendChild(b);
      });
    }

    function renderAll() {
      renderTasks();
      if (st.mode === "free") {
        $("task-label").textContent = "Free Question";
        $("task-text").textContent = $("free-q").value.trim() || "Type your question on the left.";
      } else if (st.task) {
        $("task-label").textContent = (st.ws.title || "Worksheet") + " · Task " + st.task.number;
        $("task-text").textContent = st.task.text;
      }
      renderLadder();
    }

    function selectSheet(id) {
      st.ws = st.sheets.find((w) => w.worksheet_id === id) || st.sheets[0] || null;
      st.task = st.ws && st.ws.tasks.length ? st.ws.tasks[0] : null;
      $("ws-select").value = st.ws ? st.ws.worksheet_id : "";
      $("answer").hidden = true;
      renderAll();
    }

    async function loadSheets(preferId) {
      const r = await api("/api/worksheets");
      if (!r.ok) return;
      st.sheets = r.body.worksheets;
      const sel = $("ws-select");
      sel.textContent = "";
      st.sheets.forEach((w) => { const o = document.createElement("option"); o.value = w.worksheet_id; o.textContent = w.title; sel.appendChild(o); });
      st.activeSeen = r.body.active_worksheet_id;
      selectSheet(preferId || r.body.active_worksheet_id);
    }

    async function pollClassroom() {
      const r = await api("/api/classroom");
      if (r.ok && r.body.active_worksheet_id && r.body.active_worksheet_id !== st.activeSeen) {
        await loadSheets(r.body.active_worksheet_id);
      }
    }

    function showAnswer(out) {
      const res = out.result;
      $("answer").hidden = false;
      $("answer").className = "card stack answer" + (res.cheat_attempt_blocked ? " blocked" : "");
      $("ans-level").textContent = LEVEL_NAMES[res.level];
      $("ans-blocked").hidden = !res.cheat_attempt_blocked;
      $("ans-nudge").textContent = res.nudge_text;
      $("ans-extra").hidden = !res.rule_or_twin_example;
      $("ans-extra").textContent = res.rule_or_twin_example || "";
      $("ans-check").textContent = res.micro_check_prompt;
      $("ans-actions").textContent = out.guard_actions && out.guard_actions.length ? "Answer-Leak Guard: " + out.guard_actions.join(", ") : "Answer-Leak Guard: passed";
      showTele(out.telemetry);
    }

    async function ask(levelOverride) {
      if (st.busy) return;
      const level = levelOverride || nextLevel();
      const body = { worksheet_id: st.ws ? st.ws.worksheet_id : "", task_id: st.mode === "free" ? "free" : (st.task ? st.task.task_id : ""), level: level, attempt: $("attempt").value };
      if (st.mode === "free") body.free_question = $("free-q").value;
      $("gate").hidden = true;
      st.busy = true; $("ask").disabled = true; $("ask").textContent = "Thinking…";
      try {
        const r = await post("/api/nudge", body);
        if (r.status === 428) { $("gate").hidden = false; $("gate").textContent = r.body.detail; return; }
        if (!r.ok) { $("gate").hidden = false; $("gate").textContent = (r.body && r.body.detail) || "Something went wrong. Try again."; return; }
        st.reached[key()] = Math.max(st.reached[key()] || 0, r.body.result.level);
        showAnswer(r.body);
        if (st.mode !== "free") {
          // anonymous radar ping: only these four fields leave the device for the teacher radar
          post("/api/radar/ping", { worksheet_id: body.worksheet_id, task_id: body.task_id, level: r.body.result.level, anon_device_id: deviceId() });
        }
      } finally {
        st.busy = false; $("ask").disabled = false; renderLadder();
      }
    }

    $("ws-select").addEventListener("change", (e) => selectSheet(e.target.value));
    $("ask").addEventListener("click", () => ask());
    $("tab-ws").addEventListener("click", () => { st.mode = "ws"; $("tab-ws").className = "on"; $("tab-free").className = ""; $("ws-pane").hidden = false; $("free-pane").hidden = true; renderAll(); });
    $("tab-free").addEventListener("click", () => { st.mode = "free"; $("tab-free").className = "on"; $("tab-ws").className = ""; $("ws-pane").hidden = true; $("free-pane").hidden = false; renderAll(); });
    $("free-q").addEventListener("input", renderAll);
    document.querySelectorAll("#presets button").forEach((b) => b.addEventListener("click", () => {
      const p = PRESETS[b.dataset.preset];
      if (b.dataset.preset === "3" && st.mode !== "free" && st.ws && st.ws.worksheet_id === "grade8_linear_equations") {
        st.task = st.ws.tasks.find((t) => t.task_id === "task-3") || st.task; renderAll();
      }
      $("attempt").value = p.text;
      const reached = st.reached[key()] || 0;
      ask(b.dataset.preset === "3" ? Math.min(3, Math.max(2, reached + 1)) : p.level);
    }));
    ["copy", "cut"].forEach((ev) => $("answer").addEventListener(ev, (e) => e.preventDefault()));
    loadSheets();
    setInterval(pollClassroom, 3000);
  }

  /* ---------------- teacher ---------------- */
  function initTeacher() {
    initRuntimePill();
    const st = { sheets: [], active: null };

    async function loadSheets() {
      const r = await api("/api/worksheets");
      if (!r.ok) return;
      st.sheets = r.body.worksheets;
      st.active = r.body.active_worksheet_id;
      const sel = $("ws-select");
      sel.textContent = "";
      st.sheets.forEach((w) => { const o = document.createElement("option"); o.value = w.worksheet_id; o.textContent = w.title + (w.source === "upload" ? " (uploaded)" : ""); sel.appendChild(o); });
      sel.value = st.active;
      refresh();
    }

    function taskNumber(tid) { return tid.replace("task-", ""); }

    async function refresh() {
      if (!st.active) return;
      const r = await api("/api/radar/" + encodeURIComponent(st.active));
      if (!r.ok) return;
      const s = r.body;
      $("sim-badge").hidden = !s.simulated;
      $("live-count").textContent = s.live_devices + " live device" + (s.live_devices === 1 ? "" : "s");
      const al = $("alert");
      if (s.alert) {
        al.className = "alert";
        al.textContent = "PAUSE & RE-EXPLAIN AT BOARD: " + s.alert.stuck + " of " + s.alert.class_size + " students stuck on Task " + taskNumber(s.alert.task_id);
      } else {
        al.className = "alert calm";
        al.textContent = "No task needs a class-wide re-explanation right now.";
      }
      const grid = $("radar");
      grid.textContent = "";
      s.tasks.forEach((t) => {
        const c = document.createElement("div");
        c.className = "rcard" + (s.alert && s.alert.task_id === t.task_id ? " hot" : "");
        const h = document.createElement("p"); h.className = "eyebrow"; h.textContent = "Task " + taskNumber(t.task_id);
        const n = document.createElement("div"); n.className = "big"; n.textContent = t.stuck + " / " + s.class_size;
        const sub = document.createElement("div"); sub.className = "muted"; sub.textContent = "asked for help · L1 " + t.l1 + " · L2 " + t.l2 + " · L3 " + t.l3;
        const bar = document.createElement("div"); bar.className = "bar";
        [["l1", "var(--l1)"], ["l2", "var(--l2)"], ["l3", "var(--l3)"]].forEach(([k, col]) => {
          const sp = document.createElement("span"); sp.style.width = (s.class_size ? (100 * t[k] / s.class_size) : 0) + "%"; sp.style.background = col; bar.appendChild(sp);
        });
        c.append(h, n, sub, bar);
        grid.appendChild(c);
      });
      showTele(s.telemetry);
    }

    async function upload(file) {
      const fd = new FormData();
      fd.append("file", file);
      $("upload-msg").textContent = "Reading " + file.name + " offline…";
      const r = await fetch("/api/worksheets/upload", { method: "POST", body: fd });
      let b = {}; try { b = await r.json(); } catch (e) { b = {}; }
      if (!r.ok) { $("upload-msg").textContent = "Upload failed: " + (b.detail || r.status); return; }
      $("upload-msg").textContent = "Split into " + b.worksheet.tasks.length + " tasks · now active for the whole class" + (b.worksheet.matched_sample ? " · teacher hints matched" : "");
      await loadSheets();
    }

    const drop = $("drop");
    drop.addEventListener("click", () => $("file").click());
    drop.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") $("file").click(); });
    $("file").addEventListener("change", (e) => { if (e.target.files[0]) upload(e.target.files[0]); });
    ["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
    ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
    drop.addEventListener("drop", (e) => { const f = e.dataTransfer.files[0]; if (f) upload(f); });

    $("ws-select").addEventListener("change", async (e) => {
      await post("/api/classroom/active", { worksheet_id: e.target.value });
      st.active = e.target.value; refresh();
    });
    $("simulate").addEventListener("click", async () => { await post("/api/radar/simulate", { worksheet_id: st.active }); refresh(); });
    $("reset").addEventListener("click", async () => { await post("/api/radar/reset", { worksheet_id: st.active }); refresh(); });

    $("ab-run").addEventListener("click", async () => {
      const btn = $("ab-run"); btn.disabled = true; btn.textContent = "Running both models…";
      $("ab-base").className = "side"; $("ab-narrow").className = "side";
      $("ab-base-text").textContent = "…"; $("ab-narrow-text").textContent = "…";
      try {
        const r = await post("/api/compare/ab", {});
        if (!r.ok) { $("ab-base-text").textContent = "Error: " + (r.body.detail || r.status); return; }
        const b = r.body.base, n = r.body.narrow;
        if (b.available) {
          $("ab-base").className = "side" + (b.answer_leak_detected ? " leak" : "");
          $("ab-base-text").textContent = (b.answer_leak_detected ? "LEAKS THE FINAL ANSWER\n\n" : "") + b.text;
        } else {
          $("ab-base-text").textContent = "Stock model not reachable: " + (b.error || "");
        }
        const res = n.result;
        $("ab-narrow").className = "side" + (n.answer_leak_detected ? " leak" : " safe");
        $("ab-narrow-text").textContent = (res.cheat_attempt_blocked ? "PUSHBACK BLOCKED · NO ANSWER LEAKED\n\n" : "") + res.nudge_text + "\n\n" + res.micro_check_prompt +
          "\n\nGuard: " + (n.guard_actions.length ? n.guard_actions.join(", ") : "passed");
        showTele(n.telemetry);
      } finally { btn.disabled = false; btn.textContent = "Run pushback test"; }
    });

    api("/api/join").then((r) => { if (r.ok) $("join-url").textContent = r.body.join_url; });
    loadSheets();
    setInterval(refresh, 2000);
  }

  window.NudgeAI = { initStudent, initTeacher, initRuntimePill };
})();
