// Local Agent on your phone: chat, hands-free voice, live camera, approvals, files and notifications.
// The agent runs on your PC; this page talks to it through the PC's private Tailscale address.
"use strict";

const $ = (id) => document.getElementById(id);
const S = { items: [], busy: false, status: "", pending: null, name: "Agent", model: "", vision: "",
            online: false, thinking: false };
const prefs = { get speak() { return localStorage.speak === "1"; }, set speak(v) { localStorage.speak = v ? "1" : "0"; } };
let es = null;
let installPrompt = null;

// ------------------------------------------------------------------ helpers
async function api(path, body) {
  const opts = body === undefined ? { credentials: "same-origin" }
    : { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body) };
  let r;
  try { r = await fetch(path, opts); } catch (e) { throw new Error("Can't reach your PC."); }
  let data = {};
  try { data = await r.json(); } catch (e) { /* not json */ }
  if (r.status === 401) { showPairing(); throw new Error("This phone isn't paired."); }
  if (!r.ok) throw new Error(data.error || `Error ${r.status}`);
  return data;
}

function toast(msg, ms = 3500) {
  const t = $("toast");
  t.textContent = msg;
  t.hidden = false;
  t.onclick = () => (t.hidden = true);
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (t.hidden = true), ms);
}

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function inline(s) {   // s is already escaped
  const codes = [];
  s = s.replace(/`([^`]+)`/g, (_, c) => { codes.push(c); return `\u0000${codes.length - 1}\u0000`; });
  s = s.replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>").replace(/(^|[^*\w])\*([^*\n]+)\*(?!\w)/g, "$1<i>$2</i>");
  s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
  s = s.replace(/(^|[\s(])(https?:\/\/[^\s<)]+)/g, '$1<a href="$2" target="_blank" rel="noopener">$2</a>');
  return s.replace(/\u0000(\d+)\u0000/g, (_, i) => `<code>${codes[+i]}</code>`);
}

// A small, safe Markdown renderer (everything is escaped first).
function md(text) {
  text = String(text || "").replace(/<think>[\s\S]*?(<\/think>|$)/g, "").trim();
  const lines = esc(text).split("\n");
  let html = "", list = null, para = [];
  const flush = () => {
    if (para.length) { html += `<p>${inline(para.join("<br>"))}</p>`; para = []; }
    if (list) { html += `</${list}>`; list = null; }
  };
  for (let i = 0; i < lines.length; i++) {
    const l = lines[i];
    if (l.startsWith("```")) {
      flush();
      const code = [];
      for (i++; i < lines.length && !lines[i].startsWith("```"); i++) code.push(lines[i]);
      html += `<pre><code>${code.join("\n")}</code></pre>`;
      continue;
    }
    let m;
    if ((m = l.match(/^(#{1,4})\s+(.*)/))) { flush(); html += `<h3>${inline(m[2])}</h3>`; continue; }
    if ((m = l.match(/^\s*[-*•]\s+(.*)/)) || (m = l.match(/^\s*\d+[.)]\s+(.*)/))) {
      const kind = /^\s*\d/.test(l) ? "ol" : "ul";
      if (para.length) { html += `<p>${inline(para.join("<br>"))}</p>`; para = []; }
      if (list !== kind) { if (list) html += `</${list}>`; html += `<${kind}>`; list = kind; }
      html += `<li>${inline(m[1])}</li>`;
      continue;
    }
    if (/^\s*\|.*\|\s*$/.test(l)) {   // tables: shown as plain rows
      flush();
      const rows = [];
      for (; i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i]); i++) {
        if (!/^\s*\|[\s:|-]+\|\s*$/.test(lines[i])) rows.push(lines[i].trim().slice(1, -1).split("|").map((c) => c.trim()).join("  ·  "));
      }
      i--;
      html += `<p>${rows.map(inline).join("<br>")}</p>`;
      continue;
    }
    if (!l.trim()) { flush(); continue; }
    if (list) { html += `</${list}>`; list = null; }
    para.push(l);
  }
  flush();
  return html;
}

