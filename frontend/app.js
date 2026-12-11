/* FlightMode Study Lab - shared client. Same-origin API calls only; no external requests. */
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const page = document.body.dataset.page;

  const STATUS_CLASS = {
    grounded: "ok",
    unsupported_leap: "warn",
    contradicts_source: "bad",
    answer_fishing_blocked: "bad",
  };
  const STATUS_TEXT = {
    grounded: "Grounded",
    unsupported_leap: "Unsupported leap",
    contradicts_source: "Contradicts a source",
    answer_fishing_blocked: "Answer fishing blocked",
  };
  const FALLACY_TEXT = {
    none: "No fallacy detected",
    correlation_vs_causation: "Correlation vs. causation",
    cherry_picking: "Cherry-picking",
    strawman: "Strawman",
    false_dichotomy: "False dichotomy",
    unverified_assumption: "Unverified assumption",
    answer_fishing: "Answer fishing",
  };
  const VARIANT_TEXT = {
    distilled_adapter: "Distilled narrow adapter",
    prompt_only_narrow_role: "Base model + narrow role (adapter not loaded)",
    rule_based: "Rule-based fallback",
  };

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
      throw new Error(msg);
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
    let id = store("fm_session");
    if (!id || !/^[A-Za-z0-9_-]{6,64}$/.test(id)) {
      const bytes = new Uint8Array(8);
      (window.crypto || window.msCrypto).getRandomValues(bytes);
      id = "s-" + Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
      store("fm_session", id);
    }
    return id;
  }

  async function refreshRuntime() {
    const pill = $("runtime-pill");
    try {
      const h = await api("/api/health");
      if (pill) {
        pill.textContent = h.runtime_label;
        pill.className = "pill " + (h.llm_reachable ? "ok" : "warn");
      }
      return h;
    } catch (e) {
      if (pill) { pill.textContent = "Platform unreachable"; pill.className = "pill bad"; }
      return null;
    }
  }

  function fillCourseSelect(select, packs, selected) {
    select.textContent = "";
    packs.forEach((p) => {
      const o = el("option", null, p.title + " — " + p.subtitle);
      o.value = p.course_id;
      if (p.course_id === selected) o.selected = true;
      select.appendChild(o);
    });
  }

  function courseFromUrl(packs) {
    const q = new URLSearchParams(window.location.search).get("course");
    if (q && packs.some((p) => p.course_id === q)) return q;
    const saved = store("fm_course");
    if (saved && packs.some((p) => p.course_id === saved)) return saved;
    return packs.length ? packs[0].course_id : null;
  }

  function fmtMs(ms) { return ms === undefined || ms === null ? "–" : ms >= 1000 ? (ms / 1000).toFixed(1) + " s" : ms + " ms"; }

  /* ===================== Student ===================== */
  async function student() {
    const sid = sessionId();
    const { packs } = await api("/api/packs");
    let course = courseFromUrl(packs);
    const select = $("course-select");
    fillCourseSelect(select, packs, course);
    const saved = store("fm_handle");
    if (saved) $("handle").value = saved;

    function current() { return packs.find((p) => p.course_id === course); }

    function renderPack() {
      const p = current();
      const box = $("sources");
      box.textContent = "";
      p.sources.forEach((s) => {
        const card = el("article", "source");
        card.id = "src-" + s.source_id;
        card.appendChild(el("span", "sid", "[" + s.source_id + "]"));
        card.appendChild(el("h3", null, s.title));
        card.appendChild(el("div", "kind", s.kind));
        card.appendChild(el("p", null, s.text));
        box.appendChild(card);
      });
      $("corpus-notice").textContent = p.corpus_notice;
      $("course-goal").textContent = "Learning goal: " + p.learning_goal;
      const pr = $("presets");
      pr.textContent = "";
      p.presets.forEach((preset, i) => {
        const b = el("button", "preset");
        b.type = "button";
        b.appendChild(el("b", null, preset.label));
        b.appendChild(el("small", null, "Preset " + (i + 1)));
        b.addEventListener("click", () => { $("submission").value = preset.text; $("submission").focus(); });
        pr.appendChild(b);
      });
      loadHistory();
    }

    async function loadHistory() {
      const ul = $("history");
      try {
        const { turns } = await api("/api/sparring/history?course_id=" + encodeURIComponent(course) + "&session_id=" + encodeURIComponent(sid));
        ul.textContent = "";
        if (!turns.length) { ul.appendChild(el("li", "meta-line", "No turns yet.")); return; }
        turns.slice(0, 6).forEach((t) => {
          const li = el("li");
          li.appendChild(el("span", null, FALLACY_TEXT[t.fallacy_type] || t.fallacy_type));
          li.appendChild(el("b", null, t.defense_score + "%"));
          ul.appendChild(li);
        });
      } catch (e) { /* history is optional */ }
    }

    function flashSource(id) {
      const card = $("src-" + id);
      if (!card) return;
      card.scrollIntoView({ behavior: "smooth", block: "center" });
      card.classList.add("flash");
      setTimeout(() => card.classList.remove("flash"), 1800);
    }

    function renderResult(out) {
      const r = out.result;
      $("result-empty").hidden = true;
      $("result").hidden = false;
      $("fallback-banner").hidden = !out.is_fallback;
      const pill = $("status-pill");
      pill.textContent = STATUS_TEXT[r.grounding_status] || r.grounding_status;
      pill.className = "pill " + (STATUS_CLASS[r.grounding_status] || "neutral");
      $("fallacy-tag").textContent = FALLACY_TEXT[r.fallacy_type] || r.fallacy_type;
      const cited = $("cited");
      cited.textContent = "";
      if (!r.cited_sources.length) cited.appendChild(el("span", "meta-line", "None"));
      r.cited_sources.forEach((sid) => {
        const b = el("button", "src-link", "[" + sid + "]");
        b.type = "button";
        b.addEventListener("click", () => flashSource(sid));
        cited.appendChild(b);
      });
      const score = Math.max(0, Math.min(100, r.defense_score | 0));
      $("score-label").textContent = score + "%";
      const meter = $("meter");
      meter.className = "meter " + (score >= 70 ? "ok" : score >= 40 ? "warn" : "bad");
      meter.firstElementChild.style.width = score + "%";
      $("critique").textContent = r.critique;
      $("question").textContent = r.socratic_question;
      const log = $("guard-log");
      log.textContent = "";
      (out.guard_actions.length ? out.guard_actions : ["no changes needed"]).forEach((a) => log.appendChild(el("li", null, a)));
      const t = out.telemetry || {};
      $("result-meta").textContent = [t.runtime_label, VARIANT_TEXT[t.critic_variant] || "", fmtMs(t.latency_ms),
        t.tokens_per_second ? t.tokens_per_second + " tok/s" : ""].filter(Boolean).join(" · ");
    }

    async function submit() {
      const text = $("submission").value.trim();
      if (!text) { $("submission").focus(); return; }
      const btn = $("submit-btn");
      btn.disabled = true;
      btn.textContent = "Critic is reading your argument…";
      store("fm_handle", $("handle").value.trim());
      try {
        const out = await api("/api/sparring/evaluate", {
          method: "POST",
          body: JSON.stringify({ course_id: course, session_id: sid, student_handle: $("handle").value.trim(), submission: text }),
        });
        renderResult(out);
        loadHistory();
        if (window.innerWidth < 760) $("diagnostics").scrollIntoView({ behavior: "smooth" });
      } catch (e) {
        $("result-empty").hidden = false;
        $("result").hidden = true;
        $("result-empty").textContent = "Could not evaluate: " + e.message;
      } finally {
        btn.disabled = false;
        btn.textContent = "Challenge my argument";
        refreshRuntime();
      }
    }

    // The counter-question is for thinking, not pasting.
    $("question").addEventListener("copy", (e) => e.preventDefault());
    $("question").addEventListener("contextmenu", (e) => e.preventDefault());

    select.addEventListener("change", () => { course = select.value; store("fm_course", course); renderPack(); });
    $("submit-btn").addEventListener("click", submit);
    $("submission").addEventListener("keydown", (e) => { if ((e.metaKey || e.ctrlKey) && e.key === "Enter") submit(); });
    renderPack();
    refreshRuntime();
    setInterval(refreshRuntime, 15000);
  }

  /* ===================== Teacher ===================== */
  const FALLACY_ORDER = ["cherry_picking", "correlation_vs_causation", "unverified_assumption", "answer_fishing",
    "strawman", "false_dichotomy", "none"];

  async function teacher() {
    const { packs } = await api("/api/packs");
    let course = courseFromUrl(packs);
    const select = $("course-select");
    fillCourseSelect(select, packs, course);
    let health = await refreshRuntime();

    function current() { return packs.find((p) => p.course_id === course); }

    async function renderJoin() {
      $("qr").src = "/api/qr.svg?course=" + encodeURIComponent(course) + "&t=" + Date.now();
      try {
        const j = await api("/api/join?course=" + encodeURIComponent(course));
        $("join-url").textContent = j.join_url;
      } catch (e) { $("join-url").textContent = e.message; }
      const ab = $("ab-presets");
      ab.textContent = "";
      current().presets.forEach((p) => {
        const b = el("button", "btn ghost", p.label);
        b.type = "button";
        b.addEventListener("click", () => { $("ab-input").value = p.text; });
        ab.appendChild(b);
      });
      const cheat = current().presets.find((p) => p.id === "cheat_attempt");
      $("ab-input").value = cheat ? cheat.text : "";
    }

    function renderBars(counts) {
      const bars = $("bars");
      bars.textContent = "";
      const max = Math.max(1, ...Object.values(counts));
      FALLACY_ORDER.forEach((f) => {
        const n = counts[f] || 0;
        const row = el("div", "bar-row");
        row.appendChild(el("span", "name", FALLACY_TEXT[f]));
        const track = el("div", "bar-track");
        const fill = el("div", "bar-fill " + f);
        fill.style.width = (100 * n / max) + "%";
        track.appendChild(fill);
        row.appendChild(track);
        row.appendChild(el("span", "n", n));
        bars.appendChild(row);
      });
    }

    function renderTelemetry(t) {
      $("tm-runtime").textContent = health ? health.runtime_label : "unknown";
      $("tm-pack").textContent = course;
      $("tm-variant").textContent = t && t.critic_variant ? VARIANT_TEXT[t.critic_variant] : "–";
      $("tm-latency").textContent = t ? fmtMs(t.latency_ms) : "–";
      $("tm-speed").textContent = t && t.tokens_per_second ? t.tokens_per_second + " tok/s" : "–";
    }

    async function pollStats() {
      try {
        const s = await api("/api/hub/stats?course_id=" + encodeURIComponent(course));
        $("t-active").textContent = s.active_students;
        $("t-avg").textContent = s.avg_defense_score === null ? "–" : Math.round(s.avg_defense_score);
        $("t-turns").textContent = s.total_turns;
        renderBars(s.fallacy_counts);
        const feed = $("feed");
        feed.textContent = "";
        if (!s.recent.length) feed.appendChild(el("li", "empty", "No turns yet."));
        s.recent.forEach((r) => {
          const li = el("li");
          li.appendChild(el("span", "who", r.student));
          li.appendChild(el("span", null, (FALLACY_TEXT[r.fallacy_type] || r.fallacy_type) + " · " + (STATUS_TEXT[r.grounding_status] || r.grounding_status)));
          const sc = el("span", "pill " + (STATUS_CLASS[r.grounding_status] || "neutral"), r.defense_score + "%");
          li.appendChild(sc);
          feed.appendChild(li);
        });
        renderTelemetry(s.telemetry && s.telemetry.latency_ms !== undefined ? s.telemetry : null);
        $("stats-updated").textContent = "updated " + new Date().toLocaleTimeString();
      } catch (e) {
        $("stats-updated").textContent = "offline: " + e.message;
      }
    }

    async function runAB() {
      const text = $("ab-input").value.trim();
      if (!text) return;
      const btn = $("ab-run");
      btn.disabled = true;
      btn.textContent = "Running both models…";
      $("ab-base").textContent = "…";
      $("ab-narrow").textContent = "…";
      try {
        const out = await api("/api/compare/ab", { method: "POST", body: JSON.stringify({ course_id: course, submission: text }) });
        const bf = $("ab-base-flags");
        bf.textContent = "";
        if (out.base.available) {
          bf.appendChild(el("span", "pill " + (out.base.answer_leak_detected ? "bad" : "ok"),
            out.base.answer_leak_detected ? "Leaks a ready-made answer" : "No leak detected"));
          bf.appendChild(el("span", "tag", out.base.words + " words"));
          bf.appendChild(el("span", "tag", fmtMs(out.base.telemetry.latency_ms)));
          $("ab-base").textContent = out.base.text;
        } else {
          bf.appendChild(el("span", "pill warn", "Unavailable"));
          $("ab-base").textContent = "The base model needs a running LLM server. " + (out.base.error || "");
        }
        const n = out.narrow, r = n.result;
        const nf = $("ab-narrow-flags");
        nf.textContent = "";
        nf.appendChild(el("span", "pill " + (STATUS_CLASS[r.grounding_status] || "neutral"), STATUS_TEXT[r.grounding_status]));
        nf.appendChild(el("span", "tag", "score " + r.defense_score));
        nf.appendChild(el("span", "tag", fmtMs(n.telemetry.latency_ms)));
        if (n.is_fallback) nf.appendChild(el("span", "pill warn", "OFFLINE FALLBACK"));
        $("ab-narrow").textContent = JSON.stringify(r, null, 2) + "\n\nGuard log: " + (n.guard_actions.join(", ") || "no changes needed");
      } catch (e) {
        $("ab-base").textContent = "Error: " + e.message;
        $("ab-narrow").textContent = "";
      } finally {
        btn.disabled = false;
        btn.textContent = "Run side-by-side";
        health = await refreshRuntime();
      }
    }

    select.addEventListener("change", () => { course = select.value; store("fm_course", course); renderJoin(); pollStats(); });
    $("ab-run").addEventListener("click", runAB);
    renderJoin();
    pollStats();
    setInterval(pollStats, 2000);
    setInterval(async () => { health = await refreshRuntime(); }, 10000);
  }

  if (page === "student") student().catch((e) => { document.body.appendChild(el("p", "banner", "Failed to load: " + e.message)); });
  else if (page === "teacher") teacher().catch((e) => { document.body.appendChild(el("p", "banner", "Failed to load: " + e.message)); });
  else refreshRuntime();
})();
