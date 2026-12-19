"use strict";
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const S = { agents: [], tasks: [], task: null, after: 0, live: null, es: null, drawer: null };
const STATUS = { queued: "Starting", running: "Running", done: "Done", failed: "Failed", stopped: "Stopped", interrupted: "Interrupted" };
const STATE = { sending: "Sending", working: "Working", answered: "Answered", failed: "Not reached", skipped: "Left out" };

async function api(path, body) {
  const r = await fetch(path, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (r.status === 401) { location.href = "login"; throw new Error("signed out"); }
  if (!r.ok) throw new Error((await r.text()).slice(0, 200));
  return r.json();
}

// A small, safe markdown: headings, bold, italics, code, links, lists.
function md(text) {
  const inline = (s) => esc(s)
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>")
    .replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<i>$2</i>")
    .replace(/\[([^\]]+)\]\((https?:[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>')
    .replace(/(^|[\s(])(https?:\/\/[^\s<)]+)/g, '$1<a href="$2" target="_blank" rel="noopener">$2</a>');
  const out = []; let list = null;
  for (const line of String(text || "").split("\n")) {
    const li = line.match(/^\s*(?:[-*•]|\d+[.)])\s+(.*)/);
    if (li) { if (!list) { list = []; out.push(list); } list.push(inline(li[1])); continue; }
    list = null;
    const h = line.match(/^(#{1,4})\s+(.*)/);
    if (h) out.push(`<h4>${inline(h[2])}</h4>`);
    else if (line.trim()) out.push(`<p>${inline(line)}</p>`);
  }
  return out.map((x) => Array.isArray(x) ? `<ul>${x.map((i) => `<li>${i}</li>`).join("")}</ul>` : x).join("");
}
const ago = (ts) => { const s = Math.max(0, Date.now() / 1000 - ts); return s < 60 ? "just now" : s < 3600 ? `${Math.round(s / 60)} min ago` : s < 86400 ? `${Math.round(s / 3600)} h ago` : new Date(ts * 1000).toLocaleDateString(); };
// The initial in an agent's colour: black or white, whichever reads better on it.
function ink(hex) {
  const m = /^#?([0-9a-f]{6})$/i.exec(hex || ""); if (!m) return "#fff";
  const [r, g, b] = [0, 2, 4].map((i) => { const v = parseInt(m[1].slice(i, i + 2), 16) / 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; });
  const L = 0.2126 * r + 0.7152 * g + 0.0722 * b;
  return (1.05 / (L + 0.05)) >= ((L + 0.05) / 0.05) ? "#fff" : "#111";
}
const logoUrl = (a) => `api/agents/${encodeURIComponent(a.key)}/logo`;
// The agent's logo, on its colour with its initial until the logo loads (or when it has none).
const dot = (a) => `<span class="dot" style="background:${esc(a.color || "#64748b")};color:${ink(a.color || "#64748b")}"><b>${esc((a.name || "?")[0])}</b>`
  + `<img src="${logoUrl(a)}" alt="" loading="lazy" onload="this.parentNode.classList.add('has-logo')" onerror="this.remove()"></span>`;
const cap = (s) => (s ? s[0].toUpperCase() + s.slice(1) : "");
function setText(el, t) { if (el.textContent !== t) el.textContent = t; }
const agentOf = (k) => S.agents.find((a) => a.key === k) || { key: k, name: k, color: "#64748b" };
function setHTML(el, html) { if (el.dataset.sig !== html) { el.innerHTML = html; el.dataset.sig = html; } }

// ---------- agents
async function loadAgents() {
  const d = await api("api/agents");
  S.agents = d.agents; S.catalog = d.catalog;
  $("logout").hidden = d.auth === "proxy";
  setText($("model-chip"), d.model.provider === "none" ? "No summary model" : `Answers by ${d.model.model}`);
  const ready = S.agents.filter((a) => a.ready).length;
  setText($("ready-count"), S.agents.length ? `${ready} of ${S.agents.length} ready` : "");
  setHTML($("agents"), S.agents.map((a) => `<li data-key="${esc(a.key)}" title="${esc(a.detail || "")}">${dot(a)}
    <span class="nm">${esc(a.name)}</span><span class="st ${a.task ? "run" : a.ready ? "ok" : "warn"}">${esc(a.task ? "Working" : a.ready ? "Ready" : cap(a.state))}</span>
    <button class="icon sm" data-open="${esc(a.key)}" type="button" aria-label="Open ${esc(a.name)}'s window">&#9655;</button></li>`).join("")
    || `<li class="muted small">No agents yet. Add Muse, Dots, Grok Bot, Instinct and more.</li>`);
  renderTeam();
  if (!S.task) renderEmpty();
  if (S.drawer && !$("drawer").hidden) setupState(agentOf(S.drawer));
}
$("agents").addEventListener("click", (e) => { const li = e.target.closest("[data-key]"); if (li) openDrawer(li.dataset.key); });

$("add-agent").addEventListener("click", () => {
  $("presets").innerHTML = (S.catalog || []).map((p) => `<button class="preset" type="button" data-preset="${esc(p.key)}">${dot(p)}<span><b>${esc(p.name)}</b><small class="muted">${esc(p.maker)}</small></span></button>`).join("")
    || `<p class="muted small">All the agents Master Agent knows are added.</p>`;
  $("add-home").value = ""; $("add-name").value = "";
  $("add-dialog").showModal();
});
$("presets").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-preset]"); if (!b) return;
  $("add-dialog").close(); const a = await api("api/agents", { preset: b.dataset.preset }); await loadAgents(); openDrawer(a.key);
});
$("add-go").addEventListener("click", async (e) => {
  if (!$("add-home").value.trim()) return;
  e.preventDefault(); $("add-dialog").close();
  const a = await api("api/agents", { home: $("add-home").value.trim(), name: $("add-name").value.trim() }); await loadAgents(); openDrawer(a.key);
});

// ---------- the live window (sign in here)
function openDrawer(key) {
  const a = agentOf(key); S.drawer = key;
  $("drawer-title").textContent = a.name; $("drawer-state").textContent = a.ready ? "Ready" : a.detail || a.state || "";
  $("nav-url").value = a.home || "";
  renderSetup(a);
  startViewer(key);
  $("drawer").hidden = false; $("viewer").focus();
}
function setupState(a) {
  $("setup").classList.toggle("done", !!a.ready);
  setText($("setup-h"), a.ready ? `${a.name} is connected` : `Connect ${a.name}`);
  setText($("setup-state"), a.ready ? (a.detail || "") : (a.detail ? `Now: ${a.detail}` : ""));
  setText($("drawer-state"), a.ready ? "Ready" : a.detail || cap(a.state) || "");
}
// How to connect the agent, and its settings (the app's path, the number to message).
function renderSetup(a) {
  setupState(a);
  $("setup-steps").innerHTML = (a.steps || []).map((t) => `<li>${esc(t)}</li>`).join("");
  const fields = a.fields || [];
  $("setup-form").hidden = !fields.length;
  $("setup-fields").innerHTML = fields.map((f) => {
    const v = (a.settings || {})[f.key] || "";
    const input = f.options
      ? `<select name="${esc(f.key)}">${f.options.map((o) => `<option value="${esc(o)}"${o === v ? " selected" : ""}>${esc(cap(o === "whatsapp" ? "WhatsApp" : o))}</option>`).join("")}</select>`
      : `<input name="${esc(f.key)}" value="${esc(v)}" placeholder="${esc(f.placeholder || "")}" autocomplete="off">`;
    return `<label>${esc(f.label)}${input}</label>`;
  }).join("");
  setText($("setup-msg"), "");
}
$("setup-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const key = S.drawer; if (!key) return;
  const body = Object.fromEntries(new FormData($("setup-form")).entries());
  try {
    const a = await api(`api/agents/${encodeURIComponent(key)}/settings`, body);
    setText($("setup-msg"), "Saved. Starting its window...");
    S.agents = S.agents.map((x) => (x.key === key ? { ...x, ...a } : x));
    setTimeout(() => { if (S.drawer === key) startViewer(key); }, 2500);
  } catch (err) { setText($("setup-msg"), String(err.message || err)); }
});

// The live picture streams; behind a proxy that holds streams back, it falls back to single frames.
let frameTimer = null;
function startViewer(key) {
  const img = $("viewer-img");
  clearTimeout(frameTimer);
  img.src = `api/agents/${encodeURIComponent(key)}/live.mjpg?t=${Date.now()}`;
  frameTimer = setTimeout(() => { if (S.drawer === key && !img.naturalWidth) pollFrames(key); }, 4000);
}
async function pollFrames(key) {
  const img = $("viewer-img");
  while (S.drawer === key && !$("drawer").hidden) {
    try {
      const r = await fetch(`api/agents/${encodeURIComponent(key)}/frame.jpg?t=${Date.now()}`, { cache: "no-store" });
      if (r.ok) { const url = URL.createObjectURL(await r.blob()); const old = img.src; img.src = url; if (old.startsWith("blob:")) URL.revokeObjectURL(old); }
    } catch (e) { /* the next frame tries again */ }
    await new Promise((res) => setTimeout(res, 700));
  }
}
function closeDrawer() { clearTimeout(frameTimer); $("viewer-img").src = "data:,"; $("drawer").hidden = true; S.drawer = null; loadAgents(); }
$("drawer-close").addEventListener("click", closeDrawer);
$("drawer").addEventListener("click", (e) => { if (e.target === $("drawer")) closeDrawer(); });
const send = (ev) => S.drawer && api(`api/agents/${encodeURIComponent(S.drawer)}/input`, ev).catch(() => {});
function at(e) { const r = $("viewer-img").getBoundingClientRect(); return { nx: (e.clientX - r.left) / r.width, ny: (e.clientY - r.top) / r.height }; }
$("viewer-img").addEventListener("click", (e) => { $("viewer").focus(); send({ type: "click", ...at(e) }); });
$("viewer-img").addEventListener("dblclick", (e) => send({ type: "dblclick", ...at(e) }));
$("viewer").addEventListener("wheel", (e) => { e.preventDefault(); send({ type: "scroll", dy: e.deltaY, ...at(e) }); }, { passive: false });
$("viewer").addEventListener("keydown", (e) => {
  if (e.key === "Escape" && !e.ctrlKey) { closeDrawer(); return; }
  e.preventDefault();
  if (e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) send({ type: "text", text: e.key });
  else send({ type: "key", key: e.key, ctrl: e.ctrlKey, alt: e.altKey, shift: e.shiftKey, meta: e.metaKey });
});
$("viewer").addEventListener("paste", (e) => { e.preventDefault(); send({ type: "text", text: e.clipboardData.getData("text") }); });
$("nav-back").addEventListener("click", () => api(`api/agents/${S.drawer}/navigate`, { action: "back" }));
$("nav-reload").addEventListener("click", () => api(`api/agents/${S.drawer}/navigate`, { action: "reload" }));
$("nav-form").addEventListener("submit", (e) => { e.preventDefault(); api(`api/agents/${S.drawer}/navigate`, { url: $("nav-url").value }); $("viewer").focus(); });
$("agent-remove").addEventListener("click", async () => {
  if (!confirm(`Remove ${agentOf(S.drawer).name}? Its browser profile stays on disk.`)) return;
  await api(`api/agents/${S.drawer}/remove`, {}); closeDrawer();
});

// ---------- your agents: each one idles, works at its laptop, catches the task and jumps when it answers
const firstLine = (t) => (String(t || "").split("\n").map((l) => l.replace(/^[#>*\-\s]+/, "").replace(/\*\*/g, "").trim()).find((l) => l.length > 2) || "").slice(0, 140);
function pulse(el, cls, ms) { el.classList.remove(cls); void el.offsetWidth; el.classList.add(cls); clearTimeout(el["_" + cls]); el["_" + cls] = setTimeout(() => el.classList.remove(cls), ms); }
function teamState(a, L) {
  if (L && L.state !== "skipped") {
    if (L.extras) return { cls: "needs", label: "Needs you" };
    if (L.state === "sending") return { cls: "working", label: "Getting it" };
    if (L.state === "working") return { cls: "working", label: L.busy ? "Writing" : "Thinking", writing: !!L.busy };
    if (L.state === "answered") return { cls: "idle", label: "Answered" };
    if (L.state === "failed") return { cls: "off", label: "Not reached" };
  }
  if (a.task) return { cls: "working", label: "Working" };
  if (!a.ready) return { cls: "off", label: cap(a.state || "offline") };
  return { cls: "idle", label: "Ready" };
}
const SEEN = {};
function renderTeam() {
  const roster = $("team"), keys = new Set(S.agents.map((a) => a.key));
  roster.querySelectorAll("[data-agent]").forEach((el) => { if (!keys.has(el.dataset.agent)) el.remove(); });
  const live = S.live && S.task ? S.live.agents : {};
  let talking = false, busy = false;
  S.agents.forEach((a, i) => {
    let el = roster.querySelector(`[data-agent="${CSS.escape(a.key)}"]`);
    if (!el) {
      el = document.createElement("button");
      el.type = "button"; el.className = "team-agent"; el.dataset.agent = a.key;
      el.style.setProperty("--phase", `${-i * .37}s`);
      el.innerHTML = `<span class="bubble" aria-hidden="true"><span class="b-text"></span><span class="b-typing"><i></i><i></i><i></i></span></span>
        <span class="team-scene" aria-hidden="true"><i class="team-shadow"></i><i class="team-ring"></i>
          <span class="team-body"><span class="team-face"><img src="${logoUrl(a)}" alt="" onerror="this.hidden=true"><span>${esc((a.name || "?")[0])}</span></span></span>
          <span class="team-laptop"><i></i></span><span class="team-typing"><i></i><i></i><i></i></span><i class="team-mail"></i></span>
        <strong class="team-name"></strong><span class="team-status"></span>`;
      roster.appendChild(el);
    }
    const L = live[a.key], st = teamState(a, L);
    el.dataset.state = st.cls; el.style.setProperty("--c", a.color || "#64748b");
    el.classList.toggle("writing", !!st.writing);
    el.classList.toggle("in-task", !!(L && L.state !== "skipped"));
    el.classList.toggle("dim", !!(S.task && S.live && (!L || L.state === "skipped")));
    setText(el.querySelector(".team-name"), a.name);
    setText(el.querySelector(".team-status"), st.label);
    if (st.cls === "working") busy = true;
    // What it said in the open task, or that it is writing now.
    const said = L ? firstLine(L.text) : "", typing = st.cls === "working" && !said;
    const bubble = el.querySelector(".bubble");
    bubble.classList.toggle("on", !!said || typing); bubble.classList.toggle("typing", typing);
    setText(el.querySelector(".b-text"), said);
    if (said || typing) talking = true;
    // A task arriving drops an envelope in; the first words and the finished answer make it jump.
    const prev = SEEN[a.key] || {}, now = { task: S.task, state: L && L.state, said: !!said };
    if (prev.task === S.task && L) {
      if (now.state === "sending" && prev.state !== "sending") pulse(el, "got-mail", 2400);
      if ((now.said && !prev.said) || (now.state === "answered" && prev.state !== "answered")) { pulse(el, "replied", 1500); pulse(bubble, "pop", 700); }
    }
    SEEN[a.key] = now;
    el.title = said ? `${a.name}: ${said}` : `${a.name}: ${st.label}`;
    el.setAttribute("aria-label", `Open ${a.name}'s window, ${st.label}`);
  });
  const rows = Math.max(1, Math.ceil(S.agents.length / 4));
  roster.style.setProperty("--cols", Math.max(1, Math.ceil(S.agents.length / rows)));
  roster.classList.toggle("talking", talking);
  $("brand").classList.toggle("busy", busy);
  $("team").closest(".team").hidden = !S.agents.length;
}
$("team").addEventListener("click", (e) => { const b = e.target.closest("[data-agent]"); if (b) openDrawer(b.dataset.agent); });
document.addEventListener("visibilitychange", () => document.documentElement.toggleAttribute("data-page-hidden", document.hidden));

// ---------- tasks
async function loadTasks() {
  const d = await api("api/tasks"); S.tasks = d.tasks;
  setHTML($("tasks"), S.tasks.map((t) => `<li data-id="${t.id}" class="${t.id === S.task ? "on" : ""}">
    <span class="nm">${esc(t.title)}</span><span class="st ${t.live ? "run" : t.status}">${t.live ? "Running" : esc(STATUS[t.status] || t.status)}</span></li>`).join("")
    || `<li class="muted small">Nothing yet.</li>`);
}
$("tasks").addEventListener("click", (e) => { const li = e.target.closest("[data-id]"); if (li) go(li.dataset.id); });
$("new-task").addEventListener("click", () => { go(""); $("task-text").focus(); });

function go(id) { const h = id ? `#task=${id}` : ""; if (location.hash !== h) history.pushState(null, "", h || location.pathname); route(); }
function route() {
  const m = location.hash.match(/task=([a-f0-9]+)/);
  const id = m ? m[1] : null;
  if (id !== S.task) {
    S.task = id; S.after = 0; S.live = null;
    $("events").innerHTML = ""; $("grid").innerHTML = ""; $("answer-body").innerHTML = ""; $("grid").dataset.sig = ""; $("answer-body").dataset.sig = "";
    if (S.es) { S.es.close(); S.es = null; }
  }
  $("task").hidden = !id; $("empty").hidden = !!id;
  document.body.classList.remove("rail-open");
  if (id) { pollTask(); openLive(id); } else renderEmpty();
  renderTeam();
  loadTasks();
}
window.addEventListener("popstate", route);

function renderEmpty() {
  const ready = S.agents.filter((a) => a.ready);
  setHTML($("empty"), !S.agents.length
    ? `<h2>Add your agents</h2><p class="muted">Add Muse, Dots, Grok Bot, Instinct, Poke, Cue or Gemini Spark from <b>Agents</b>, then connect each one with your own account in its window. Every task you write goes to all of them at once.</p>`
    : `<h2>${ready.length} of ${S.agents.length} agents ready</h2><p class="muted">${ready.length ? "Write above: every ready agent gets the task at once, and their answers stream in here." : "Open each agent's window from the list and follow its steps to connect it."}</p>`);
}

function openLive(id) {
  const es = new EventSource(`api/tasks/${id}/live`); S.es = es;
  es.onmessage = (ev) => { if (S.task === id) { S.live = JSON.parse(ev.data); renderLive(); } };
  es.addEventListener("end", () => { es.close(); if (S.es === es) S.es = null; setTimeout(pollTask, 150); });
}

let polling = false;
async function pollTask() {
  if (!S.task || polling) return; polling = true;
  const id = S.task;
  try {
    const d = await api(`api/tasks/${id}?after=${S.after}`);
    if (S.task !== id) return;
    const t = d.task;
    setText($("task-title"), t.title);
    const st = t.live ? "running" : t.status;
    $("task-status").className = `status ${st}`; setText($("task-status"), STATUS[st] || st);
    setText($("task-time"), ago(t.created));
    $("task-stop").hidden = !t.live;
    for (const e of d.events) {
      const li = document.createElement("li");
      li.innerHTML = `<time>${new Date(e.ts * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}</time> <b>${esc(e.agent ? agentOf(e.agent).name : "")}</b> ${esc({ to_agent: "got", from_agent: "answered", note: "", error: "", status: "", result: "Answer" }[e.kind] ?? e.kind)} <span>${esc(e.text.slice(0, 300))}</span>`;
      $("events").appendChild(li); S.after = e.id;
    }
    if (d.view && (!S.live || d.view.version > S.live.version)) { S.live = d.view; renderLive(); }
    if (!d.view && !t.live) renderDone(t);
  } catch (e) { console.warn(e); } finally { polling = false; }
}

function renderLive() {
  const L = S.live; if (!L) return;
  const ags = Object.entries(L.agents).filter(([, a]) => a.state !== "skipped");
  const done = ags.filter(([, a]) => a.state === "answered").length;
  setText($("answer-label"), L.summary_state === "final" ? "Answer" : "Answer so far");
  setText($("answer-count"), `${done} of ${ags.length} answered`);
  $("answer-typing").hidden = L.summary_state !== "writing";
  $("answer").className = `answer ${L.summary_state === "final" ? "final" : "live"}`;
  setHTML($("answer-body"), L.summary ? md(L.summary) : `<p class="muted">${ags.length ? "Waiting for the first answer" : "No agent took this task"}</p>`);
  const cards = Object.entries(L.agents).map(([k, a]) => {
    const ag = agentOf(k), working = a.state === "working" && a.busy;
    return `<article class="card ${esc(a.state)}"><div class="card-head">${dot(ag)}<b>${esc(a.name)}</b>
      <span class="st ${esc(a.extras ? "needs" : a.state)}">${esc(a.extras ? "Needs you" : working ? "Writing" : STATE[a.state] || a.state)}</span>
      <button class="icon sm" data-open="${esc(k)}" type="button" aria-label="Open ${esc(a.name)}'s window">&#9655;</button></div>
      ${a.error ? `<p class="muted small">${esc(a.error)}</p>` : ""}${a.extras ? `<p class="ask">${esc(a.extras)}. <button class="btn sm" data-open="${esc(k)}" type="button">Open its window</button></p>` : ""}
      <div class="md card-body">${a.text ? md(a.text) : ""}</div></article>`;
  }).join("");
  setHTML($("grid"), cards);
  balanceGrid();
  renderTeam();
  $("grid").querySelectorAll(".card-body").forEach((b) => { if (b.scrollHeight - b.scrollTop - b.clientHeight < 80) b.scrollTop = b.scrollHeight; });
}
function renderDone(t) {
  if (S.live) return;
  const st = t.state || {};
  S.live = { version: 0, summary: t.result || "", summary_state: "final", finished: true,
    agents: Object.fromEntries(Object.entries(st.agents || {}).map(([k, a]) => [k, { name: agentOf(k).name, state: a.state, text: (a.answer || []).join("\n\n"), busy: false, error: a.error || "" }])) };
  renderLive();
}
// As many columns as fit, but never one card alone on the last row.
function balanceGrid() {
  const g = $("grid"), n = g.children.length, w = g.clientWidth;
  if (!n || !w) return;
  const fit = Math.max(1, Math.floor((w + 12) / 312));
  const cols = [fit, fit + 1, fit - 1, fit - 2].find((k) => k >= 1 && (w - 12 * (k - 1)) / k >= 240 && (n <= k || n % k !== 1 || k === 1)) || fit;
  const v = fit === 1 ? "" : `repeat(${cols}, minmax(0, 1fr))`;
  if (g.style.gridTemplateColumns !== v) g.style.gridTemplateColumns = v;
}
window.addEventListener("resize", balanceGrid);
$("grid").addEventListener("click", (e) => { const b = e.target.closest("[data-open]"); if (b) openDrawer(b.dataset.open); });

function wire(form, ta, fn) {
  form.addEventListener("submit", async (e) => { e.preventDefault(); const v = ta.value.trim(); if (!v) return; ta.value = ""; try { await fn(v); } catch (err) { ta.value = v; alert(err.message); } });
  ta.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); form.requestSubmit(); } });
}
wire($("task-form"), $("task-text"), async (text) => { const d = await api("api/tasks", { text }); go(d.id); });
wire($("note-form"), $("note-text"), async (text) => { const d = await api(`api/tasks/${S.task}/reply`, { text }); if (!d.live) { S.live = null; openLive(S.task); } pollTask(); });
$("task-stop").addEventListener("click", async () => { await api(`api/tasks/${S.task}/stop`, {}); setTimeout(pollTask, 300); });

// ---------- advisor
let advTimer = null;
async function loadAdvisor() {
  const d = await api(`api/advisor?q=${encodeURIComponent($("adv-q").value)}&kind=${encodeURIComponent($("adv-kind").value)}`);
  setHTML($("adv-table").tBodies[0], d.entries.map((e) => `<tr data-id="${e.id}"><td class="t" title="${esc(e.body.slice(0, 400))}">${esc(e.title)}${e.has_secret ? ' <span class="chip">secret</span>' : ""}</td>
    <td>${esc(e.kind)}</td><td class="t">${esc(e.tags)}</td><td>${esc(e.author)}</td><td class="num">${ago(e.updated)}</td></tr>`).join("")
    || `<tr><td colspan="5" class="muted">Nothing here yet. Add what your agents should know, or give them a token so they save it themselves.</td></tr>`);
  setHTML($("tok-table").tBodies[0], d.tokens.map((t) => `<tr><td>${esc(t.label)}</td><td><code>${esc(t.token)}</code></td>
    <td>${t.can_write ? "Read and save" : "Read"}${t.can_secrets ? ", secrets" : ""}</td><td class="num">${t.last_used ? ago(t.last_used) : "Never"}</td>
    <td><button class="btn ghost sm" data-revoke="${esc(t.id)}" type="button">Revoke</button></td></tr>`).join("")
    || `<tr><td colspan="5" class="muted">No agent has access yet.</td></tr>`);
}
$("adv-q").addEventListener("input", () => { clearTimeout(advTimer); advTimer = setTimeout(loadAdvisor, 250); });
$("adv-kind").addEventListener("change", loadAdvisor);
$("adv-new").addEventListener("click", () => openEntry(null));
$("adv-table").addEventListener("click", async (e) => { const tr = e.target.closest("tr[data-id]"); if (tr) openEntry(await api(`api/advisor/${tr.dataset.id}`)); });
function openEntry(e) {
  S.entry = e ? e.id : null;
  $("entry-h").textContent = e ? "Entry" : "New entry";
  $("e-kind").value = e ? e.kind : "note"; $("e-title").value = e ? e.title : ""; $("e-body").value = e ? e.body : "";
  $("e-tags").value = e ? e.tags : ""; $("e-secret").value = e && e.secret ? e.secret : ""; $("e-del").hidden = !e;
  $("entry-dialog").showModal();
}
$("entry-dialog").addEventListener("close", async () => {
  if ($("entry-dialog").returnValue !== "default") return;
  await api("api/advisor", { id: S.entry, kind: $("e-kind").value, title: $("e-title").value, body: $("e-body").value, tags: $("e-tags").value, secret: $("e-secret").value });
  loadAdvisor();
});
$("e-del").addEventListener("click", async () => { if (!confirm("Delete this entry?")) return; await api(`api/advisor/${S.entry}/delete`, {}); $("entry-dialog").close(); loadAdvisor(); });
$("tok-new").addEventListener("click", () => { $("t-out").hidden = true; $("t-go").hidden = false; $("t-label").value = ""; $("token-dialog").showModal(); });
$("t-go").addEventListener("click", async () => {
  const d = await api("api/advisor-tokens", { label: $("t-label").value || "agent", can_write: $("t-write").checked, can_secrets: $("t-secrets").checked });
  $("t-mcp").value = d.mcp; $("t-web").value = d.web; $("t-out").hidden = false; $("t-go").hidden = true; loadAdvisor();
});
$("tok-table").addEventListener("click", async (e) => { const b = e.target.closest("[data-revoke]"); if (b && confirm("Revoke this token?")) { await api(`api/advisor-tokens/${b.dataset.revoke}/revoke`, {}); loadAdvisor(); } });

// ---------- views
document.querySelectorAll(".tab").forEach((b) => b.addEventListener("click", () => {
  document.querySelectorAll(".tab").forEach((x) => x.classList.toggle("on", x === b));
  $("view-tasks").hidden = b.dataset.view !== "tasks"; $("view-advisor").hidden = b.dataset.view !== "advisor";
  if (b.dataset.view === "advisor") loadAdvisor();
}));
$("rail-toggle").addEventListener("click", () => document.body.classList.toggle("rail-open"));

function every(fn, ms) { const tick = async () => { if (!document.hidden) { try { await fn(); } catch (e) { console.warn(e); } } setTimeout(tick, ms()); }; setTimeout(tick, ms()); }
loadAgents().then(route);
every(loadAgents, () => 5000);
every(loadTasks, () => 5000);
every(pollTask, () => (S.task ? 1500 : 60000));