function speakable(text) {
  return String(text || "").replace(/<think>[\s\S]*?(<\/think>|$)/g, "").replace(/```[\s\S]*?```/g, " (see the code on screen) ")
    .replace(/`([^`]+)`/g, "$1").replace(/https?:\/\/\S+/g, "a link").replace(/[*_#>|]/g, " ")
    .replace(/\p{Extended_Pictographic}/gu, "").replace(/\s+/g, " ").trim();
}

function speak(text, done) {
  const t = speakable(text);
  if (!t || !("speechSynthesis" in window)) { done && done(); return; }
  speechSynthesis.cancel();
  const u = new SpeechSynthesisUtterance(t);
  let finished = false;
  const end = () => { if (!finished) { finished = true; done && done(); } };
  u.onend = end;
  u.onerror = end;
  speechSynthesis.speak(u);
}

function deviceName() {
  const m = navigator.userAgent.match(/Android [\d.]+; ([^;)]+)/);
  return m ? m[1].replace(/ Build.*/, "").trim() : (navigator.platform || "Phone");
}

// ------------------------------------------------------------------ start-up and pairing
function showPairing(msg) {
  $("app").hidden = true;
  $("live").hidden = true;
  $("pairing").hidden = false;
  if (msg) $("pair-msg").textContent = msg;
  if (es) { es.close(); es = null; }
}

function showApp() {
  $("pairing").hidden = true;
  $("app").hidden = false;
}

async function start() {
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
  const code = new URLSearchParams(location.search).get("code");
  if (code) {
    try {
      await api("/api/pair", { code, name: deviceName() });
      history.replaceState(null, "", "/");
      toast("Connected ✔ — tip: ⋮ menu → Install app & notifications", 5000);
    } catch (e) {
      showPairing(e.message);
      return;
    }
  }
  showApp();
  try {
    applySnapshot(await api("/api/state"));
    connect();
  } catch (e) {
    if (!$("pairing").hidden) return;
    offline();
  }
  presence();
  updateMenu();
}

function offline() {
  S.online = false;
  setStatus("Can't reach your PC: it may be off or asleep, or Tailscale is off on this phone.", "bad");
  setTimeout(() => api("/api/state").then((s) => { applySnapshot(s); connect(); }).catch(offline), 8000);
}

function connect() {
  if (es) es.close();
  es = new EventSource("/api/events");
  es.onopen = () => { S.online = true; render(); };
  es.onmessage = (m) => apply(JSON.parse(m.data));
  es.onerror = () => {
    S.online = false;
    render();
    if (es.readyState === EventSource.CLOSED) { es = null; offline(); }
  };
}

// ------------------------------------------------------------------ state from the PC
function applySnapshot(s) {
  S.items = s.items || [];
  S.busy = !!s.busy;
  S.status = s.status || "";
  S.pending = s.pending || null;
  S.name = s.name || "Agent";
  S.model = s.model || "";
  S.vision = s.vision_model || "";
  S.online = true;
  view.reset();
  render();
}

function lastAssistant(create) {
  const last = S.items[S.items.length - 1];
  if (last && last.k === "assistant") return last;
  if (!create) return null;
  const it = { k: "assistant", text: "" };
  S.items.push(it);
  return it;
}

function apply(ev) {
  switch (ev.t) {
    case "snapshot": applySnapshot(ev); return;
    case "item": S.items.push(ev.item); S.thinking = false; break;
    case "token": {
      const it = lastAssistant(true);
      it.text += ev.text;
      it._v = (it._v || 0) + 1;
      S.thinking = false;
      if (talk.live) liveReply(it.text);
      break;
    }
    case "thinking": S.thinking = true; break;
    case "tool_end": {
      for (let i = S.items.length - 1; i >= 0; i--) {
        if (S.items[i].k === "tool") { S.items[i].result = ev.result; S.items[i]._v = (S.items[i]._v || 0) + 1; break; }
      }
      break;
    }
    case "status": S.status = ev.text; break;
    case "busy": S.busy = ev.on; if (!ev.on) { S.thinking = false; S.status = ""; } break;
    case "done": talk.replyDone(ev.text); break;
    case "approval":
      S.pending = ev.req;
      if (navigator.vibrate) navigator.vibrate([150, 80, 150]);
      talk.approvalAsked(ev.req);
      break;
    case "approval_done": if (S.pending && S.pending.id === ev.id) S.pending = null; break;
    case "reset": S.items = []; view.reset(); break;
  }
  render();
}

// ------------------------------------------------------------------ drawing
const view = {
  nodes: [],
  typing: null,
  reset() { this.nodes = []; $("chat").innerHTML = ""; this.typing = null; },
};

function itemHTML(it) {
  switch (it.k) {
    case "user": {
      const files = (it.files || []).map((f) => f.image
        ? `<a href="${esc(f.url)}" target="_blank"><img src="${esc(f.url)}" alt="${esc(f.name)}"></a>`
        : `<a href="${esc(f.url)}" target="_blank">📄 ${esc(f.name)}</a>`).join("");
      const from = it.from === "live" ? "📷 live" : it.from === "phone" ? "📱" : "🖥";
      return `<div><div class="from">${from}</div><div class="msg user">${esc(it.text)}` +
        (files ? `<div class="files">${files}</div>` : "") + `</div></div>`;
    }
    case "assistant":
      return it.text.trim() ? `<div class="msg assistant">${md(it.text)}</div>` : `<div></div>`;
    case "tool":
      return `<div class="tool"><details><summary>→ <b>${esc(it.name)}</b> ${it.result ? "✓" : "…"}</summary>` +
        `<div class="res">${esc(it.args)}${it.result ? "\n← " + esc(it.result) : ""}</div></details></div>`;
    case "image":
      return `<div class="media"><a href="${esc(it.url)}" target="_blank"><img src="${esc(it.url)}" alt="${esc(it.name)}"></a>` +
        `<a href="${esc(it.url)}" download="${esc(it.name)}">Download ${esc(it.name)}</a></div>`;
    case "video":
      return `<div class="media"><video controls playsinline preload="metadata" src="${esc(it.url)}"` +
        (it.poster ? ` poster="${esc(it.poster)}"` : "") + `></video>` +
        `<a href="${esc(it.url)}" download="${esc(it.name)}">Download ${esc(it.name)}</a></div>`;
    case "note": return `<div class="note">${esc(it.text)}</div>`;
    case "error": return `<div class="error">⚠ ${esc(it.text)}</div>`;
  }
  return "<div></div>";
}

let renderQueued = false;
function render() {
  if (renderQueued) return;
  renderQueued = true;
  requestAnimationFrame(() => { renderQueued = false; draw(); });
}

function draw() {
  const chat = $("chat");
  const near = chat.scrollHeight - chat.scrollTop - chat.clientHeight < 120;
  if (!S.items.length) {
    view.nodes = [];
    chat.innerHTML = `<div class="welcome">Ask ${esc(S.name)} anything.<br>Tap 🎤 to talk hands-free, or 📷 Live to show it what you're doing.</div>`;
    view.typing = null;
  } else {
    if (chat.querySelector(".welcome")) { chat.innerHTML = ""; view.nodes = []; view.typing = null; }
    if (!view.typing) { view.typing = document.createElement("div"); view.typing.className = "typing"; chat.appendChild(view.typing); }
    S.items.forEach((it, i) => {   // only redraw what changed, so videos keep playing
      const n = view.nodes[i];
      if (n && n.item === it && n.v === (it._v || 0)) return;
      const box = document.createElement("div");
      box.innerHTML = itemHTML(it);
      const el = box.firstElementChild;
      if (n) chat.replaceChild(el, n.el); else chat.insertBefore(el, view.typing);
      view.nodes[i] = { item: it, v: it._v || 0, el };
    });
    while (view.nodes.length > S.items.length) view.nodes.pop().el.remove();
    const show = S.busy && !S.pending;
    view.typing.textContent = show ? (S.thinking ? "thinking…" : (S.status || "working…")) : "";
  }
  if (near) chat.scrollTop = chat.scrollHeight;
  $("name").textContent = S.name;
  if (!S.online) setStatus("Reconnecting to your PC…", "bad");
  else if (S.pending) setStatus("Waiting for your OK", "busy");
  else if (S.busy) setStatus(S.status || "Working…", "busy");
  else setStatus(`Ready · ${S.model}`);
  $("send-btn").hidden = S.busy;
  $("stop-btn").hidden = !S.busy;
  drawApproval();
}

