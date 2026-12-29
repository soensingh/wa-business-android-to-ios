"use strict";
// Renders the guided steps sent by the local wamigrate server. All text is inserted with textContent.
const TOKEN = new URLSearchParams(location.search).get("t") || "";
const $ = (s) => document.querySelector(s);
const el = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) appendText(e, text);
  return e;
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

let since = 0, pver = -1, steps = [], done = new Set(), current = null, status = "idle";
let started = false, logBox = null, prompt = null;

function appendText(node, text) {
  // plain text with clickable https:// links
  const parts = String(text).split(/(https?:\/\/[^\s)]+)/g);
  for (const p of parts) {
    if (/^https?:\/\//.test(p)) {
      const a = document.createElement("a");
      a.href = p; a.textContent = p; a.target = "_blank"; a.rel = "noopener";
      node.appendChild(a);
    } else if (p) {
      node.appendChild(document.createTextNode(p));
    }
  }
}

async function api(path, body) {
  const opts = { headers: { "X-Token": TOKEN, "Content-Type": "application/json" } };
  if (body !== undefined) { opts.method = "POST"; opts.body = JSON.stringify(body); }
  const r = await fetch(path, opts);
  if (!r.ok) throw new Error(String(r.status));
  return r.json();
}

// ---------- layout helpers ----------
function setHeader(kicker, title) { $("#kicker").textContent = kicker; $("#title").textContent = title; }
function add(node) { $("#content").appendChild(node); scrollDown(); return node; }
function clearContent() { $("#content").replaceChildren(); logBox = null; }
function clearActions() { $("#actions").replaceChildren(); prompt = null; }
function scrollDown() { const s = $("#scroll"); s.scrollTop = s.scrollHeight; }
function setProgress(text) {
  $("#ptext").textContent = text || "";
  $("#progress").classList.toggle("hidden", !text || !!prompt);
  if (text) scrollDown();
}

function renderSidebar() {
  const ol = $("#steps");
  if (ol.children.length !== steps.length) {
    ol.replaceChildren(...steps.map(([sid, title]) => { const li = el("li", "", title); li.dataset.sid = sid; return li; }));
  }
  for (const li of ol.children) {
    li.classList.toggle("done", done.has(li.dataset.sid));
    li.classList.toggle("current", li.dataset.sid === current && status === "running" && !done.has(li.dataset.sid));
  }
}

// ---------- events from the server ----------
function handle(e) {
  switch (e.type) {
    case "reset":
      clearContent(); clearActions(); current = null;
      setHeader("Welcome", "Move WhatsApp Business to your iPhone");
      break;
    case "welcome":
      $("#version").textContent = "v" + e.version; $("#work").textContent = e.work;
      break;
    case "overview":
      setHeader("Welcome back", "Continuing where you left off");
      add(el("p", "", "Your progress is saved. Picking up with the next step…"));
      break;
    case "step":
      clearContent(); current = e.sid;
      setHeader(`Step ${e.index} of ${e.total}`, e.title);
      $("#pause").classList.toggle("hidden", status !== "running");
      break;
    case "step_done": done.add(e.sid); break;
    case "text": add(el("p", "", e.msg)); break;
    case "instructions": {
      const c = el("div", "card");
      if (e.title) c.appendChild(el("h3", "", e.title));
      const ol = el("ol");
      for (const item of e.items) ol.appendChild(el("li", "", item));
      c.appendChild(ol); add(c);
      break;
    }
    case "status": {
      const icons = { ok: "✓", info: "•", warn: "!", error: "✕" };
      const d = el("div", "status " + e.level);
      d.appendChild(el("span", "ic", icons[e.level] || "•"));
      d.appendChild(el("span", "", e.msg));
      add(d);
      break;
    }
    case "log": {
      if (!logBox) {
        const det = el("details", "logs");
        det.appendChild(el("summary", "", "Details"));
        logBox = el("pre"); det.appendChild(logBox); add(det);
      }
      logBox.textContent += e.line + "\n";
      logBox.scrollTop = logBox.scrollHeight;
      break;
    }
    case "prompt": showPrompt(e); break;
    case "prompt_update":
      if (prompt && prompt.id === e.id) { const m = $("#actions .msg"); if (m) m.textContent = e.message; }
      break;
    case "answered":
      if (prompt && prompt.id === e.id) clearActions();
      if (e.label && e.label !== "Found") add(el("div", "chip", e.label));
      break;
    case "finished":
      current = null;
      setHeader("All done", "Your chats are on the iPhone 🎉");
      break;
  }
}

