/* pimlo admin page: main script (header, chat, latest turn, models, workbench tabs).
   Plain browser JavaScript. Server text only ever reaches the DOM through textContent. */
(function () {
  "use strict";

  const NS = "http://www.w3.org/2000/svg";
  const DRAFT_KEY = "pimlo.chatDraft";
  const TAB_KEY = "pimlo.tab";
  const CHAT_MAX = 1000;
  const EVENT_ROWS = 200;
  const TURN_KINDS = ["turn", "turn_start", "turn_discarded", "fast", "handback"];
  const GROUPS = {
    turns: ["turn_start", "turn", "turn_failed", "escalate", "turn_discarded", "fast", "handback"],
    operator: ["operator", "reply", "operator_dropped", "operator_undeliverable"],
    stuck: ["stuck", "notebook_drop"],
    lifecycle: ["start", "resume", "snapshot", "fatal", "command", "command_failed",
      "paused", "resumed_play", "run_switch", "setting", "models_loaded", "models_load_failed"],
  };
  const ROLE_BASE = {
    slow: "Every turn",
    esc: "Stuck twice, or an operator message",
  };
  const PAGES = ["live", "steer", "notebook", "experiment", "runs", "prompts", "events", "progress"];
  const MORE_PAGES = ["runs", "prompts", "events", "progress"];

  // ---------- helpers ----------
  const $ = (id) => document.getElementById(id);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  function report(err) {
    console.error("pimlo admin:", err);
  }

  // Handlers never throw: errors are logged and the page keeps running.
  function on(el, type, fn) {
    el.addEventListener(type, (e) => {
      try {
        const r = fn(e);
        if (r && typeof r.catch === "function") r.catch(report);
      } catch (err) {
        report(err);
      }
    });
  }

  function storeGet(key) {
    try { return localStorage.getItem(key); } catch (e) { return null; }
  }
  function storeSet(key, value) {
    try { localStorage.setItem(key, value); } catch (e) { /* private window: ignore */ }
  }
  function storeDel(key) {
    try { localStorage.removeItem(key); } catch (e) { /* private window: ignore */ }
  }

  function h(tag, cls, text) {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text !== undefined && text !== null) el.textContent = String(text);
    return el;
  }
  function clear(el) {
    while (el.firstChild) el.removeChild(el.firstChild);
    return el;
  }
  function icon(name, size) {
    const svg = document.createElementNS(NS, "svg");
    if (size) {
      svg.setAttribute("width", String(size));
      svg.setAttribute("height", String(size));
    }
    const use = document.createElementNS(NS, "use");
    use.setAttribute("href", "#i-" + name);
    svg.appendChild(use);
    return svg;
  }
  function spinner(size) {
    const svg = document.createElementNS(NS, "svg");
    svg.setAttribute("class", "spin");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "3");
    if (size) {
      svg.setAttribute("width", String(size));
      svg.setAttribute("height", String(size));
    }
    const p = document.createElementNS(NS, "path");
    p.setAttribute("d", "M21 12a9 9 0 1 1-9-9");
    svg.appendChild(p);
    return svg;
  }
  function button(cls, text, fn) {
    const b = h("button", cls, text);
    b.type = "button";
    on(b, "click", fn);
    return b;
  }
  function option(value, label) {
    const o = document.createElement("option");
    o.value = value;
    o.textContent = label;
    return o;
  }
  function emptyBlock(iconName, title, text) {
    const d = h("div", "empty");
    if (iconName) d.appendChild(icon(iconName));
    if (title) d.appendChild(h("b", "", title));
    d.appendChild(h("span", "", text));
    return d;
  }
  // Rebuild an element only when its signature changes (keeps CSS animations alive).
  function paint(el, sig, build) {
    if (el.dataset.sig === sig) return;
    el.dataset.sig = sig;
    build(el);
  }
  function plural(n, one, many) {
    return n + " " + (n === 1 ? one : many);
  }
  function trunc(s, n) {
    s = String(s || "");
    return s.length > n ? s.slice(0, n) + "…" : s;
  }
  function findLast(list, pred) {
    for (let i = list.length - 1; i >= 0; i--) if (pred(list[i])) return list[i];
    return null;
  }

  // ---------- time and model formatting ----------
  const pad = (n) => (n < 10 ? "0" : "") + n;
  function hhmm(t) {
    if (typeof t !== "number") return "";
    const d = new Date(t * 1000);
    return pad(d.getHours()) + ":" + pad(d.getMinutes());
  }
  function hhmmss(t) {
    if (typeof t !== "number") return "";
    const d = new Date(t * 1000);
    return pad(d.getHours()) + ":" + pad(d.getMinutes()) + ":" + pad(d.getSeconds());
  }
  function ago(t) {
    if (typeof t !== "number") return "";
    const s = Math.max(0, Math.round(Date.now() / 1000 - t));
    if (s < 60) return s + " s ago";
    if (s < 3600) return Math.floor(s / 60) + " min ago";
    return Math.floor(s / 3600) + " h ago";
  }
  // A live "N s ago" span; tick() keeps its text fresh from data-ago.
  function agoSpan(t) {
    const s = h("span", "", ago(t));
    s.dataset.ago = String(t);
    return s;
  }
  function uptime(startT) {
    const m = Math.max(0, Math.floor((Date.now() / 1000 - startT) / 60));
    return m < 60 ? "up " + m + "m" : "up " + Math.floor(m / 60) + "h " + (m % 60) + "m";
  }
  function dayKey(t) {
    const d = new Date(t * 1000);
    return d.getFullYear() + "-" + d.getMonth() + "-" + d.getDate();
  }
  function dayLabel(t) {
    const now = new Date();
    if (dayKey(t) === dayKey(now.getTime() / 1000)) return "Today";
    const y = new Date(now);
    y.setDate(y.getDate() - 1);
    if (dayKey(t) === dayKey(y.getTime() / 1000)) return "Yesterday";
    return new Date(t * 1000).toLocaleDateString();
  }
  // "ternary-bonsai-2-9b" -> "9B", "qwen/qwen3.6-35b-a3b" -> "35B", otherwise the last path segment.
  function shortModel(id) {
    if (!id) return "";
    const m = /(\d+(?:\.\d+)?)b\b/i.exec(String(id));
    if (m) return (m[1] + "b").toUpperCase();
    return String(id).split("/").pop().slice(0, 18);
  }

  // ---------- network ----------
  function httpError(status) {
    const e = new Error("HTTP " + status);
    e.status = status;
    return e;
  }
  async function api(path) {
    const r = await fetch(path, { cache: "no-store" });
    if (!r.ok) throw httpError(r.status);
    return r.json();
  }
  async function fetchText(path) {
    const r = await fetch(path, { cache: "no-store" });
    if (!r.ok) throw httpError(r.status);
    return r.text();
  }
  // Never throws: { ok, data, error }. error is the body's "error", else "HTTP <status>",
  // else "service unreachable".
  async function post(path, body) {
    let r;
    try {
      r = await fetch(path, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body || {}),
      });
    } catch (e) {
      return { ok: false, data: null, error: "service unreachable" };
    }
    let data = null;
    try { data = await r.json(); } catch (e) { data = null; }
    if (r.ok) return { ok: true, data, error: null };
    const error = data && data.error ? String(data.error) : "HTTP " + r.status;
    return { ok: false, data, error };
  }
  async function command(name, args, label) {
    const res = await post("/command", { name, args: args || {} });
    if (!res.ok) toast((label || name) + " failed: " + res.error, "err");
    return res;
  }

  // ---------- toasts ----------
  function toast(text, kind, retry) {
    const box = $("toasts");
    if (!box) return;
    const err = kind === "err";
    const el = h("div", err ? "toast err" : "toast");
    el.appendChild(icon(err ? "warn" : "check"));
    el.appendChild(h("span", "", text));
    if (retry) {
      const b = button("btn ghost sm", "Retry", () => { el.remove(); retry(); });
      b.style.marginLeft = "auto";
      el.appendChild(b);
    }
    box.appendChild(el);
    setTimeout(() => el.remove(), err ? 7000 : 4000);
  }

  // ---------- polling plumbing ----------
  // A poll is skipped while the previous one of its kind is still running, and while the
  // page is hidden. A forced run ignores the hidden check and queues one re-run if busy.
  const busy = {};
  const again = {};
  async function run(name, force) {
    if (busy[name]) {
      if (force) again[name] = true;
      return;
    }
    if (document.hidden && !force) return;
    busy[name] = true;
    try {
      await jobs[name]();
    } catch (e) {
      report(e);
    } finally {
      busy[name] = false;
    }
    if (again[name]) {
      again[name] = false;
      run(name, true);
    }
  }

  // ---------- header ----------
  let status = null;
  let latestStart = null; // newest turn_start event, for the model name in the header

  async function pollStatus() {
    const gen = settingGen; // a reply to a request sent before a save must not undo it
    let st;
    try {
      st = await api("/status");
    } catch (e) {
      paint($("pill-state"), "offline", (el) => {
        el.className = "pill off";
        el.textContent = "Offline";
      });
      return;
    }
    status = st;
    renderHeader();
    syncModelCurrent(st);
    renderBudget(st);
    syncSettings(st, gen);
    renderChat(false); // the typing indicator depends on the status
  }

  function renderHeader() {
    const st = status;
    if (!st) return;
    const run = st.run || {};
    $("run-name").textContent = run.name || "—";
    $("run-game").textContent = run.game || "";
    const xrun = $("x-run");
    if (xrun) xrun.textContent = run.name || "this run";

    const paused = !!st.paused;
    const turns = progressTurns();
    paint($("pill-state"), paused ? "paused" : "live|" + (turns === null ? "" : turns), (el) => {
      clear(el);
      if (paused) {
        el.className = "pill warn";
        el.append(icon("pause", 11), document.createTextNode("Paused"));
      } else {
        el.className = "pill live";
        el.append(h("span", "dot"), document.createTextNode("Playing"));
        if (turns !== null) el.append(h("span", "sub only-desk", " · turn " + num(turns)));
      }
    });
    paint($("btn-pause"), paused ? "resume" : "pause", (el) => {
      el.className = "btn" + (paused ? " primary" : "");
      clear(el);
      el.append(icon(paused ? "play" : "pause"), h("span", "lbl", paused ? "Resume" : "Pause"));
    });
    $("btn-turn").disabled = paused;
    $("menu-turn").disabled = paused;

    const turn = $("pill-turn");
    if (turn) {
      turn.hidden = !st.turn_in_flight;
      if (st.turn_in_flight) {
        const role = latestStart && latestStart.escalated === true ? "esc" : "slow";
        const short = latestStart ? shortModel(latestStart.model) : "";
        paint(turn, role + "|" + short, (el) => {
          el.className = "pill think";
          clear(el);
          el.append(spinner(11));
          if (short) el.appendChild(h("span", "mtag " + role, short));
          el.appendChild(h("span", "ftxt", latestStart
            ? " thinking · " + elapsed(latestStart.t) + " s" : " thinking"));
        });
      }
    }

    const fails = Number(st.fails) || 0;
    const fe = $("pill-fails");
    fe.hidden = fails <= 0;
    fe.className = "pill warn";
    fe.textContent = plural(fails, "failed turn", "failed turns");

    const alive = !!st.stream_alive;
    const wanted = st.stream_on !== false;
    paint($("pill-stream"), alive ? "on" : wanted ? "off" : "offair", (el) => {
      clear(el);
      if (alive) {
        el.className = "pill";
        el.append(icon("cast", 13), document.createTextNode("On air"));
      } else {
        el.className = "pill off";
        el.textContent = wanted ? "Stream off" : "Off air";
      }
    });
    const live = $("menu-live");
    live.firstChild.textContent = wanted ? "Go off air" : "Go live";
    live.lastChild.textContent = wanted ? "Stops the Twitch stream; pimlo keeps playing" : "Starts streaming to Twitch";

    const up = $("pill-uptime");
    up.className = "pill off";
    // uptime() already starts with "up", so the pill reads "service up 1h 56m".
    up.textContent = typeof st.started_t === "number" ? "service " + uptime(st.started_t) : "";
  }

  function elapsed(t) {
    return Math.max(0, Math.round(Date.now() / 1000 - t));
  }
  // True for the escalation model; false while models are unknown (both names empty).
  function isEsc(model) {
    return !!model && model === modelState.current.esc && model !== modelState.current.slow;
  }

  function setMenu(open) {
    $("menu").hidden = !open;
    $("btn-menu").setAttribute("aria-expanded", String(open));
  }

  async function turnNow() {
    const res = await command("turn_now", {}, "Take a turn now");
    if (res.ok) toast("Turn requested — runs after the current one");
  }

  // ---------- chat ----------
  let chatItems = [];
  let chatLocals = []; // { text, state: "sending" | "failed", error }
  let chatSig = null;
  let chatCount = -1; // server items at the last render; -1 = not rendered yet

  async function pollChat() {
    let items;
    try {
      items = await api("/chat?n=100");
    } catch (e) {
      return;
    }
    chatItems = Array.isArray(items) ? items : [];
    renderChat(false);
  }

  function isAtBottom(el) {
    return el.scrollTop + el.clientHeight >= el.scrollHeight - 40;
  }
  function showNewer() {
    $("chat-newer").hidden = false;
  }
  function hideNewer() {
    $("chat-newer").hidden = true;
  }

  function stEl(cls, node, text) {
    const s = h("span", cls);
    if (node) s.appendChild(node);
    s.appendChild(document.createTextNode(text));
    return s;
  }

  function opMsg(it) {
    const cls = "m op" + (it.state === "pending" ? " pending" : "") +
      (it.state === "gave_up" ? " gaveup" : "");
    const el = h("div", cls);
    el.appendChild(h("div", "b", it.text));
    const who = h("div", "who");
    who.appendChild(document.createTextNode(hhmm(it.t) + " "));
    if (it.state === "delivered") {
      who.appendChild(stEl("st delivered", icon("check2"), "Delivered"));
    } else if (it.state === "pending") {
      who.appendChild(stEl("st queued", icon("clock"), "Queued · next turn"));
    } else if (it.state === "gave_up") {
      who.appendChild(stEl("st failed", null, "Gave up after 3 failed turns"));
    }
    el.appendChild(who);
    return el;
  }

  function piMsg(it) {
    const el = h("div", "m pi");
    const who = h("div", "who");
    who.appendChild(h("b", "", "pimlo"));
    who.appendChild(document.createTextNode(" " + hhmm(it.t)));
    el.appendChild(who);
    el.appendChild(h("div", "b", it.text));
    return el;
  }

  function localMsg(l) {
    if (l.state === "failed") {
      const el = h("div", "m op failed");
      el.appendChild(h("div", "b", l.text));
      const who = h("div", "who");
      who.appendChild(stEl("st failed", icon("warn"), "Not sent — " + l.error));
      who.appendChild(button("btn ghost sm", "Retry", () => sendLocal(l)));
      el.appendChild(who);
      return el;
    }
    const el = h("div", "m op sending");
    el.appendChild(h("div", "b", l.text));
    const who = h("div", "who");
    who.appendChild(stEl("st sending", spinner(12), "Sending…"));
    el.appendChild(who);
    return el;
  }

  function typingEl() {
    const d = h("div", "typing");
    const dots = h("span", "dots");
    for (let i = 0; i < 3; i++) dots.appendChild(document.createElement("i"));
    d.appendChild(dots);
    d.appendChild(document.createTextNode("pimlo is reading your message…"));
    return d;
  }

  // Re-renders only when the data changed, so the scroll position does not jump.
  function renderChat(sendNow) {
    const box = $("chat-msgs");
    const st = status || {};
    // Drop a "sent" bubble once the server list echoes it (5 s clock-skew allowance), or after 10 s.
    const nowS = Date.now() / 1000;
    chatLocals = chatLocals.filter((l) => l.state !== "sent" || (nowS - l.sentAt <= 10 &&
      !chatItems.some((it) => it.from === "operator" && it.text === l.text && it.t >= l.sentAt - 5)));
    const pending = chatItems.filter((i) => i.state === "pending").length;
    const queued = $("chat-queued");
    queued.hidden = pending === 0;
    queued.textContent = pending + " queued";
    const tabQueued = $("tab-queued");
    if (tabQueued) {
      tabQueued.hidden = pending === 0;
      tabQueued.textContent = String(pending);
    }
    const typing = !!st.turn_in_flight && pending > (st.operator_pending || 0);

    const sig = JSON.stringify([chatItems, chatLocals, typing]);
    if (sig === chatSig) return;
    chatSig = sig;

    const atBottom = isAtBottom(box);
    const top = box.scrollTop;
    const first = chatCount < 0;
    clear(box);

    if (!chatItems.length && !chatLocals.length) {
      box.appendChild(emptyBlock("chat", "No messages yet",
        "What you write reaches pimlo on its next turn, and is shown on stream."));
    }
    let lastDay = "";
    for (const it of chatItems) {
      const k = dayKey(it.t);
      if (k !== lastDay) {
        box.appendChild(h("div", "day", dayLabel(it.t)));
        lastDay = k;
      }
      box.appendChild(it.from === "operator" ? opMsg(it) : piMsg(it));
    }
    if (chatLocals.length) {
      if (lastDay !== dayKey(Date.now() / 1000)) box.appendChild(h("div", "day", "Today"));
      for (const l of chatLocals) box.appendChild(localMsg(l));
    }
    if (typing) box.appendChild(typingEl());

    if (sendNow || atBottom || first) {
      box.scrollTop = box.scrollHeight;
      hideNewer();
    } else {
      box.scrollTop = top;
      if (chatItems.length > chatCount) showNewer();
    }
    chatCount = chatItems.length;
  }

  async function sendLocal(local) {
    local.state = "sending";
    local.error = "";
    renderChat(true);
    const res = await post("/command", { name: "say", args: { text: local.text } });
    if (res.ok) {
      // Keep the bubble until renderChat sees the server echo (or the 10 s cap).
      local.state = "sent";
      local.sentAt = Date.now() / 1000;
      if (!$("chat-input").value) storeDel(DRAFT_KEY);
      renderChat(false);
      run("chat", true);
    } else {
      local.state = "failed";
      local.error = res.error;
      renderChat(false);
    }
  }

  async function sendChat() {
    const input = $("chat-input");
    const text = input.value.trim();
    if (!text) return;
    const local = { text, state: "sending", error: "" };
    chatLocals.push(local);
    input.value = "";
    sizeComposer();
    await sendLocal(local);
  }

  function sizeComposer() {
    const ta = $("chat-input");
    ta.style.height = "auto";
    ta.style.height = Math.min(ta.scrollHeight, 140) + "px";
    const len = ta.value.length;
    const count = $("chat-count");
    count.textContent = len + " / " + CHAT_MAX;
    count.style.color = len > 900 ? "var(--amber)" : "";
    $("chat-send").disabled = !ta.value.trim();
  }

  // ---------- latest turn (from /events) ----------
  let events = [];
  let evText = null;
  let evFilter = "all";
  let evSig = null;
  let turnSig = null;
  let flight = null; // { t, model, operator } while a turn is running

  async function pollEvents() {
    let text;
    try {
      text = await fetchText("/events?n=200");
    } catch (e) {
      return;
    }
    if (text === evText) return;
    let list;
    try { list = JSON.parse(text); } catch (e) { return; }
    if (!Array.isArray(list)) return;
    evText = text;
    events = list.slice().sort((a, b) => (a.t || 0) - (b.t || 0));
    renderTurn();
    renderEvents(false);
  }

  function renderTurn() {
    const turn = findLast(events, (e) => e.kind === "turn");
    const start = findLast(events, (e) => e.kind === "turn_start");
    const fail = findLast(events, (e) => e.kind === "turn_failed");
    const opEsc = findLast(events, (e) => e.kind === "escalate" && e.reason === "operator");
    latestStart = start;
    const settled = Math.max(turn ? turn.t : -Infinity, fail ? fail.t : -Infinity);
    const inFlight = !!start && start.t > settled;
    const operator = inFlight && !!opEsc && opEsc.t > start.t;
    flight = inFlight ? { t: start.t, model: start.model || "", operator } : null;

    const fl = $("turn-flight");
    if (fl) {
      fl.hidden = !inFlight;
      if (inFlight) {
        const role = isEsc(flight.model) ? "esc" : "slow";
        const short = shortModel(flight.model);
        paint(fl, [role, short, flight.operator].join("|"), (el) => {
          el.className = "pill think";
          clear(el);
          el.append(spinner(11), document.createTextNode("Next turn · "));
          if (short) el.appendChild(h("span", "mtag " + role, short));
          el.appendChild(h("span", "ftxt"));
        });
      }
    }
    updateFlight();

    const age = $("turn-age");
    const model = $("turn-model");
    const lat = $("turn-latency");
    if (turn) {
      age.dataset.ago = String(turn.t);
      age.textContent = ago(turn.t);
      model.hidden = !turn.model;
      model.textContent = turn.model || "";
      model.className = "mtag " + (isEsc(turn.model) ? "esc" : "slow");
      const hasLat = typeof turn.latency_s === "number";
      lat.hidden = !hasLat;
      lat.textContent = hasLat ? turn.latency_s.toFixed(1) + " s" : "";
    } else {
      delete age.dataset.ago;
      age.textContent = "";
      model.hidden = true;
      lat.hidden = true;
    }
    renderTurnCount();

    const sig = JSON.stringify([turn || null, fail || null, inFlight]);
    if (sig !== turnSig) {
      turnSig = sig;
      buildTurnBody(turn, fail, inFlight);
    }
    renderTrail();
    renderHeader();
  }

  function renderTurnCount() {
    const el = $("turn-count");
    if (!el) return;
    const n = progressTurns();
    el.textContent = n === null ? "" : num(n);
  }

  // Refreshes the seconds in the Turns card and the header pill, once per tick.
  function updateFlight() {
    if (flight) {
      const fl = $("turn-flight");
      const ftxt = fl ? fl.querySelector(".ftxt") : null;
      if (ftxt) {
        ftxt.textContent = " " + elapsed(flight.t) + " s" + (flight.operator ? " · operator" : "");
      }
    }
    const pill = $("pill-turn");
    const pt = pill ? pill.querySelector(".ftxt") : null;
    if (pt && status && status.turn_in_flight && latestStart) {
      pt.textContent = " thinking · " + elapsed(latestStart.t) + " s";
    }
  }

  // ---------- trail: recent turns in the Turns card ----------
  const TRAIL_TURNS = 9;
  let trailSig = null;

  function stuckReason(reason) {
    if (reason === "repeat") return "6 identical presses in a row";
    if (reason === "unchanged") return "20 presses without a new screen or a named-byte change";
    if (reason === "goal") return "200 turns under one goal";
    return String(reason || "");
  }

  // One trail row for an event, or null when the kind is not shown in the trail.
  function trailRow(e) {
    switch (e.kind) {
      case "turn": {
        const li = h("li");
        li.appendChild(h("span", "tm", hhmmss(e.t)));
        li.appendChild(h("span", "mtag " + (isEsc(e.model) ? "esc" : "slow"), shortModel(e.model)));
        const keys = h("span", "keys");
        const buttons = Array.isArray(e.buttons) ? e.buttons : [];
        for (const b of buttons.slice(0, 4)) {
          const label = String(b);
          keys.appendChild(h("span", label.startsWith("wait") ? "x" : "kbd", label));
        }
        if (buttons.length > 4) keys.appendChild(h("span", "x", "+" + (buttons.length - 4)));
        li.appendChild(keys);
        const th = h("span", "th", trunc(e.thought || "", 140));
        th.title = e.thought || "";
        li.appendChild(th);
        li.appendChild(h("span", "lat", typeof e.latency_s === "number" ? e.latency_s.toFixed(1) + " s" : ""));
        return li;
      }
      case "stuck": {
        const li = h("li", "mark stuck");
        li.appendChild(icon("stuck", 14));
        li.appendChild(h("span", "", "Stuck · " + stuckReason(e.reason)));
        return li;
      }
      case "escalate": {
        const li = h("li", "mark esc");
        li.appendChild(icon("up", 14));
        const reason = e.reason === "operator" ? "operator message" : "stuck twice in a row";
        li.appendChild(h("span", "", "Escalated to " + shortModel(e.model || modelState.current.esc) +
          " · " + reason));
        return li;
      }
      case "turn_failed": {
        const li = h("li", "mark fail");
        li.appendChild(icon("warn", 14));
        li.appendChild(h("span", "", "Turn failed · " + trunc(e.error, 120)));
        return li;
      }
      case "operator":
      case "reply": {
        const li = h("li", "mark op");
        li.appendChild(icon("chat", 14));
        const who = e.kind === "operator" ? "Operator: " : "pimlo replied: ";
        li.appendChild(h("span", "", who + trunc(e.text, 120)));
        return li;
      }
      default:
        return null;
    }
  }

  function renderTrail() {
    const list = $("trail");
    const foot = $("trail-foot");
    if (!list || !foot) return;
    const t = progTotals();
    const sig = [evText, modelState.current.esc, modelState.current.slow, t.escalations, t.stuck].join("\n");
    if (sig === trailSig) return;
    trailSig = sig;

    const rows = [];
    let turns = 0;
    for (let i = events.length - 1; i >= 0 && turns < TRAIL_TURNS; i--) {
      const row = trailRow(events[i]);
      if (!row) continue;
      rows.push(row);
      if (events[i].kind === "turn") turns++;
    }
    clear(list);
    if (!rows.length) list.appendChild(h("li", "trail-empty muted", "No turns yet"));
    for (const row of rows) list.appendChild(row);

    foot.textContent = typeof t.escalations === "number" && typeof t.stuck === "number"
      ? "Newest first · " + num(t.escalations) + " escalated · " + num(t.stuck) + " stuck so far"
      : "Newest first";
  }

  function buildTurnBody(turn, fail, inFlight) {
    const body = clear($("turn-body"));
    if (!turn) {
      body.appendChild(emptyBlock("eye", "No turn yet", "pimlo's first turn shows up here."));
      return;
    }
    if (fail && fail.t > turn.t && !inFlight) {
      const err = h("div", "err");
      err.appendChild(icon("warn"));
      err.appendChild(document.createTextNode("Last turn failed: " + (fail.error || "")));
      body.appendChild(err);
    }
    body.appendChild(h("p", "thought", "“" + (turn.thought || "") + "”"));

    const dl = h("dl", "kv");
    dl.appendChild(h("dt", "", "Pressed"));
    const pressed = h("dd", "presses");
    const buttons = Array.isArray(turn.buttons) ? turn.buttons : [];
    if (!buttons.length) pressed.appendChild(h("span", "muted", "nothing"));
    buttons.forEach((b, i) => {
      if (i) pressed.appendChild(h("span", "arrow", "→"));
      pressed.appendChild(h("span", "kbd", b));
    });
    dl.appendChild(pressed);

    dl.appendChild(h("dt", "", "Expects"));
    dl.appendChild(h("dd", "", turn.expect || ""));
    dl.appendChild(h("dt", "", "Goal"));
    const goal = h("dd", "");
    if (turn.goal) goal.textContent = turn.goal;
    else goal.appendChild(h("span", "muted", "(none)"));
    dl.appendChild(goal);
    const ops = Array.isArray(turn.notebook_ops) ? turn.notebook_ops : [];
    if (ops.length) {
      dl.appendChild(h("dt", "", "Notebook"));
      dl.appendChild(h("dd", "mono", ops.join(" · ")));
    }
    body.appendChild(dl);

    const problems = Array.isArray(turn.problems) ? turn.problems : [];
    if (problems.length) {
      const box = h("div", "problems");
      for (const p of problems) {
        const el = h("div", "problem");
        el.appendChild(icon("warn"));
        el.appendChild(h("span", "", p));
        box.appendChild(el);
      }
      body.appendChild(box);
    }
  }

  // ---------- events tab ----------
  function eventClass(kind) {
    if (TURN_KINDS.includes(kind)) return "turn";
    if (kind === "fatal" || kind === "operator_dropped" || kind === "operator_undeliverable" ||
        /_failed$/.test(kind)) return "fail";
    if (kind === "operator" || kind === "escalate") return "op";
    if (kind === "reply") return "reply";
    if (kind === "stuck" || kind === "notebook_drop") return "stuck";
    return "life";
  }

  function inFilter(e, f) {
    if (f === "all") return true;
    if (f === "problems") {
      return /_failed$/.test(e.kind) || e.kind === "fatal" || e.kind === "operator_dropped" ||
        e.kind === "operator_undeliverable" ||
        (e.kind === "turn" && Array.isArray(e.problems) && e.problems.length > 0);
    }
    return (GROUPS[f] || []).includes(e.kind);
  }

  function eventRow(e) {
    const row = h("div", "ev");
    row.appendChild(h("span", "tm", hhmmss(e.t)));
    row.appendChild(h("span", "k " + eventClass(e.kind), e.kind));
    const sum = h("span", "sum");
    switch (e.kind) {
      case "turn": {
        const buttons = Array.isArray(e.buttons) ? e.buttons.join(", ") : "";
        sum.textContent = buttons + " — “" + trunc(e.thought || "", 140) + "”";
        const latency = typeof e.latency_s === "number" ? e.latency_s.toFixed(1) + " s" : "";
        const ttft = typeof e.ttft_s === "number" ? "first token " + e.ttft_s.toFixed(1) + " s" : "";
        const meta = [shortModel(e.model), latency, ttft].filter(Boolean).join(" · ");
        if (meta) sum.appendChild(h("span", "muted", " " + meta));
        break;
      }
      case "turn_start":
        sum.className = "sum muted";
        sum.textContent = e.model || "";
        break;
      case "turn_failed":
        sum.textContent = (e.error || "") +
          (e.retry_in_s ? " · retry in " + e.retry_in_s + " s" : "");
        break;
      case "operator":
      case "reply":
      case "operator_dropped":
      case "operator_undeliverable":
        sum.textContent = e.text || "";
        break;
      case "escalate":
        sum.textContent = [e.reason ? "reason: " + e.reason : "", e.model || ""].filter(Boolean).join(" · ");
        break;
      case "notebook_drop":
        sum.textContent = "dropped " + (Array.isArray(e.ids) ? e.ids.join(", ") : "");
        break;
      case "models_loaded": {
        const models = Array.isArray(e.models) ? e.models : [];
        const loaded = Array.isArray(e.loaded) ? e.loaded : [];
        const unloaded = Array.isArray(e.unloaded) ? e.unloaded : [];
        let text = models.length
          ? models.map((m) => m.model + " (" + (m.context_length ?? "?") + ")").join(", ")
          : "none loaded";
        if (loaded.length) text += " · loaded " + loaded.join(", ");
        if (unloaded.length) text += " · unloaded " + unloaded.join(", ");
        sum.textContent = text;
        break;
      }
      case "models_load_failed":
        sum.textContent = (e.model ? e.model + ": " : "") + (e.error || "");
        break;
      default: {
        const rest = Object.assign({}, e);
        delete rest.t;
        delete rest.kind;
        sum.className = "sum muted";
        sum.textContent = Object.keys(rest).length ? trunc(JSON.stringify(rest), 200) : "";
      }
    }
    row.appendChild(sum);
    return row;
  }

  function renderEvents(force) {
    const sig = evFilter + "\n" + evText;
    if (!force && sig === evSig) return;
    evSig = sig;
    const list = clear($("ev-list"));
    if (!events.length) {
      list.appendChild(emptyBlock(null, null, "No events yet"));
      return;
    }
    const rows = events.filter((e) => inFilter(e, evFilter)).reverse();
    if (!rows.length) {
      list.appendChild(emptyBlock(null, null, "Nothing in this group yet"));
      return;
    }
    for (const e of rows.slice(0, EVENT_ROWS)) list.appendChild(eventRow(e));
  }

  // ---------- models ----------
  const modelState = { current: { slow: "", esc: "" }, notes: new Map(), unreachable: false, loaded: false, count: 0, groups: 0 };

  // The line under a model select that shows the selected model's note (price, status).
  function modelNoteEl(role) {
    const sel = $("model-" + role);
    let el = document.getElementById("model-" + role + "-note");
    if (!el) {
      el = h("div", "muted model-note", "");
      el.id = "model-" + role + "-note";
      el.style.fontSize = "12.5px";
      sel.insertAdjacentElement("afterend", el);
    }
    return el;
  }

  function fillModelSelect(role, entries, current, keep) {
    const sel = clear($("model-" + role));
    const groups = new Map(); // group name -> its optgroup, in first-appearance order
    for (const e of entries) {
      if (!groups.has(e.group)) {
        const og = document.createElement("optgroup");
        og.label = e.group;
        groups.set(e.group, og);
        sel.appendChild(og);
      }
      const o = option(e.id, e.name);
      if (e.note) o.title = e.note; // desktop hover; the note also shows under the select
      groups.get(e.group).appendChild(o);
    }
    const ids = entries.map(e => e.id);
    if (current && !ids.includes(current)) {
      sel.appendChild(option(current, current + " (not listed)"));
    }
    sel.value = keep || current || "";
    if (sel.selectedIndex < 0 && sel.options.length) sel.selectedIndex = 0;
  }

  async function loadModels(mode) {
    const btn = $("models-refresh");
    const svg = btn.querySelector("svg");
    if (mode === "refresh") {
      btn.disabled = true;
      if (svg) svg.classList.add("spin");
    }
    try {
      const [mr, sr] = await Promise.allSettled([api("/models"), api("/status")]);
      const entries = mr.status === "fulfilled" && Array.isArray(mr.value)
        ? mr.value.filter(e => e && typeof e.id === "string") : [];
      const ids = entries.map(e => e.id);
      modelState.notes = new Map(entries.map(e => [e.id, e.note || ""]));
      const old = modelState.current;
      if (sr.status === "fulfilled") {
        modelState.current = {
          slow: sr.value.slow_model || "",
          esc: sr.value.escalation_model || "",
        };
      }
      for (const role of ["slow", "esc"]) {
        // Keep the user's unsaved pick if it is still listed; otherwise show the model in use.
        const pick = $("model-" + role).value;
        const keep = pick && pick !== old[role] && ids.includes(pick) ? pick : null;
        fillModelSelect(role, entries, modelState.current[role], keep);
      }
      modelState.unreachable = ids.length === 0;
      modelState.loaded = true;
      modelState.count = ids.length;
      modelState.groups = new Set(entries.map(e => e.group)).size;
      if (mode === "refresh") {
        if (modelState.unreachable) {
          toast("Couldn't list models. The current ones keep running.", "err");
        } else {
          toast("Found " + plural(ids.length, "model", "models"), "ok");
        }
      }
      updateModels();
      run("loaded", true);
    } finally {
      if (mode === "refresh") {
        btn.disabled = false;
        if (svg) svg.classList.remove("spin");
      }
    }
  }

  function updateModels() {
    const unreachable = modelState.unreachable;
    let changed = false;
    for (const role of ["slow", "esc"]) {
      const sel = $("model-" + role);
      const cur = modelState.current[role];
      const same = sel.value === cur;
      if (!same) changed = true;
      sel.disabled = unreachable;
      const badge = $("model-" + role + "-badge");
      badge.hidden = !modelState.loaded;
      badge.className = "badge " + (same ? "teal" : "amber");
      badge.textContent = same ? "in use" : "changed";
      $("model-" + role + "-why").textContent = ROLE_BASE[role] + (same ? "" : " · now " + cur);
      const note = modelState.notes.get(sel.value) || "";
      const el = modelNoteEl(role);
      el.textContent = note;
      el.hidden = !note;
    }
    const dirtyNote = $("models-dirty");
    if (dirtyNote) dirtyNote.textContent = changed ? "Unsaved change" : "No unsaved change";
    $("models-revert").disabled = !changed || unreachable;
    $("models-apply").disabled = !changed || unreachable;
    $("models-error").hidden = !unreachable;
    if (unreachable) $("models-error-text").textContent = "Couldn't list models. The current ones keep running.";
    const meta = $("models-meta");
    meta.textContent = unreachable ? "Unreachable" :
      plural(modelState.groups, "provider", "providers") + " · " + plural(modelState.count, "model", "models");
    meta.style.color = unreachable ? "var(--red)" : "";
  }

  // ---------- remote spend ----------
  let budgetDirty = false; // the user typed in the cap box and has not saved yet
  let budgetSaving = false;
  let budgetCapNow = null; // the cap the server last reported

  function usd(n) {
    if (typeof n !== "number" || !Number.isFinite(n)) return "—";
    if (n > 0 && n < 0.01) return "<$0.01";
    return "$" + n.toFixed(2);
  }

  // The typed cap, or null when the box is empty or not a valid cap.
  function budgetValue() {
    const v = $("budget-cap").value.trim();
    const n = Number(v);
    return v !== "" && Number.isFinite(n) && n >= 0 && n <= 10000 ? n : null;
  }

  function syncBudgetSave() {
    const n = budgetValue();
    $("budget-save").disabled = budgetSaving || n === null || n === budgetCapNow;
  }

  function renderBudget(st) {
    const box = $("budget");
    if (!st || !st.spend) {
      box.hidden = true;
      return;
    }
    box.hidden = false;
    const sp = st.spend;
    const cap = sp.cap_usd;
    budgetCapNow = typeof cap === "number" ? cap : null;
    $("budget-day").textContent = sp.day + " UTC";
    const today = $("budget-today");
    today.textContent = usd(sp.today_usd) + " of " + usd(cap);
    today.classList.toggle("over", typeof cap === "number" && sp.today_usd >= cap);
    $("budget-run").textContent = usd(sp.run_usd);
    const input = $("budget-cap");
    if (!budgetDirty && document.activeElement !== input) {
      input.value = budgetCapNow === null ? "" : String(budgetCapNow);
    }
    syncBudgetSave();
  }

  async function saveBudget() {
    if ($("budget-save").disabled) return;
    const n = budgetValue();
    if (n === null) return;
    budgetSaving = true;
    syncBudgetSave();
    const r = await post("/budget", { cap_usd: n });
    budgetSaving = false;
    if (r.ok) {
      budgetDirty = false;
      toast("Daily cap set to " + usd(r.data.spend.cap_usd), "ok");
      renderBudget({ spend: r.data.spend });
    } else {
      toast("Couldn't save the cap: " + r.error, "err");
      syncBudgetSave();
    }
  }

  // The bot applies a Models change on its next tick, so /status can lag a successful Apply.
  // Update the "in use" values from the poll; never touch the selects here (keeps unsaved picks).
  function syncModelCurrent(st) {
    let changed = false;
    for (const [role, key] of [["slow", "slow_model"], ["esc", "escalation_model"]]) {
      const cur = st[key];
      if (typeof cur !== "string" || cur === modelState.current[role]) continue;
      modelState.current[role] = cur;
      changed = true;
      const sel = $("model-" + role);
      if (cur && !Array.from(sel.options).some((o) => o.value === cur)) {
        sel.appendChild(option(cur, cur + " (not listed)"));
      }
    }
    if (changed) {
      updateModels();
      if (loadedState) renderLoaded(loadedState); // the badges show which model is current
    }
  }

  // ---------- loaded models on the server (GET /models/loaded) ----------
  let loadedState = null; // last /models/loaded reply, kept so the badges can be re-drawn

  function renderLoaded(state) {
    const box = $("models-loaded");
    if (!box) return;
    clear(box);
    const loaded = Array.isArray(state.loaded) ? state.loaded : [];
    const head = h("div", "hd");
    head.appendChild(h("span", "", "Loaded in LM Studio"));
    head.appendChild(h("span", "", plural(loaded.length, "instance", "instances")));
    box.appendChild(head);
    if (state.error) {
      const err = h("div", "last", "LM Studio: " + state.error);
      err.style.color = "var(--red)";
      box.appendChild(err);
    }
    if (!loaded.length) box.appendChild(h("div", "last", "No models loaded"));
    const cur = modelState.current;
    for (const x of loaded) {
      const row = h("div", "row");
      const id = h("span", "id", x.model || "");
      id.title = x.model || "";
      row.appendChild(id);
      const right = h("span", "");
      right.appendChild(h("span", "ctx", "ctx " + (typeof x.context_length === "number"
        ? x.context_length.toLocaleString() : "?")));
      if (x.status === "loading") {
        right.appendChild(document.createTextNode(" "));
        right.appendChild(h("span", "badge amber", "loading"));
      } else if (x.model && x.model === cur.slow) {
        right.appendChild(document.createTextNode(" "));
        right.appendChild(h("span", "badge teal", "slow"));
      } else if (x.model && x.model === cur.esc) {
        right.appendChild(document.createTextNode(" "));
        right.appendChild(h("span", "badge amber", "escalation"));
      } else {
        right.appendChild(document.createTextNode(" "));
        right.appendChild(h("span", "badge", "loaded"));
      }
      if (x.by_pimlo) {
        right.appendChild(document.createTextNode(" "));
        right.appendChild(h("span", "badge", "by pimlo"));
      }
      row.appendChild(right);
      box.appendChild(row);
    }
    const last = state.last;
    if (last) {
      let text;
      if (!last.ok) text = "Last change: " + last.action + " of " + last.model + " failed: " + trunc(last.error, 160);
      else if (last.action === "load") {
        text = "Last change: loaded " + last.model + (typeof last.seconds === "number" ? " in " + last.seconds.toFixed(1) + " s" : "");
      } else text = "Last change: unloaded " + last.instance_id;
      box.appendChild(h("div", "last", text + " · " + ago(last.t)));
    }
    box.appendChild(h("div", "last", state.unload_unknown
      ? "pimlo unloads any model no role uses."
      : "pimlo unloads only the models it loaded itself."));
  }

  async function pollLoaded() {
    const state = await api("/models/loaded");
    loadedState = state;
    renderLoaded(state);
  }

  // ---------- run settings ----------
  // Per-run switches (run_settings.DEFAULTS on the server). One entry per switch; def is the
  // server default, review marks a switch still awaiting review, child a sub-switch.
  const RUN_SETTINGS = [
    { name: "memory_diffs", group: "turn", label: "Memory changes", def: true,
      helper: "The memory bytes that changed since the last turn." },
    { name: "affordances", group: "turn", label: "Button effects", def: true,
      helper: "What each press did on this screen before, and the buttons not tried there yet." },
    { name: "goal_staleness", group: "turn", label: "Stale goal line", def: true, review: true,
      helper: "After 3 stuck trips under one goal: how long it has held and how often it was stuck." },
    { name: "movement_summary", group: "turn", label: "Movement summary", def: false, review: true,
      helper: "How far the view scrolled, in grid cells, over the last 10 turns and since the goal was set." },
    { name: "fixed_region", group: "turn", label: "Fixed region while scrolling", def: false, review: true,
      helper: "When the picture scrolled, a line names the grid cells that stayed in place." },
    { name: "press_outcomes", group: "turn", label: "Press outcomes", def: false, review: true,
      helper: "Each press in the recent turns, marked with whether the screen changed over it." },
    { name: "press_locations", group: "turn", label: "Press locations", def: false, review: true,
      helper: "Each recent press says which grid cells changed over it." },
    { name: "thinking", group: "turn", label: "Model thinking", def: false, review: true,
      helper: "The model reasons before it answers. Turns take longer; the reply limit rises from 1024 to 4096 tokens." },
    { name: "thinking_escalated", group: "turn", label: "Thinking when escalated", def: false, review: true,
      helper: "Reasoning on only for escalated turns (stuck twice, or an operator message); with Model thinking on, every turn thinks." },
    { name: "before_after", group: "turn", label: "Before and after pictures", def: false, review: true,
      helper: "Each turn sends two images: the screen pimlo saw on its previous turn, then the current one." },
    { name: "repeat_presses", group: "controls", label: "Repeat presses", def: true,
      helper: "A press may repeat up to 16 times; it stops when the screen stops changing." },
    { name: "press_cap", group: "controls", label: "Press cap", def: false, review: true,
      helper: "A turn holds at most 3 presses instead of 12 (schema and brief)." },
    { name: "button_labels_note", group: "controls", label: "Button names are labels", def: false, review: true,
      helper: "The brief says button names are only labels, so each button should be tested." },
    { name: "emulator_service", group: "controls", label: "Emulator service", def: false, review: true,
      helper: "The emulator core runs in its own process, restarted and resumed if it crashes or hangs. Applies on the next restart." },
    { name: "show_removed", group: "notebook", label: "Recently removed entries", def: false,
      helper: "Under the notebook: the last 5 entries that left it, how and when." },
    { name: "halve_keeps_start", group: "notebook", label: "Halving keeps 2 votes", def: false,
      helper: "A stuck halving never lowers an entry below the 2 votes it started with." },
    { name: "reflect", group: "notebook", label: "Review turns", def: false, review: true,
      helper: "Every 50 turns the escalation model reviews the notebook against the recent turns: notebook operations only, no presses." },
    { name: "screen_now", group: "notebook", label: "Screen read slot", def: false, review: true,
      helper: "A one-line read of the screen, shown once on the next turn instead of kept in the notebook." },
    { name: "facts_location", group: "facts", label: "Location", def: false,
      helper: "Area id and position." },
    { name: "facts_player_marker", group: "facts", label: "Which figure is pimlo", def: false,
      helper: "Grid cell of the figure pimlo controls, and which way it faces." },
    { name: "facts_entities", group: "facts", label: "Entities", def: false,
      helper: "The entities the game lists, with their stats." },
    { name: "facts_counters", group: "facts", label: "Counters", def: false,
      helper: "Counters the game keeps, such as a flag or an amount." },
    { name: "facts_dwell", group: "facts", label: "Time in this area", def: false,
      helper: "Turns in this area and the positions stood on over the last 200 turns." },
    { name: "facts_names", group: "facts", label: "Use the game's names", def: false, child: true,
      helper: "Names instead of neutral ids such as “area 38”, in the facts above." },
  ];
  const SETTING_GROUPS = [
    { key: "turn", title: "Shown to pimlo each turn", desc: "Lines added to the turn prompt." },
    { key: "controls", title: "Controls and brief", desc: "How presses work and what the brief says." },
    { key: "notebook", title: "Notebook rules", desc: "How pimlo's notebook keeps and drops entries." },
    { key: "facts", title: "Game facts", desc: "Plain facts the game integration reads from memory. All off by default: the aim is to need none." },
  ];
  const settingId = (name) => "set-" + name.replace(/_/g, "-");  // memory_diffs -> set-memory-diffs (unchanged id)

  // The switches show what /status reports. While a change is being saved, and for any status reply
  // requested before the last save started or finished, the poll leaves them alone (settingGen).
  let settingSaving = false;
  let settingGen = 0;

  function settingRow(entry) {
    const id = settingId(entry.name);
    const row = h("label", entry.child ? "xrow child" : "xrow");
    row.setAttribute("for", id);
    const nm = h("span", "nm");
    nm.appendChild(h("span", "setting-name", entry.label));
    const diff = h("span", "tag diff", "changed");
    diff.id = id + "-diff";
    diff.hidden = true;
    nm.appendChild(diff);
    if (entry.review) nm.appendChild(h("span", "tag review", "awaiting review"));
    const why = h("span", "hp", entry.helper);
    why.id = id + "-why";
    const input = h("input");
    input.type = "checkbox";
    input.id = id;
    input.setAttribute("role", "switch");
    input.setAttribute("aria-describedby", why.id);
    input.disabled = true;
    const sw = h("span", "switch sw");
    sw.setAttribute("aria-hidden", "true");
    on(input, "change", (e) => setSetting(entry, e.target.checked));
    row.append(nm, why, input, sw);
    return row;
  }

  function renderSettings() {
    const box = $("run-settings");
    if (!box) return;
    clear(box);
    for (const g of SETTING_GROUPS) {
      const group = h("div", "xgroup");
      group.dataset.group = g.key;
      const hd = h("h3", "", g.title + " ");
      const cnt = h("span", "cnt");
      cnt.id = "xcnt-" + g.key;
      hd.appendChild(cnt);
      group.appendChild(hd);
      group.appendChild(h("p", "gdesc", g.desc));
      for (const entry of RUN_SETTINGS) if (entry.group === g.key) group.appendChild(settingRow(entry));
      box.appendChild(group);
    }
  }

  // Counts for the Experiment header and each group. Only switches the service reports are counted.
  function updateSettingCounts() {
    const usable = (entry) => {
      const cb = $(settingId(entry.name));
      return cb && !cb.disabled ? cb : null;
    };
    let on = 0;
    let changed = 0;
    for (const entry of RUN_SETTINGS) {
      const cb = usable(entry);
      const diff = $(settingId(entry.name) + "-diff");
      const differs = !!cb && cb.checked !== entry.def;
      if (diff) diff.hidden = !differs;
      if (cb && cb.checked) on++;
      if (differs) changed++;
    }
    const none = RUN_SETTINGS.every((entry) => !usable(entry));
    for (const g of SETTING_GROUPS) {
      const el = $("xcnt-" + g.key);
      if (!el) continue;
      clear(el);
      if (none) continue;
      const entries = RUN_SETTINGS.filter((entry) => entry.group === g.key);
      const groupOn = entries.filter((entry) => usable(entry) && usable(entry).checked).length;
      el.appendChild(h("b", "", String(groupOn)));
      el.appendChild(document.createTextNode(" / " + entries.length + " on"));
    }
    const xon = $("x-on");
    const xchanged = $("x-changed");
    const xcount = $("x-count");
    if (xon) xon.textContent = none ? "" : on + " of " + RUN_SETTINGS.length + " on";
    if (xchanged) {
      xchanged.textContent = none ? "" : changed ? changed + " changed from default" : "all at defaults";
    }
    if (xcount) xcount.textContent = none ? "" : on + " / " + RUN_SETTINGS.length;
  }

  function syncSettings(st, gen) {
    if (settingSaving || gen !== settingGen) return;
    for (const entry of RUN_SETTINGS) {
      const cb = $(settingId(entry.name));
      if (!cb) continue;
      const v = st && st.settings ? st.settings[entry.name] : undefined;
      if (typeof v !== "boolean") {
        cb.disabled = true; // an older service without this setting
        continue;
      }
      cb.checked = v;
      cb.disabled = false;
    }
    updateSettingCounts();
  }

  async function setSetting(entry, value) {
    const cb = $(settingId(entry.name));
    const all = RUN_SETTINGS.map((e) => $(settingId(e.name))).filter(Boolean);
    settingSaving = true;
    settingGen++;
    for (const sw of all) sw.disabled = true; // one save at a time: the guard is shared
    try {
      const res = await post("/settings", { name: entry.name, value });
      const saved = res.ok && res.data && res.data.settings ? res.data.settings[entry.name] : undefined;
      if (typeof saved === "boolean") {
        cb.checked = saved;
        toast(entry.label + (saved ? " on" : " off") + " from the next turn", "ok");
      } else {
        cb.checked = !value;
        toast(entry.label + " failed: " + (res.error || "bad reply"), "err");
      }
    } finally {
      settingSaving = false;
      settingGen++;
      for (const sw of all) sw.disabled = false;
      updateSettingCounts();
    }
  }

  // ---------- notebook ----------
  let nbText = null;

  async function pollNotebook() {
    let text;
    try {
      text = await fetchText("/notebook");
    } catch (e) {
      if (e.status === 404 && nbText !== "404") {
        nbText = "404";
        showNotebookEmpty();
      }
      return;
    }
    if (text === nbText) return;
    nbText = text;
    let nb = null;
    try { nb = JSON.parse(text); } catch (e) { nb = null; }
    if (!nb || typeof nb !== "object") {
      showNotebookEmpty();
      return;
    }
    renderNotebook(nb);
  }

  function showNotebookEmpty() {
    $("nb-count").hidden = true;
    clear($("nb-body")).appendChild(emptyBlock(null, null,
      "No notebook yet — pimlo writes one after its first turn."));
  }

  function nbEntry(e) {
    const d = h("div", "entry", e.text || "");
    if (e.evidence) d.title = e.evidence;
    const ft = h("div", "ft");
    ft.appendChild(h("span", "votes", "▲ " + (e.votes || 0)));
    ft.appendChild(document.createTextNode(" " + (e.id || "")));
    if (e.confirmed === e.created) {
      ft.appendChild(document.createTextNode(" · new"));
    } else {
      ft.appendChild(document.createTextNode(" · confirmed "));
      ft.appendChild(agoSpan(e.confirmed));
    }
    d.appendChild(ft);
    return d;
  }

  // count: a number or string for the badge, or null for no badge.
  function nbColumn(title, count, body) {
    const col = h("div", "nbcol");
    const hd = h("h3", "", title);
    if (count !== null) {
      hd.appendChild(document.createTextNode(" "));
      hd.appendChild(h("span", "badge", String(count)));
    }
    col.appendChild(hd);
    col.appendChild(body);
    return col;
  }

  function pressesCell(list) {
    const td = h("td");
    (Array.isArray(list) ? list : []).forEach((p, i) => {
      if (i) td.appendChild(document.createTextNode(" "));
      const keys = Array.isArray(p.buttons) ? p.buttons.join("+") : "";
      if (!keys) { // a wait-only press: nothing is held, so show just the wait
        td.appendChild(h("span", "muted mono", "wait " + (p.wait > 0 ? p.wait : 0)));
        return;
      }
      td.appendChild(h("span", "kbd", keys));
      if (p.hold > 0) td.appendChild(h("span", "muted mono", " hold " + p.hold));
      if (p.wait > 0) td.appendChild(h("span", "muted mono", " wait " + p.wait));
    });
    return td;
  }

  function renderNotebook(nb) {
    const body = clear($("nb-body"));
    const entries = Array.isArray(nb.entries) ? nb.entries : [];
    const count = $("nb-count");
    count.hidden = false;
    count.textContent = String(entries.length);

    const goal = h("div", "goal");
    goal.appendChild(h("span", "label", "Goal"));
    const goalText = h("div", "t");
    if (nb.goal) goalText.textContent = nb.goal;
    else goalText.appendChild(h("span", "muted", "(none)"));
    goal.appendChild(goalText);
    body.appendChild(goal);

    const grid = h("div", "nbgrid");
    const byVotes = (a, b) => (b.votes || 0) - (a.votes || 0) || (b.confirmed || 0) - (a.confirmed || 0);
    for (const [kind, title] of [["lesson", "Lessons"], ["belief", "Beliefs"], ["place", "Places"]]) {
      const items = entries.filter((e) => e.kind === kind).sort(byVotes);
      const colBody = h("div");
      if (items.length) for (const e of items) colBody.appendChild(nbEntry(e));
      else colBody.appendChild(h("div", "muted", "None yet"));
      grid.appendChild(nbColumn(title, items.length, colBody));
    }
    body.appendChild(grid);

    const grid2 = h("div", "nbgrid");
    grid2.style.marginTop = "16px";

    const routines = nb.routines || {};
    const names = Object.keys(routines);
    const rtable = h("table", "minitable");
    const rbody = h("tbody");
    for (const name of names) {
      const tr = h("tr");
      tr.appendChild(h("td", "mono", name));
      tr.appendChild(pressesCell(routines[name]));
      rbody.appendChild(tr);
    }
    rtable.appendChild(rbody);
    grid2.appendChild(nbColumn("Routines", names.length + " / 8",
      names.length ? rtable : h("div", "muted", "None yet")));

    const named = nb.named || {};
    const addrs = Object.keys(named);
    const ntable = h("table", "minitable");
    const nhead = h("tr");
    nhead.appendChild(h("th", "", "name"));
    nhead.appendChild(h("th", "", "addr"));
    ntable.appendChild(nhead);
    for (const name of addrs) {
      const tr = h("tr");
      tr.appendChild(h("td", "", name));
      const hex = Number(named[name]).toString(16).toUpperCase().padStart(4, "0");
      tr.appendChild(h("td", "mono", hex));
      ntable.appendChild(tr);
    }
    grid2.appendChild(nbColumn("Named bytes", addrs.length + " / 24",
      addrs.length ? ntable : h("div", "muted", "None yet")));

    const fast = nb.fast;
    let fastBody;
    if (fast && typeof fast === "object") {
      fastBody = h("div", "entry", fast.question || "");
      const pairs = Object.entries(fast.options || {})
        .map(([k, v]) => k + " → " + v).join(" · ");
      fastBody.appendChild(h("div", "ft mono", pairs));
    } else {
      fastBody = h("div", "muted", "None");
    }
    grid2.appendChild(nbColumn("Fast question", null, fastBody));
    body.appendChild(grid2);
  }

  // ---------- progress ----------
  let pgText = null, pgDoc = null, pgHist = [], pgAll = false, pgSessions = null;
  // Malformed server data: keep only the entries that are objects.
  const objs = (v) => (Array.isArray(v) ? v.filter((x) => x && typeof x === "object") : []);

  function fmtDur(s) {
    if (s === null || s === undefined) return "—";
    const t = Math.max(0, Math.floor(Number(s)));
    return Math.floor(t / 3600) + ":" + pad(Math.floor((t % 3600) / 60)) + ":" + pad(t % 60);
  }
  function num(n) {
    return n === null || n === undefined ? "—" : Number(n).toLocaleString("en-US");
  }
  const isReached = (m) => !!m.reached && typeof m.reached === "object";

  async function pollProgress() {
    let text;
    try {
      text = await fetchText("/progress");
    } catch (e) {
      if (e.status === 404 && pgText !== "404") {
        pgText = "404";
        pgDoc = null;
        showProgressEmpty();
      }
      return;
    }
    if (text !== pgText) {
      let doc = null;
      try { doc = JSON.parse(text); } catch (e) { doc = null; }
      // the server upgrades v1 files before sending, so only v2 arrives here
      if (!doc || typeof doc !== "object" || doc.version !== 2) {
        pgDoc = null;
        showProgressEmpty();
      } else {
        pgDoc = doc;
        renderProgress();
        refreshTurnViews();
        // A new session count means a new run or service start: refresh the chart history.
        if (doc.totals && typeof doc.totals === "object" && doc.totals.sessions !== pgSessions) {
          const prev = pgSessions;
          pgSessions = doc.totals.sessions;
          if (prev !== null) run("progresshist", true);
        }
      }
      // Set only after a successful render, so a throw above is retried on the next poll.
      pgText = text;
    }
    updateProgressAge();
  }

  async function pollProgressHistory() {
    try {
      const hist = JSON.parse(await fetchText("/progress/history?n=300"));
      if (Array.isArray(hist)) {
        pgHist = hist;
        renderProgressChart();
      }
    } catch (e) { /* keep the last chart data */ }
  }

  function showProgressEmpty() {
    $("pg-count").hidden = true;
    $("pg-age").textContent = "";
    pgSessions = null;
    pgHist = [];
    clear($("pg-body")).appendChild(emptyBlock("clock", "No progress yet",
      "The bot writes it within 10 s of playing."));
    refreshTurnViews();
  }

  // Totals come from the progress doc, so every view that quotes them is redrawn together.
  function refreshTurnViews() {
    renderHeader();
    renderPmini();
    renderTurnCount();
    renderTrail();
  }

  function progTotals() {
    return pgDoc && pgDoc.totals && typeof pgDoc.totals === "object" ? pgDoc.totals : {};
  }
  function progressTurns() {
    const n = progTotals().turns;
    return typeof n === "number" ? n : null;
  }

  // Progress summary card on the Live page.
  function renderPmini() {
    const meta = $("pmini-meta");
    const wrap = $("pmini-stats");
    if (!meta || !wrap) return;
    const t = progTotals();
    const milestones = pgDoc ? objs(pgDoc.milestones) : [];
    const areas = pgDoc ? objs(pgDoc.areas) : [];
    const display = pgDoc ? objs(pgDoc.display) : [];
    meta.textContent = display.slice(0, 2).map((d) => d.value)
      .filter((v) => v !== null && v !== undefined && v !== "").join(" · ");

    const tiles = [
      ["Turns", num(t.turns), num(t.escalations) + " escalated"],
      ["Stuck", num(t.stuck), typeof t.turn_failures === "number"
        ? plural(t.turn_failures, "failure", "failures") : "—"],
    ];
    if (milestones.length) {
      tiles.push(["Milestones", milestones.filter(isReached).length + " / " + milestones.length,
        plural(areas.length, "area", "areas")]);
    }
    clear(wrap);
    for (const [label, v, s] of tiles) {
      const tile = h("div", "stat");
      tile.appendChild(h("div", "label", label));
      tile.appendChild(h("div", "v", v));
      tile.appendChild(h("div", "s", s));
      wrap.appendChild(tile);
    }
  }

  function updateProgressAge() {
    if (!pgDoc) return;
    const el = $("pg-age");
    if (typeof pgDoc.updated !== "number") {
      el.className = "meta";
      el.textContent = "";
      return;
    }
    const age = Date.now() / 1000 - pgDoc.updated;
    if (age > 30) {
      el.className = "meta pg-stale";
      el.textContent = "Stale · as of " + hhmmss(pgDoc.updated);
    } else {
      el.className = "meta";
      clear(el).appendChild(document.createTextNode("Updated "));
      el.appendChild(agoSpan(pgDoc.updated));
    }
  }

  function renderProgress() {
    const d = pgDoc;
    const body = clear($("pg-body"));
    if (typeof d.probe_error === "string" && d.probe_error) {
      const err = h("div", "err");
      err.appendChild(icon("warn", 15));
      err.appendChild(h("span", "", "Game reader stopped: " + d.probe_error.split("\n")[0]));
      body.appendChild(err);
    }
    const t = d.totals && typeof d.totals === "object" ? d.totals : {};
    body.appendChild(progressStats(t));

    const milestones = objs(d.milestones);
    const display = objs(d.display);
    const reached = milestones.filter(isReached);
    const count = $("pg-count");
    count.hidden = !milestones.length;
    if (milestones.length) count.textContent = reached.length + " / " + milestones.length + " milestones";

    if (!d.game_probe && !milestones.length && !display.length) {
      body.appendChild(h("div", "pnote", "This game has no progress reader; showing totals only."));
      return;
    }

    const grid = h("div", "pgrid");
    const left = h("div", "pcol");
    const right = h("div", "pcol");
    left.appendChild(h("h3", "", "Now"));
    const kv = h("dl", "kv");
    for (const item of display) {
      kv.appendChild(h("dt", "", item.label));
      kv.appendChild(h("dd", "", item.value));
    }
    left.appendChild(kv);
    const chart = h("div", "pchart");
    chart.id = "pg-chart";
    chart.appendChild(h("h3", "", "Milestones by turn"));
    const svgHost = h("div", "");
    svgHost.id = "pg-chart-svg";
    chart.appendChild(svgHost);
    left.appendChild(chart);

    const M = milestones.length;
    const hd = h("h3", "", "Milestones");
    if (M) {
      const all = button("btn ghost sm", pgAll ? "Show less" : "Show all " + M, () => {
        pgAll = !pgAll;
        renderProgress();
      });
      all.id = "pg-all";
      hd.appendChild(all);
    }
    right.appendChild(hd);
    if (pgAll) {
      right.appendChild(h("div", "mgroup", "All milestones"));
      right.appendChild(msList(milestones.map((m) => msLi(m))));
    } else {
      right.appendChild(h("div", "mgroup", "Reached"));
      const recent = reached.slice().sort((a, b) =>
        (b.reached["turns"] || 0) - (a.reached["turns"] || 0) ||
        (b.reached.t || 0) - (a.reached.t || 0));
      right.appendChild(msList(recent.length ? recent.map((m) => msLi(m)) :
        [msLi({ label: "None yet", kind: null, reached: null })]));
      const next = milestones.filter((m) => !isReached(m)).slice(0, 3);
      if (next.length) {
        right.appendChild(h("div", "mgroup", "Next in the game"));
        right.appendChild(msList(next.map((m) => msLi(m))));
      }
    }
    const areas = objs(d.areas);
    if (areas.length) {
      right.appendChild(h("div", "mgroup", "Areas visited · " + areas.length));
      const wrap = h("div", "areas");
      for (const a of areas) wrap.appendChild(h("span", "area", a.label));
      right.appendChild(wrap);
    }

    grid.appendChild(left);
    grid.appendChild(right);
    body.appendChild(grid);
    const foot = h("div", "pnote");
    foot.appendChild(icon("eye", 14));
    foot.appendChild(document.createTextNode("Operator view only. pimlo never sees this panel or its data."));
    body.appendChild(foot);
    renderProgressChart();
  }

  function progressStats(t) {
    const tiles = [
      ["Play time", fmtDur(t.wall_s),
        "emulated " + fmtDur(t.emulated_s) + (t.emulated_estimated ? " (est.)" : "")],
      ["Turns", num(t["turns"]), num(t.escalations) + " escalated"],
      ["Presses", num(t.presses), num(t.fast_presses) + " fast"],
      ["Steps", num(t.steps), "in-game moves"],
      ["Stuck", num(t.stuck), plural(t["turn_failures"] || 0, "turn failure", "turn failures")],
      ["Sessions", num(t.sessions), "service starts"],
    ];
    const wrap = h("div", "stats");
    for (const [label, v, s] of tiles) {
      const tile = h("div", "stat");
      tile.appendChild(h("div", "label", label));
      tile.appendChild(h("div", "v", v));
      tile.appendChild(h("div", "s", s));
      wrap.appendChild(tile);
    }
    return wrap;
  }

  function msList(items) {
    const ul = h("ul", "ms");
    for (const li of items) ul.appendChild(li);
    return ul;
  }

  // A milestone row. The "None yet" placeholder passes reached: null and no kind.
  function msLi(m) {
    const done = isReached(m);
    const li = h("li", done ? "done" : "todo");
    const ic = h("span", "ic");
    if (done) ic.appendChild(icon("check"));
    li.appendChild(ic);
    const nm = h("span", "nm", m.label);
    if (m.kind) {
      nm.appendChild(document.createTextNode(" "));
      nm.appendChild(h("span", "badge", m.kind));
    }
    li.appendChild(nm);
    li.appendChild(h("span", "when", done ?
      "turn " + num(m.reached["turns"]) + " · " + fmtDur(m.reached.wall_s) : ""));
    return li;
  }

  function renderProgressChart() {
    const target = $("pg-chart-svg");
    if (!target) return;
    clear(target);
    const samples = pgHist.filter((s) => s && typeof s["turns"] === "number" &&
      typeof s.milestones === "number");
    if (samples.length < 2) {
      target.appendChild(h("span", "muted", "The chart starts after two samples (one a minute)."));
      return;
    }
    const W = Math.max(200, target.clientWidth), H = 140;
    const x0 = 32, x1 = W - 8, y0 = 116, y1 = 12;
    const s0 = samples[0];
    const lmin = s0["turns"];
    const lmax = samples[samples.length - 1]["turns"];
    const span = Math.max(1, lmax - lmin);
    const ymax = Math.max(1, ...samples.map((s) => s.milestones));
    const X = (l) => x0 + ((l - lmin) / span) * (x1 - x0);
    const Y = (m) => y0 - (m / ymax) * (y0 - y1);

    const svg = document.createElementNS(NS, "svg");
    const attr = (el, a) => {
      for (const k of Object.keys(a)) el.setAttribute(k, String(a[k]));
      return el;
    };
    const text = (x, y, anchor, value, cls) => {
      const el = attr(document.createElementNS(NS, "text"),
        { class: cls, x, y, "text-anchor": anchor || "start" });
      el.textContent = value;
      return el;
    };
    attr(svg, { viewBox: "0 0 " + W + " " + H, role: "img",
      "aria-label": "Milestones reached against turns taken" });
    svg.appendChild(attr(document.createElementNS(NS, "line"), { class: "grid", x1: x0, y1: y0, x2: x1, y2: y0 }));
    svg.appendChild(attr(document.createElementNS(NS, "line"), { class: "grid", x1: x0, y1: y1, x2: x1, y2: y1 }));
    let d = "M" + X(s0["turns"]) + "," + Y(s0.milestones);
    for (const s of samples.slice(1)) d += " H" + X(s["turns"]) + " V" + Y(s.milestones);
    d += " H" + x1; // a stalled bot (same turns every sample) still gets a visible line
    svg.appendChild(attr(document.createElementNS(NS, "path"),
      { class: "ar", d: d + " V" + y0 + " H" + X(s0["turns"]) + " Z" }));
    svg.appendChild(attr(document.createElementNS(NS, "path"), { class: "ln", d }));
    svg.appendChild(text(26, y0 + 4, "end", "0", "ax"));
    svg.appendChild(text(26, y1 + 4, "end", String(ymax), "ax"));
    svg.appendChild(text(x0, 136, "start", num(lmin), "ax"));
    svg.appendChild(text(x1, 136, "end", num(lmax) + " turns", "ax"));
    target.appendChild(svg);
  }

  // ---------- runs and games ----------
  let runsText = null;
  let gamesUsable = false;

  async function pollRuns() {
    let text;
    try {
      text = await fetchText("/runs");
    } catch (e) {
      return; // keep the last table: the service restarts during a switch
    }
    if (text === runsText) return;
    let list;
    try { list = JSON.parse(text); } catch (e) { return; }
    if (!Array.isArray(list)) return;
    runsText = text;
    renderRuns(list);
  }

  function renderRuns(list) {
    const body = clear($("runs-body"));
    if (!list.length) {
      const tr = h("tr");
      const td = h("td", "muted", "No runs yet");
      td.colSpan = 4;
      tr.appendChild(td);
      body.appendChild(tr);
      return;
    }
    for (const r of list) {
      const tr = h("tr", r.current ? "cur" : "");
      const nameTd = h("td");
      if (r.current) {
        nameTd.appendChild(h("b", "", r.name));
        nameTd.appendChild(document.createTextNode(" "));
        nameTd.appendChild(h("span", "badge teal", "on air"));
      } else {
        nameTd.textContent = r.name || "";
      }
      tr.appendChild(nameTd);
      tr.appendChild(h("td", "mono t2", r.game || ""));
      const created = typeof r.created === "number" ? new Date(r.created * 1000).toLocaleString(undefined, {
        month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
      }) : "";
      tr.appendChild(h("td", "hide-sm muted", created));
      const acts = h("td", "acts");
      if (!r.current) acts.appendChild(button("btn sm", "Switch", () => switchRun(r)));
      acts.appendChild(button("btn ghost sm", "Rename", () => renameRun(r)));
      const archive = button("btn ghost sm", "Archive", () => archiveRun(r));
      if (r.current) {
        archive.disabled = true;
        archive.title = "The run on air can't be archived";
      }
      acts.appendChild(archive);
      tr.appendChild(acts);
      body.appendChild(tr);
    }
  }

  async function switchRun(r) {
    if (!confirm("Switch to this run? pimlo goes off air for about a minute.")) return;
    const res = await post("/runs/switch", { id: r.id });
    if (res.ok) toast("Switching — back in about a minute", "ok");
    else toast(res.error, "err");
    run("runs", true);
  }

  async function renameRun(r) {
    const name = prompt("New name (1–60 characters)", r.name);
    if (name === null) return;
    const res = await post("/runs/rename", { id: r.id, name });
    if (res.ok) toast("Renamed", "ok");
    else toast(res.error, "err");
    run("runs", true);
  }

  async function archiveRun(r) {
    if (!confirm("Archive '" + r.name + "'? It moves to runs/.archive; you can restore it by hand.")) return;
    const res = await post("/runs/archive", { id: r.id });
    if (res.ok) toast("Archived " + r.name, "ok");
    else toast(res.error, "err");
    run("runs", true);
  }

  function setGameFormEnabled(on) {
    $("rgame").disabled = !on;
    $("rname").disabled = !on;
    $("rswitch").disabled = !on;
    const submit = $("newrun").querySelector("button.primary");
    if (submit) submit.disabled = !on;
  }

  function fillGames(list) {
    const sel = clear($("rgame"));
    const prev = sel.value;
    const usable = [];
    for (const g of list) {
      if (g.supported) {
        sel.appendChild(option(g.id, g.id));
        usable.push(g.id);
      } else {
        const o = option(g.id, g.id + " — no emulator core for this game");
        o.disabled = true;
        sel.appendChild(o);
      }
    }
    if (usable.includes(prev)) sel.value = prev;
    else if (usable.length) sel.value = usable[0];
    gamesUsable = usable.length > 0;
    $("games-empty").hidden = gamesUsable;
    $("games-help").hidden = !gamesUsable;
    $("games-help").textContent = plural(usable.length, "game has", "games have") +
      " a ROM in the ROMs folder. Add a ROM file there, then Rescan. " +
      "Switching takes pimlo off air for about a minute.";
    setGameFormEnabled(gamesUsable);
  }

  async function loadGames(refresh) {
    const btn = $("rescan");
    const svg = btn.querySelector("svg");
    if (refresh) {
      btn.disabled = true;
      if (svg) svg.classList.add("spin");
    }
    try {
      let list;
      try {
        list = await api("/games");
      } catch (e) {
        if (refresh) toast("Couldn't rescan ROMs", "err");
        return;
      }
      if (!Array.isArray(list)) return;
      fillGames(list);
      if (refresh) toast("Found " + plural(list.length, "game", "games"), "ok");
    } finally {
      if (refresh) {
        btn.disabled = false;
        if (svg) svg.classList.remove("spin");
      }
    }
  }

  // ---------- prompts and context tab ----------
  const PROMPT_KEY = "pimlo.prompt";
  let prompts = [];
  let selectedId = null;
  let promptMode = "edit"; // "edit" or "compare"
  let dirty = false; // the textarea differs from the selected prompt's saved text
  let saving = false;
  let resetting = false; // a reset request is in flight; set and reset must not race
  let shownTurn = null; // t of the last turn whose screen image is on the page

  function selectedPrompt() {
    return prompts.find((p) => p.id === selectedId) || null;
  }
  // The server lists placeholders by name; they are shown and checked in braces.
  function placeholderName(raw) {
    const s = String(raw);
    return s.charAt(0) === "{" ? s : "{" + s + "}";
  }

  async function loadPrompts() {
    const list = await api("/prompts");
    prompts = Array.isArray(list) ? list : [];
    if (!selectedPrompt()) {
      const saved = storeGet(PROMPT_KEY);
      const pick = prompts.find((p) => p.id === saved) || prompts[0] || null;
      selectedId = pick ? pick.id : null;
      loadEditorText();
    }
    renderPrompts();
  }
  // Only selection, save and reset load text into the editor, so a refresh never eats typing.
  function loadEditorText() {
    const sel = selectedPrompt();
    $("pe-text").value = sel ? sel.text : "";
    dirty = false;
    $("pe-error").hidden = true;
  }
  function choosePrompt(id) {
    if (id === selectedId) return;
    const cur = selectedPrompt();
    if (dirty && cur && !confirm("Discard unsaved changes to '" + cur.title + "'?")) return;
    selectedId = id;
    storeSet(PROMPT_KEY, id);
    loadEditorText();
    renderPrompts();
  }
  function renderPrompts() {
    renderCount();
    renderList();
    renderEditor();
    if (promptMode === "compare") renderCompare();
  }
  function renderCount() {
    const n = prompts.filter((p) => p.overridden && !p.error).length;
    const badge = $("prompts-count");
    badge.textContent = n ? n + " edited" : "";
    badge.hidden = n === 0;
    const broken = prompts.filter((p) => p.error).length;
    const bb = $("prompts-broken");
    bb.textContent = broken ? broken + " broken" : "";
    bb.hidden = broken === 0;
  }
  function renderList() {
    const box = clear($("prompt-list"));
    if (!prompts.length) {
      box.appendChild(h("div", "muted", "No prompts"));
      return;
    }
    for (const p of prompts) {
      const isOn = p.id === selectedId;
      const item = h("button", isOn ? "pitem on" : "pitem");
      item.type = "button";
      item.setAttribute("role", "option");
      item.setAttribute("aria-selected", String(isOn));
      const tt = h("div", "tt");
      tt.appendChild(h("span", "", p.title));
      if (p.error) {
        tt.appendChild(h("span", "badge red", "broken"));
        item.title = p.error;
      } else if (p.overridden) {
        tt.appendChild(h("span", "badge violet", "edited"));
      }
      item.appendChild(tt);
      item.appendChild(h("div", "dd", p.description));
      on(item, "click", () => choosePrompt(p.id));
      box.appendChild(item);
    }
  }
  function renderEditor() {
    const sel = selectedPrompt();
    $("pe-text").disabled = !sel;
    $("pe-title").textContent = sel ? sel.title : "";
    const state = !sel ? "" : sel.error ? "override broken" : sel.overridden ? "edited" : "default text";
    $("pe-desc").textContent = sel ? [sel.description, state].filter(Boolean).join(" · ") : "";
    $("pe-broken").hidden = !(sel && sel.error);
    $("pe-broken-text").textContent = sel && sel.error
      ? "The saved override can't be used, so the default text below is in effect (" + sel.error + "). Save a fixed version, or reset to remove the file."
      : "";
    $("pe-reset").disabled = !sel || !sel.overridden || saving || resetting;
    $("pe-save").disabled = !sel || !dirty || saving || resetting;
    renderPlaceholders();
  }
  function renderPlaceholders() {
    const box = clear($("pe-phs"));
    const sel = selectedPrompt();
    const names = sel ? sel.placeholders || [] : [];
    if (!names.length) {
      box.appendChild(h("span", "muted", "No placeholders"));
      return;
    }
    box.appendChild(h("span", "muted", "Must contain:"));
    const text = $("pe-text").value;
    for (const raw of names) {
      const name = placeholderName(raw);
      box.appendChild(h("span", text.includes(name) ? "ph" : "ph missing", name));
    }
  }

  // Line-level LCS: for each line of a and of b, whether it belongs to the common subsequence.
  function commonLines(a, b) {
    const n = a.length;
    const m = b.length;
    const t = Array.from({ length: n + 1 }, () => new Array(m + 1).fill(0));
    for (let i = n - 1; i >= 0; i--) {
      for (let j = m - 1; j >= 0; j--) {
        t[i][j] = a[i] === b[j] ? t[i + 1][j + 1] + 1 : Math.max(t[i + 1][j], t[i][j + 1]);
      }
    }
    const inA = new Array(n).fill(false);
    const inB = new Array(m).fill(false);
    let i = 0;
    let j = 0;
    while (i < n && j < m) {
      if (a[i] === b[j]) {
        inA[i] = true;
        inB[j] = true;
        i++;
        j++;
      } else if (t[i + 1][j] >= t[i][j + 1]) {
        i++;
      } else {
        j++;
      }
    }
    return { inA, inB };
  }
  function fillLines(el, lines, common, cls) {
    clear(el);
    lines.forEach((line, i) => {
      el.appendChild(h("div", common[i] ? "" : cls, line === "" ? " " : line));
    });
  }
  function renderCompare() {
    const sel = selectedPrompt();
    const a = String((sel && sel.default) || "").split("\n");
    const b = $("pe-text").value.split("\n");
    const common = commonLines(a, b);
    fillLines($("pe-diff-default"), a, common.inA, "del");
    fillLines($("pe-diff-edit"), b, common.inB, "ins");
  }
  function setMode(next) {
    promptMode = next;
    const edit = next === "edit";
    $("pe-text").hidden = !edit;
    $("pe-compare").hidden = edit;
    const buttons = [["pe-mode-edit", edit], ["pe-mode-compare", !edit]];
    for (const [id, active] of buttons) {
      $(id).classList.toggle("on", active);
      $(id).setAttribute("aria-pressed", String(active));
    }
    if (!edit) renderCompare();
  }

  async function savePrompt() {
    const sel = selectedPrompt();
    if (!sel || !dirty || saving || resetting) return;
    const ta = $("pe-text");
    const sent = ta.value;
    saving = true;
    renderEditor();
    const res = await post("/prompts/set", { id: sel.id, text: sent });
    saving = false;
    if (!res.ok) {
      // A validation error from the server (400) is shown in the editor; network failures toast.
      if (res.data && res.data.error) {
        $("pe-error-text").textContent = String(res.data.error);
        $("pe-error").hidden = false;
      } else {
        toast(res.error, "err");
      }
      renderEditor();
      return;
    }
    toast("Saved — used from the next turn", "ok");
    await loadPrompts();
    const after = selectedPrompt();
    if (after && ta.value === sent) ta.value = after.text;
    dirty = !!after && ta.value !== after.text;
    $("pe-error").hidden = true;
    renderPrompts();
  }

  async function resetPrompt() {
    const sel = selectedPrompt();
    if (!sel || !sel.overridden || saving || resetting) return;
    const warn = dirty ? " Your unsaved changes will be lost too." : "";
    if (!confirm("Reset '" + sel.title + "' to the default text?" + warn)) return;
    resetting = true;
    renderEditor();
    try {
      const res = await post("/prompts/reset", { id: sel.id });
      if (!res.ok) {
        toast("Reset failed: " + res.error, "err");
        return;
      }
      toast("Reset to default", "ok");
      await loadPrompts();
      loadEditorText();
      renderPrompts();
    } finally {
      resetting = false;
      renderEditor();
    }
  }

  // Last turn: GET /last_prompt every 5 s while this tab is open. Details elements are never
  // rebuilt, so their open or closed state survives refreshes.
  async function pollLastTurn() {
    let lt;
    try {
      lt = await api("/last_prompt");
    } catch (e) {
      if (e.status !== 404) throw e;
      shownTurn = null;
      $("lt-empty").hidden = false;
      $("lt-body").hidden = true;
      $("lt-model").textContent = "";
      $("lt-time").textContent = "";
      return;
    }
    const system = String(lt.system || "");
    const user = String(lt.user || "");
    $("lt-empty").hidden = true;
    $("lt-body").hidden = false;
    $("lt-model").textContent = lt.model || "";
    $("lt-time").textContent = hhmmss(lt.t) + " · read-only";
    $("lt-system").textContent = system;
    $("lt-user").textContent = user;
    $("lt-system-len").textContent = system.length.toLocaleString() + " chars";
    $("lt-user-len").textContent = user.length.toLocaleString() + " chars";
    if (lt.t !== shownTurn) {
      shownTurn = lt.t;
      const img = $("lt-img");
      img.hidden = false;
      img.src = "/turn.png?t=" + encodeURIComponent(lt.t);
    }
  }

  // ---------- pages (router) ----------
  // The URL hash is the route (#live, #notebook, ...). Any [data-tab] link is a nav item.
  let currentTab = "live";

  function setMore(open) {
    const menu = $("more-menu");
    const btn = $("tab-more");
    if (!menu || !btn) return;
    menu.hidden = !open;
    btn.setAttribute("aria-expanded", String(open));
  }

  // The page is the hash: "#/name" (a bare "#name" from an old bookmark also works).
  const pageFromHash = () => location.hash.replace(/^#\/?/, "");

  // Quiet is true only for the page shown at startup, whose loads init() starts itself.
  function selectTab(name, quiet) {
    if (!PAGES.includes(name)) name = "live";
    const changed = name !== currentTab;
    currentTab = name;
    if (!quiet && changed) window.scrollTo(0, 0);
    document.body.dataset.page = name;
    for (const t of $$("[data-tab]")) {
      const on = t.dataset.tab === name;
      t.classList.toggle("on", on);
      if (on) t.setAttribute("aria-current", "page");
      else t.removeAttribute("aria-current");
    }
    const more = $("tab-more");
    if (more) more.classList.toggle("on", MORE_PAGES.includes(name));
    setMore(false);
    storeSet(TAB_KEY, name);
    if (name === "runs" && !quiet) {
      run("runs", true);
      loadGames(false);
    }
    if (name === "prompts" && !quiet) {
      loadPrompts().catch(report);
      run("lastturn", true);
    }
    if (name === "progress") {
      try { renderProgressChart(); } catch (e) { report(e); } // the chart measures its width
    }
    if (name === "live" || name === "steer") {
      const box = $("chat-msgs");
      if (box) {
        box.scrollTop = box.scrollHeight;
        hideNewer();
      }
    }
    if (location.hash !== "#/" + name) history.replaceState(null, "", "#/" + name);
  }

  // ---------- ticker and timers ----------
  function tick() {
    for (const el of $$("[data-ago]")) el.textContent = ago(Number(el.dataset.ago));
    updateFlight();
  }

  const jobs = {
    status: pollStatus,
    chat: pollChat,
    events: pollEvents,
    notebook: pollNotebook,
    progress: pollProgress,
    progresshist: pollProgressHistory,
    runs: pollRuns,
    lastturn: pollLastTurn,
    loaded: pollLoaded,
  };

  function startTimers() {
    setInterval(() => run("status"), 1000);
    setInterval(() => run("chat"), 1500);
    setInterval(() => run("events"), 2000);
    setInterval(() => run("notebook"), 5000);
    setInterval(() => run("progress"), 5000);
    setInterval(() => run("progresshist"), 60000);
    setInterval(() => run("loaded"), 5000);
    let pgResize = null;
    window.addEventListener("resize", () => {
      clearTimeout(pgResize);
      pgResize = setTimeout(() => { try { renderProgressChart(); } catch (e) { report(e); } }, 150);
    });
    setInterval(() => { if (currentTab === "runs") run("runs"); }, 5000);
    setInterval(() => { if (currentTab === "prompts") run("lastturn"); }, 5000);
    setInterval(() => { try { tick(); } catch (e) { report(e); } }, 1000);
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) return;
      run("status", true);
      run("chat", true);
      run("events", true);
      run("notebook", true);
      run("progress", true);
      run("progresshist", true);
      if (currentTab === "runs") run("runs", true);
      if (currentTab === "prompts") run("lastturn", true);
    });
  }

  // ---------- wiring ----------
  function bind() {
    // composer
    const input = $("chat-input");
    on(input, "input", () => {
      storeSet(DRAFT_KEY, input.value);
      sizeComposer();
    });
    on(input, "keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        return sendChat();
      }
    });
    on($("chat-send"), "click", () => sendChat());

    // chat scrolling
    const msgs = $("chat-msgs");
    on(msgs, "scroll", () => {
      if (isAtBottom(msgs)) hideNewer();
    });
    on($("chat-newer"), "click", () => {
      msgs.scrollTo({ top: msgs.scrollHeight, behavior: "smooth" });
      hideNewer();
    });

    // header actions
    on($("btn-pause"), "click", async () => {
      const btn = $("btn-pause");
      const paused = !!(status && status.paused);
      btn.disabled = true;
      try {
        await command(paused ? "resume" : "pause", {}, paused ? "Resume" : "Pause");
      } finally {
        btn.disabled = false;
        run("status", true);
      }
    });
    on($("btn-turn"), "click", () => turnNow());

    const btnMenu = $("btn-menu");
    on(btnMenu, "click", (e) => {
      e.stopPropagation();
      setMenu($("menu").hidden);
    });
    document.addEventListener("click", (e) => {
      const menu = $("menu");
      if (!menu.hidden && !menu.contains(e.target) && !btnMenu.contains(e.target)) setMenu(false);
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        setMenu(false);
        setMore(false);
      }
    });
    on($("menu-turn"), "click", () => {
      setMenu(false);
      return turnNow();
    });
    on($("menu-live"), "click", async () => {
      setMenu(false);
      const goLive = !!(status && status.stream_on === false);
      const res = await command(goLive ? "stream_on" : "stream_off", {}, goLive ? "Go live" : "Go off air");
      if (res.ok) toast(goLive ? "Going live" : "Going off air", "ok");
      run("status", true);
    });
    on($("menu-restart"), "click", async () => {
      setMenu(false);
      const res = await command("restart_stream", {}, "Restart stream");
      if (res.ok) toast("Stream restarting", "ok");
    });
    on($("menu-reset"), "click", async () => {
      setMenu(false);
      if (!confirm("Reset the emulator? The console restarts.")) return;
      const res = await command("reset", {}, "Reset emulator");
      if (res.ok) toast("Emulator reset", "ok");
    });

    // models
    on($("models-refresh"), "click", () => loadModels("refresh"));
    // run settings
    renderSettings();
    for (const role of ["slow", "esc"]) on($("model-" + role), "change", () => updateModels());
    on($("models-revert"), "click", () => {
      for (const role of ["slow", "esc"]) $("model-" + role).value = modelState.current[role];
      updateModels();
    });
    on($("models-apply"), "click", async () => {
      const slow = $("model-slow").value;
      const escalation = $("model-esc").value;
      $("models-apply").disabled = true;
      const res = await command("set_models", { slow, escalation }, "Apply models");
      if (res.ok) toast("Models apply from the next call", "ok");
      await loadModels("reload");
    });
    on($("budget-cap"), "input", () => {
      budgetDirty = true;
      syncBudgetSave();
    });
    on($("budget-cap"), "keydown", (e) => {
      if (e.key === "Enter") return saveBudget();
    });
    on($("budget-save"), "click", () => saveBudget());

    // events filter chips
    for (const chip of $$(".chip[data-filter]")) {
      on(chip, "click", () => {
        evFilter = chip.dataset.filter;
        for (const c of $$(".chip[data-filter]")) c.classList.toggle("on", c === chip);
        renderEvents(true);
      });
    }

    // pages: nav links are plain hash links; the hash change does the routing
    window.addEventListener("hashchange", () => selectTab(pageFromHash(), false));
    const moreBtn = $("tab-more");
    if (moreBtn) {
      on(moreBtn, "click", (e) => {
        e.stopPropagation();
        setMore($("more-menu").hidden);
      });
    }
    document.addEventListener("click", (e) => {
      const menu = $("more-menu");
      if (!menu || menu.hidden || menu.contains(e.target)) return;
      if (moreBtn && moreBtn.contains(e.target)) return;
      setMore(false);
    });

    // prompts and context
    on($("pe-mode-edit"), "click", () => setMode("edit"));
    on($("pe-mode-compare"), "click", () => setMode("compare"));
    on($("pe-text"), "input", () => {
      const sel = selectedPrompt();
      dirty = !!sel && $("pe-text").value !== sel.text;
      $("pe-error").hidden = true;
      renderEditor();
    });
    on($("pe-text"), "keydown", (e) => {
      if ((e.metaKey || e.ctrlKey) && !e.altKey && String(e.key).toLowerCase() === "s" && dirty) {
        e.preventDefault();
        return savePrompt();
      }
    });
    on($("pe-save"), "click", () => savePrompt());
    on($("pe-reset"), "click", () => resetPrompt());
    on($("lt-img"), "error", () => { $("lt-img").hidden = true; });
    for (const [btn, src] of [["lt-copy-system", "lt-system"], ["lt-copy-user", "lt-user"]]) {
      on($(btn), "click", async (e) => {
        // The button sits inside <summary>: keep the click from toggling the section.
        e.preventDefault();
        e.stopPropagation();
        try {
          await navigator.clipboard.writeText($(src).textContent);
          toast("Copied", "ok");
        } catch (err) {
          toast("Copy failed", "err");
        }
      });
    }

    // runs and games
    on($("rescan"), "click", () => loadGames(true));
    on($("newrun"), "submit", async (e) => {
      e.preventDefault();
      const switchNow = $("rswitch").checked;
      setGameFormEnabled(false);
      const res = await post("/runs", {
        game: $("rgame").value,
        name: $("rname").value,
        switch: switchNow,
      });
      setGameFormEnabled(gamesUsable);
      if (!res.ok) {
        toast(res.error, "err");
        return;
      }
      $("rname").value = "";
      const created = res.data && res.data.run ? res.data.run.name : "";
      toast(switchNow ? "Switching — back in about a minute" : "Created " + created, "ok");
      run("runs", true);
    });
  }

  function init() {
    const input = $("chat-input");
    input.value = storeGet(DRAFT_KEY) || "";
    sizeComposer();
    bind();
    setMode("edit");
    const hashPage = pageFromHash();
    selectTab(PAGES.includes(hashPage) ? hashPage : storeGet(TAB_KEY) || "live", true);
    if (location.hash !== "#/" + currentTab) history.replaceState(null, "", "#/" + currentTab);
    loadModels("load").catch(report);
    run("loaded", true);
    loadGames(false);
    loadPrompts().catch(report);
    if (currentTab === "prompts") run("lastturn", true);
    run("status", true);
    run("chat", true);
    run("events", true);
    run("notebook", true);
    run("progress", true);
    run("progresshist", true);
    run("runs", true);
    startTimers();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