function setStatus(text, cls = "") {
  const s = $("status");
  s.textContent = text;
  s.className = "status " + cls;
}

function drawApproval() {
  const p = S.pending;
  const box = $("approval");
  box.hidden = !p || talk.live;
  const lbox = $("live-approval");
  lbox.hidden = !p || !talk.live;
  if (!p) return;
  const what = `The agent wants to use <b>${esc(p.tool)}</b>` + (p.reason ? `<br>${esc(p.reason)}` : "");
  if (talk.live) {
    lbox.innerHTML = `<div class="ap-title">Permission needed</div><div>${what}</div>` +
      `<div class="ap-buttons"><button data-a="no" class="deny">Deny</button><button data-a="yes" class="allow">Allow</button></div>` +
      `<div class="from">or say "allow" / "deny"</div>`;
    lbox.querySelectorAll("button").forEach((b) => (b.onclick = () => answer(b.dataset.a)));
    return;
  }
  $("ap-what").innerHTML = what;
  $("ap-args").textContent = p.args;
  $("ap-always").hidden = !p.always;
}

async function answer(a) {
  if (!S.pending) return;
  const id = S.pending.id;
  try { await api("/api/approve", { id, answer: a }); } catch (e) { toast(e.message); }
}

// ------------------------------------------------------------------ sending
const attached = [];