// ---------- prompts ----------
function button(label, cls, onClick) {
  const b = el("button", cls, label); b.type = "button"; b.addEventListener("click", onClick); return b;
}
async function answer(value) {
  const id = prompt && prompt.id;
  $("#actions").querySelectorAll("button, input").forEach((x) => (x.disabled = true));
  try { await api("/api/answer", { id, value }); } catch (_) { /* the poll loop shows the problem */ }
}
async function stopNow() {
  try { await api("/api/stop", {}); } catch (_) {}
}

function showPrompt(e) {
  clearActions(); prompt = e; setProgress("");
  const box = $("#actions");
  if (e.kind === "pause") {
    box.append(button(e.label, "primary", () => answer(true)), button("Stop for now", "secondary", stopNow));
  } else if (e.kind === "confirm") {
    box.append(el("div", "q", e.question), button(e.yes, "primary", () => answer(true)),
               button(e.no, "secondary", () => answer(false)));
  } else if (e.kind === "secret") {
    const input = el("input"); input.type = "password"; input.autocomplete = "off"; input.spellcheck = false;
    const go = () => answer(input.value);
    input.addEventListener("keydown", (k) => { if (k.key === "Enter") go(); });
    const eye = button("Show", "secondary eye", () => {
      input.type = input.type === "password" ? "text" : "password";
      eye.textContent = input.type === "password" ? "Show" : "Hide";
    });
    const f = el("div", "field"); f.append(input, eye);
    box.append(el("label", "", e.label), f, button("OK", "primary", go), button("Stop for now", "secondary", stopNow));
    setTimeout(() => input.focus(), 50);
  } else if (e.kind === "type") {
    const input = el("input"); input.type = "text"; input.autocomplete = "off"; input.spellcheck = false;
    input.placeholder = e.word;
    const go = button("Start the restore", "danger", () => answer(input.value));
    go.disabled = true;
    input.addEventListener("input", () => (go.disabled = input.value !== e.word));
    input.addEventListener("keydown", (k) => { if (k.key === "Enter" && input.value === e.word) answer(input.value); });
    const f = el("div", "field"); f.append(input);
    box.append(el("label", "", e.label), f, go, button("Not now", "secondary", stopNow));
    setTimeout(() => input.focus(), 50);
  } else if (e.kind === "wait") {
    const w = el("div", "wait"); w.append(el("span", "spinner"), el("span", "msg", e.message));
    box.append(w, button("Stop for now", "secondary", stopNow));
  }
}

function setStatus(s, error) {
  const changed = s !== status;
  status = s;
  $("#pause").classList.toggle("hidden", s !== "running" || !current);
  if (!changed) return;
  if (s === "stopped") {
    clearActions(); setProgress("");
    add(el("div", "status info", "Paused. Your progress is saved; continue whenever you're ready."));
    $("#actions").append(button("Continue", "primary", start));
  } else if (s === "error") {
    clearActions(); setProgress("");
    const d = el("div", "status error"); d.append(el("span", "ic", "✕"), el("span", "", error || "Something went wrong."));
    add(d);
    $("#actions").append(button("Try again", "primary", start));
  } else if (s === "done") {
    clearActions(); setProgress("");
    $("#actions").append(el("div", "q", "You can close this window now."));
  }
}

async function start() {
  clearActions();
  try { await api("/api/start", {}); } catch (_) {}
}

// ---------- main loop ----------
async function loop() {
  for (;;) {
    try {
      const s = await api(`/api/poll?since=${since}&pver=${pver}`);
      $("#offline").classList.add("hidden");
      steps = s.steps; done = new Set(s.done);
      if (!$("#work").textContent) $("#work").textContent = s.work;
      if (!$("#version").textContent) $("#version").textContent = "v" + s.version;
      for (const e of s.events) { handle(e); since = e.i + 1; }
      if (s.pver !== pver) { pver = s.pver; setProgress(s.progress); }
      setStatus(s.status, s.error);
      renderSidebar();
      // only the content panel and the sidebar scroll; never let the page itself drift
      for (const n of [document.documentElement, document.body, $(".app"), $(".main")]) if (n.scrollTop) n.scrollTop = 0;
      if (s.status === "idle" && !started) { started = true; start(); }
    } catch (_) {
      $("#offline").classList.remove("hidden");
      await sleep(1500);
    }
  }
}
$("#pause").addEventListener("click", stopNow);
loop();