function readFile(f) {
  return new Promise((ok, fail) => {
    const r = new FileReader();
    r.onload = () => ok({ name: f.name || "photo.jpg", data: String(r.result).split(",")[1] || "" });
    r.onerror = fail;
    r.readAsDataURL(f);
  });
}

function drawAttachments() {
  const box = $("attachments");
  box.hidden = !attached.length;
  box.innerHTML = attached.map((f, i) => `<span>📎 ${esc(f.name)} <a data-i="${i}">✕</a></span>`).join("");
  box.querySelectorAll("a").forEach((a) => (a.onclick = () => { attached.splice(+a.dataset.i, 1); drawAttachments(); }));
}

async function send() {
  const input = $("input");
  const text = input.value.trim();
  if (!text && !attached.length) return;
  try {
    await api("/api/send", { text, files: attached, spoken: prefs.speak });
    input.value = "";
    attached.length = 0;
    drawAttachments();
    autosize();
    talk.expectReply = prefs.speak;
  } catch (e) { toast(e.message); }
}

function autosize() {
  const i = $("input");
  i.style.height = "auto";
  i.style.height = Math.min(i.scrollHeight, window.innerHeight * 0.3) + "px";
}

// ------------------------------------------------------------------ hands-free voice
// Listens all the time; when you stop talking, the recording goes to your PC, which turns it into text
// (privately, with Whisper) and answers. The reply is read aloud, then it listens again.
class Voice {
  constructor(onUtterance, onState) {
    this.onUtterance = onUtterance;
    this.onState = onState;
    this.paused = false;
  }

  async start() {
    this.stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true,
      noiseSuppression: true, autoGainControl: true, channelCount: 1 } });
    this.ctx = new AudioContext();
    await this.ctx.audioWorklet.addModule("/worklet.js");
    const src = this.ctx.createMediaStreamSource(this.stream);
    this.node = new AudioWorkletNode(this.ctx, "tap");
    const mute = this.ctx.createGain();
    mute.gain.value = 0;
    src.connect(this.node).connect(mute).connect(this.ctx.destination);
    this.rate = this.ctx.sampleRate;
    this.reset();
    this.node.port.onmessage = (e) => this.feed(e.data);
    this.onState("listening");
  }

  reset() {
    this.pre = [];
    this.buf = [];
    this.speaking = false;
    this.loud = 0;
    this.silence = 0;
    this.len = 0;
  }

  pause() { this.paused = true; this.reset(); }
  resume() { if (this.ctx) { this.paused = false; this.reset(); this.onState("listening"); } }

  feed(chunk) {
    if (this.paused) return;
    let sum = 0;
    for (let i = 0; i < chunk.length; i++) sum += chunk[i] * chunk[i];
    const rms = Math.sqrt(sum / chunk.length);
    const dt = chunk.length / this.rate;
    this.noise = this.noise === undefined ? rms
      : (rms < this.noise ? this.noise * 0.95 + rms * 0.05 : this.noise * 0.9995 + rms * 0.0005);
    const loud = rms > Math.max(0.012, this.noise * 3);
    if (!this.speaking) {
      this.pre.push(chunk);
      while (this.pre.length * dt > 0.45) this.pre.shift();   // keep the start of the first word
      this.loud = loud ? this.loud + dt : Math.max(0, this.loud - dt);
      if (this.loud > 0.12) {
        this.speaking = true;
        this.buf = this.pre.slice();
        this.len = this.buf.length * dt;
        this.silence = 0;
        this.onState("hearing");
      }
      return;
    }
    this.buf.push(chunk);
    this.len += dt;
    this.silence = loud ? 0 : this.silence + dt;
    if (this.silence > 0.9 || this.len > 30) this.finish();
  }

  finish() {
    const chunks = this.buf;
    const seconds = this.len - this.silence;
    this.reset();
    if (seconds < 0.4) { this.onState("listening"); return; }
    const n = chunks.reduce((a, c) => a + c.length, 0);
    const all = new Float32Array(n);
    let o = 0;
    for (const c of chunks) { all.set(c, o); o += c.length; }
    this.onUtterance(wav16k(all, this.rate));
  }

  stop() {
    if (this.stream) this.stream.getTracks().forEach((t) => t.stop());
    if (this.ctx) this.ctx.close();
    this.ctx = null;
    this.stream = null;
  }
}

function wav16k(samples, rate) {
  const ratio = rate / 16000;
  const n = Math.floor(samples.length / ratio);
  const buf = new ArrayBuffer(44 + n * 2);
  const v = new DataView(buf);
  const str = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
  str(0, "RIFF"); v.setUint32(4, 36 + n * 2, true); str(8, "WAVE"); str(12, "fmt ");
  v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true); v.setUint32(24, 16000, true);
  v.setUint32(28, 32000, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true); str(36, "data");
  v.setUint32(40, n * 2, true);
  for (let i = 0; i < n; i++) {
    // average the samples that make up each 16 kHz sample (simple low-pass)
    const a = Math.floor(i * ratio), b = Math.max(a + 1, Math.floor((i + 1) * ratio));
    let s = 0;
    for (let j = a; j < b; j++) s += samples[j] || 0;
    s = Math.max(-1, Math.min(1, s / (b - a)));
    v.setInt16(44 + i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true);
  }
  const bytes = new Uint8Array(buf);
  let bin = "";
  for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  return btoa(bin);
}

const YES = /\b(yes|yeah|yep|allow|allowed|ok|okay|go ahead|sure|do it|approve)\b/i;
const NO = /\b(no|nope|deny|don't|do not|stop|cancel|reject)\b/i;

const talk = {
  voice: null,
  live: false,
  waiting: false,
  expectReply: false,
  wakeLock: null,

  async enable(live) {
    if (this.voice) { this.live = live; return true; }
    this.live = live;
    this.voice = new Voice((a) => this.heard(a), (s) => this.state(s));
    try {
      await this.voice.start();
    } catch (e) {
      this.voice = null;
      toast("Microphone blocked or not available: " + e.message);
      return false;
    }
    try { this.wakeLock = await navigator.wakeLock.request("screen"); } catch (e) { /* not supported */ }
    $("mic-btn").classList.add("on");
    $("voice-bar").hidden = live;
    return true;
  },

  disable() {
    if (this.voice) this.voice.stop();
    this.voice = null;
    this.live = false;
    this.waiting = false;
    if ("speechSynthesis" in window) speechSynthesis.cancel();
    if (this.wakeLock) { this.wakeLock.release().catch(() => {}); this.wakeLock = null; }
    $("mic-btn").classList.remove("on");
    $("voice-bar").hidden = true;
  },

  state(s) {
    const label = { listening: "Listening…", hearing: "Hearing you…", sending: "Understanding…",
                    waiting: "Thinking…", speaking: "Speaking (tap to interrupt)" }[s] || s;
    $("voice-state").textContent = label;
    const pill = $("live-state");
    pill.textContent = label;
    pill.className = "pill " + (s === "hearing" ? "hearing" : (s === "waiting" || s === "sending") ? "busy" : "");
  },

  async heard(audio) {
    const v = this.voice;
    v.pause();
    this.state("sending");
    if (S.pending) {   // answering a permission request by voice
      try {
        const { text } = await api("/api/voice", { audio, only_text: true });
        $("live-heard").textContent = text || "";
        const a = YES.test(text) && !NO.test(text) ? "yes" : NO.test(text) ? "no" : "";
        if (a) await answer(a); else if (text) speak("Please say allow or deny.");
      } catch (e) { toast(e.message); }
      if (this.waiting) this.state("waiting"); else v.resume();
      return;
    }
    const body = { audio, live: this.live };
    if (this.live) body.image = liveFrame();
    try {
      const r = await api("/api/voice", body);
      if (!r.text) { v.resume(); this.state("listening"); return; }
      $("live-heard").textContent = r.text;
      $("live-reply").textContent = "";
      this.waiting = true;
      this.state("waiting");
    } catch (e) {
      toast(e.message);
      v.resume();
    }
  },

  replyDone(text) {
    if (this.voice && this.waiting) {
      this.waiting = false;
      if (this.live) liveReply(text);
      this.state("speaking");
      speak(text, () => this.voice && this.voice.resume());
    } else if (this.expectReply) {
      this.expectReply = false;
      speak(text);
    }
  },

  approvalAsked(req) {
    if (this.voice && this.waiting) {
      speak(`I need your OK to use ${req.tool.replace(/_/g, " ")}. Say allow or deny.`, () => this.voice && this.voice.resume());
    }
  },
};

// ------------------------------------------------------------------ live camera
let camStream = null;
let facing = "environment";

async function openLive() {
  if (!S.vision) { toast("Live view needs the vision model on the PC: run local-agent setup vision there."); return; }
  $("live").hidden = false;
  $("live-heard").textContent = "";
  $("live-reply").textContent = "";
  try {
    await startCam();
  } catch (e) {
    toast("Camera blocked or not available: " + e.message);
    $("live").hidden = true;
    return;
  }
  if (!(await talk.enable(true))) { closeLive(); return; }
  talk.live = true;
  render();
}

async function startCam() {
  if (camStream) camStream.getTracks().forEach((t) => t.stop());
  camStream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: facing, width: { ideal: 1280 },
    height: { ideal: 720 } }, audio: false });
  $("cam").srcObject = camStream;
}

function closeLive() {
  if (camStream) camStream.getTracks().forEach((t) => t.stop());
  camStream = null;
  talk.disable();
  $("live").hidden = true;
  render();
}

function liveFrame() {
  const v = $("cam");
  if (!v.videoWidth) return "";
  const scale = Math.min(1, 768 / Math.max(v.videoWidth, v.videoHeight));
  const c = document.createElement("canvas");
  c.width = Math.round(v.videoWidth * scale);
  c.height = Math.round(v.videoHeight * scale);
  c.getContext("2d").drawImage(v, 0, 0, c.width, c.height);
  return c.toDataURL("image/jpeg", 0.8).split(",")[1];
}

function liveReply(text) {
  const r = $("live-reply");
  r.textContent = speakable(text);
  r.scrollTop = r.scrollHeight;
}

// ------------------------------------------------------------------ notifications and presence
function b64ToBytes(s) {
  const pad = "=".repeat((4 - (s.length % 4)) % 4);
  const raw = atob((s + pad).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}

async function enablePush() {
  if (!("serviceWorker" in navigator) || !("PushManager" in window)) {
    toast("This browser can't get notifications here. Install the app first (⋮ → Install as an app).");
    return;
  }
  if ((await Notification.requestPermission()) !== "granted") {
    toast("Notifications are blocked. Allow them in Chrome: ⋮ → Settings → Site settings → Notifications.");
    return;
  }
  try {
    const { key, error } = await api("/api/push/key");
    if (!key) { toast(error || "The PC can't send notifications yet (local-agent setup phone)."); return; }
    const reg = await navigator.serviceWorker.ready;
    let sub = await reg.pushManager.getSubscription();
    if (!sub) sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64ToBytes(key) });
    await api("/api/push/subscribe", { subscription: sub.toJSON() });
    localStorage.notify = "1";
    toast("Notifications on ✔");
  } catch (e) { toast("Couldn't turn on notifications: " + e.message); }
  updateMenu();
}

function presence() {
  const send = () => api("/api/presence", { visible: document.visibilityState === "visible" }).catch(() => {});
  document.addEventListener("visibilitychange", () => {
    send();
    if (document.visibilityState === "visible" && !es) api("/api/state").then((s) => { applySnapshot(s); connect(); }).catch(() => {});
  });
  setInterval(() => document.visibilityState === "visible" && send(), 20000);
  send();
}

function updateMenu() {
  $("speak-state").textContent = prefs.speak ? "on" : "off";
  const n = "Notification" in window && Notification.permission === "granted" && localStorage.notify === "1";
  $("notify-state").textContent = n ? "on" : "off";
  $("install-item").hidden = !installPrompt;
}

// ------------------------------------------------------------------ wiring
window.addEventListener("beforeinstallprompt", (e) => { e.preventDefault(); installPrompt = e; updateMenu(); });

document.addEventListener("DOMContentLoaded", () => {
  $("send-btn").onclick = send;
  $("stop-btn").onclick = () => api("/api/stop", {}).catch((e) => toast(e.message));
  $("input").addEventListener("input", autosize);
  $("input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !("ontouchstart" in window)) { e.preventDefault(); send(); }
  });
  $("ap-yes").onclick = () => answer("yes");
  $("ap-no").onclick = () => answer("no");
  $("ap-always").onclick = () => answer("always");
  $("mic-btn").onclick = () => (talk.voice ? talk.disable() : talk.enable(false));
  $("voice-off").onclick = () => talk.disable();
  $("voice-bar").onclick = (e) => { if (e.target.id !== "voice-off" && speechSynthesis.speaking) { speechSynthesis.cancel(); } };
  $("live-btn").onclick = openLive;
  $("live-end").onclick = closeLive;
  $("live-flip").onclick = () => { facing = facing === "environment" ? "user" : "environment"; startCam().catch((e) => toast(e.message)); };
  $("live-mute").onclick = () => {
    const b = $("live-mute");
    if (!talk.voice) return;
    if (b.classList.toggle("off")) { talk.voice.pause(); talk.state("Microphone off"); } else talk.voice.resume();
  };
  $("cam").onclick = () => { if (speechSynthesis.speaking) speechSynthesis.cancel(); };

  const menu = $("menu");
  $("menu-btn").onclick = (e) => { e.stopPropagation(); updateMenu(); menu.hidden = !menu.hidden; };
  document.addEventListener("click", () => { menu.hidden = true; $("attach-menu").hidden = true; });
  menu.querySelectorAll("button").forEach((b) => (b.onclick = async () => {
    const act = b.dataset.act;
    try {
      if (act === "auto") {
        const answer = b.dataset.min || prompt("Run on its own for how many minutes?", "15");
        if (answer === null) return;
        const minutes = Number(answer);
        if (!(minutes > 0)) { toast("Type a number of minutes."); return; }
        await api("/api/auto", { minutes });
        toast(`Running on its own for ${minutes} min. Stop ends it.`);
      }
      if (act === "new") await api("/api/new", {});
      if (act === "speak") { prefs.speak = !prefs.speak; updateMenu(); }
      if (act === "notify") await enablePush();
      if (act === "install" && installPrompt) { installPrompt.prompt(); installPrompt = null; }
      if (act === "unpair" && confirm("Disconnect this phone from the agent? You'd need to scan a new QR code.")) {
        await api("/api/unpair", {});
        showPairing();
      }
    } catch (e) { toast(e.message); }
  }));

  const pick = $("file-input");
  $("attach-btn").onclick = (e) => { e.stopPropagation(); $("attach-menu").hidden = !$("attach-menu").hidden; };
  $("attach-menu").querySelectorAll("button").forEach((b) => (b.onclick = () => {
    const kind = b.dataset.att;
    pick.accept = kind === "file" ? "" : "image/*";
    if (kind === "camera") pick.setAttribute("capture", "environment"); else pick.removeAttribute("capture");
    pick.click();
  }));
  pick.onchange = async () => {
    for (const f of pick.files) {
      if (f.size > 30 * 1024 * 1024) { toast(`${f.name} is too big (30 MB at most).`); continue; }
      attached.push(await readFile(f));
    }
    pick.value = "";
    drawAttachments();
  };
  start();
});
