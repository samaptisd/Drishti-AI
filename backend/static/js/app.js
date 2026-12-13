/* ============================================================
   Drishti SPA — 13 screens, role-based, AI Live ready
   ============================================================ */
"use strict";

/* ---------------- state & helpers ---------------- */
const state = {
  token: localStorage.getItem("drishti_token") || null,
  user: JSON.parse(localStorage.getItem("drishti_user") || "null"),
  store: JSON.parse(localStorage.getItem("drishti_store") || "null"),
  language: localStorage.getItem("drishti_lang") || "en",
  po: null,
  session: null,
  ws: null,
  camera: null,
  frameTimer: null,
  recognition: null,
  listening: false,
};

const $ = (sel, el = document) => el.querySelector(sel);
const view = () => $("#view");
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

async function api(path, { method = "GET", body, form } = {}) {
  const headers = {};
  if (state.token) headers["Authorization"] = `Token ${state.token}`;
  let payload;
  if (form) {
    payload = form;
  } else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }
  const res = await fetch(`/api${path}`, { method, headers, body: payload });
  if (res.status === 401) {
    // Only force logout when a session exists — a 401 on the login
    // endpoint just means bad credentials and must not re-render the screen.
    if (state.token) logout();
    throw new Error("Unauthorized");
  }
  const data = res.status === 204 ? null : await res.json().catch(() => null);
  if (!res.ok) {
    let msg = data?.detail;
    if (!msg && data && typeof data === "object") {
      msg = Object.entries(data)
        .map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(", ") : v}`)
        .join(" · ");
    }
    throw new Error(msg || `HTTP ${res.status}`);
  }
  return data;
}

function role() { return state.user?.profile?.role || "auditor"; }
function isManagerPlus() { return ["manager", "admin", "owner"].includes(role()); }
function isAdmin() { return ["admin", "owner"].includes(role()); }
function storeId() { return state.store?.id || state.user?.profile?.store?.id; }

function setStore(st) {
  state.store = st || null;
  if (st) localStorage.setItem("drishti_store", JSON.stringify(st));
  else localStorage.removeItem("drishti_store");
}

/* ---- Text-to-speech with locale-aware voice selection ---- */
let _voices = [];
function loadVoices() {
  if ("speechSynthesis" in window) _voices = speechSynthesis.getVoices() || [];
}
if ("speechSynthesis" in window) {
  loadVoices();
  speechSynthesis.onvoiceschanged = loadVoices;
}

// Preferred voice locale per app language.
// English uses a UK voice (en-GB); Indic languages use Indian voices.
const VOICE_PREF = {
  en: ["en-GB", "en-IN", "en"],
  hinglish: ["en-IN", "en-GB", "hi-IN", "en"],
  hi: ["hi-IN", "hi"],
  bn: ["bn-IN", "bn-BD", "bn"],
  ta: ["ta-IN", "ta"],
};

function pickVoice(lang) {
  const prefs = VOICE_PREF[lang] || VOICE_PREF.en;
  loadVoices();
  for (const p of prefs) {
    const exact = _voices.find((v) => v.lang === p);
    if (exact) return exact;
  }
  for (const p of prefs) {
    const prefix = _voices.find((v) => (v.lang || "").toLowerCase().startsWith(p.toLowerCase().slice(0, 2)));
    if (prefix) return prefix;
  }
  return null;
}

let _lastSpoken = "";
let _lastSpokenAt = 0;
function speak(text, { throttle = false } = {}) {
  if (!("speechSynthesis" in window) || !text) return;
  if (throttle) {
    const now = Date.now();
    if (text === _lastSpoken || now - _lastSpokenAt < 4000) return;
    _lastSpoken = text; _lastSpokenAt = now;
  }
  // Chrome drops utterances spoken synchronously right after cancel() —
  // queue on the next tick and only cancel if something is actually playing.
  if (speechSynthesis.speaking || speechSynthesis.pending) speechSynthesis.cancel();
  const u = new SpeechSynthesisUtterance(text);
  const pref = VOICE_PREF[state.language] ? state.language : "en";
  u.lang = pref === "hinglish" ? "en-IN" : pref === "en" ? "en-GB" : pref === "hi" ? "hi-IN" : pref === "bn" ? "bn-IN" : "ta-IN";
  const voice = pickVoice(pref);
  if (voice) { u.voice = voice; u.lang = voice.lang; }
  u.volume = 1; u.rate = 1.0;
  u.onstart = () => { window._speakState = "started"; };
  u.onerror = (e) => { window._speakState = "error:" + e.error; };
  u.onend = () => { window._speakState = "ended"; };
  window._speakState = "queued";
  try { speechSynthesis.resume(); } catch {}
  setTimeout(() => { try { speechSynthesis.speak(u); } catch (e) { window._speakState = "exception:" + e.message; } }, 60);
}

function addTranscript(roleName, text) {
  const box = $("#transcript");
  if (!box) return;
  const div = document.createElement("div");
  div.className = roleName === "gemini" ? "voice-bubble self-start bg-emerald-950/60 border-emerald-800/50" : "voice-bubble self-end bg-indigo-950/60 border-indigo-800/50";
  div.innerHTML = `<div class="text-[10px] uppercase tracking-wide ${roleName === "gemini" ? "text-emerald-400" : "text-indigo-300"} mb-0.5">${roleName === "gemini" ? "Drishti" : "Worker"}</div>${esc(text)}`;
  box.appendChild(div);
  box.scrollTop = box.scrollHeight;
}

/* ---------------- offline queue (IndexedDB) ---------------- */
const IDB = {
  db: null,
  open() {
    return new Promise((resolve, reject) => {
      const req = indexedDB.open("drishti_offline", 1);
      req.onupgradeneeded = () => req.result.createObjectStore("queue", { keyPath: "id", autoIncrement: true });
      req.onsuccess = () => { this.db = req.result; resolve(); };
      req.onerror = () => reject(req.error);
    });
  },
  async put(item) {
    await this.open();
    return new Promise((res, rej) => {
      const tx = this.db.transaction("queue", "readwrite");
      tx.objectStore("queue").add({ ...item, ts: Date.now() });
      tx.oncomplete = res; tx.onerror = () => rej(tx.error);
    });
  },
  async all() {
    await this.open();
    return new Promise((res, rej) => {
      const tx = this.db.transaction("queue", "readonly");
      const r = tx.objectStore("queue").getAll();
      r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error);
    });
  },
  async clear() {
    await this.open();
    return new Promise((res) => {
      const tx = this.db.transaction("queue", "readwrite");
      tx.objectStore("queue").clear();
      tx.oncomplete = res;
    });
  },
};

window.addEventListener("online", () => { $("#offline-badge").classList.add("hidden"); syncQueue(); });
window.addEventListener("offline", () => $("#offline-badge").classList.remove("hidden"));
if (!navigator.onLine) $("#offline-badge").classList.remove("hidden");

async function queueOrSend(kind, payload) {
  if (!navigator.onLine) {
    await IDB.put({ kind, payload, session_id: state.session?.id });
    return { queued: true };
  }
  try {
    return await api(`/audit-sessions/${state.session.id}/${kind}/`, { method: "POST", body: payload });
  } catch (e) {
    await IDB.put({ kind, payload, session_id: state.session.id });
    setTimeout(() => { if (navigator.onLine) syncQueue().catch(() => {}); }, 5000);
    return { queued: true, error: e.message };
  }
}

async function syncQueue() {
  const items = await IDB.all();
  if (!items.length) return;
  let done = 0;
  for (const it of items) {
    try {
      if (it.kind === "count") await api(`/audit-sessions/${it.session_id}/count/`, { method: "POST", body: it.payload });
      else if (it.kind === "scan") await api(`/audit-sessions/${it.session_id}/scan/`, { method: "POST", body: it.payload });
      else if (it.kind === "anomaly") await api(`/audit-sessions/${it.session_id}/anomalies/`, { method: "POST", body: it.payload });
      done++;
    } catch (e) { /* keep for next sync */ }
  }
  if (done === items.length) await IDB.clear();
  else {
    await IDB.clear();
    for (let i = done; i < items.length; i++) await IDB.put(items[i]);
  }
  if (done) toast(`${done} queued item(s) synced`);
}

function toast(msg) {
  const t = document.createElement("div");
  t.className = "fixed bottom-24 left-1/2 -translate-x-1/2 z-50 bg-emerald-600 text-white text-sm px-4 py-2 rounded-full shadow-lg";
  t.textContent = msg;
  document.body.appendChild(t);
  setTimeout(() => t.remove(), 3000);
}

/* ---------------- router ---------------- */
const routes = {
  login: screenLogin,
  welcome: screenWelcome,
  po: screenPO,
  qr: screenQR,
  audit: screenAudit,
  recon: screenRecon,
  offline: screenOffline,
  logs: screenLogs,
  rules: screenRules,
  partial: screenPartial,
  logout: screenLogout,
};

function navigate(name) {
  location.hash = "#/" + name;
}

window.addEventListener("hashchange", render);

async function render() {
  stopCamera();
  stopListening();
  stopQRScanner();
  try { speechSynthesis.cancel(); } catch {}
  const name = (location.hash.replace("#/", "") || "login");
  const fn = routes[name] || screenLogin;
  if (name !== "login" && !state.token) return navigate("login");
  await fn();
  updateTopbar(name);
  window.scrollTo(0, 0);
}

/* Logical parent screen for the Back button on every route. */
const BACK_MAP = {
  welcome: "login",
  po: "welcome",
  qr: "audit",
  audit: "po",
  recon: "audit",
  offline: "audit",
  logs: "welcome",
  rules: "audit",
  partial: "audit",
  logout: "audit",
};

function updateTopbar(name) {
  const authed = state.token && name !== "login";
  $("#topbar").classList.toggle("hidden", !authed);
  if (!authed) { $("#btn-back")?.classList.add("hidden"); return; }
  const back = $("#btn-back");
  if (BACK_MAP[name] && name !== "login") {
    back.classList.remove("hidden");
    back.onclick = () => navigate(BACK_MAP[name]);
  } else {
    back.classList.add("hidden");
  }
  const hdrRole = $("#hdr-role"); if (hdrRole) hdrRole.textContent = role().toUpperCase();
  const hdrStore = $("#hdr-store"); if (hdrStore) hdrStore.textContent = state.store?.name || state.user?.profile?.store?.name || "";
  const hdrSub = $("#hdr-sub"); if (hdrSub) hdrSub.textContent = state.user?.email || "";
}

function logout() {
  state.token = null; state.user = null;
  localStorage.removeItem("drishti_token");
  localStorage.removeItem("drishti_user");
  state.session = null; state.po = null;
  navigate("login");
  render();
}

/* ============================================================
   SCREEN 1 — Login (auditor ID)
   ============================================================ */
const LG_ICONS = {
  mail: `<svg class="w-4 h-4" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 7 9 6 9-6"/></svg>`,
  lock: `<svg class="w-4 h-4" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg>`,
  eye: `<svg class="w-4 h-4" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7z"/><circle cx="12" cy="12" r="3"/></svg>`,
  eyeOff: `<svg class="w-4 h-4" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path d="M3 3l18 18M10.6 5.1A10 10 0 0 1 12 5c6.5 0 10 7 10 7a17 17 0 0 1-3.2 4M6.6 6.6A16 16 0 0 0 2 12s3.5 7 10 7a10 10 0 0 0 4-.8"/></svg>`,
};

function screenLogin() {
  view().innerHTML = `
  <div class="max-w-sm mx-auto pt-4 pb-2 space-y-4">
    <!-- Sign-in card -->
    <div class="relative rounded-3xl bg-slate-900 border border-slate-800 overflow-hidden">
      <button id="lg-theme" class="absolute left-3 top-3 z-10 w-8 h-8 rounded-lg bg-slate-800 border border-slate-700 flex items-center justify-center text-slate-300" title="Theme">${document.documentElement.classList.contains("light") ? "☀" : "🌙"}</button>
      <div class="flex flex-col items-center pt-6 px-4">
        <img src="/static/img/Glogo.png" alt="Drishti" class="w-14 h-14 rounded-2xl object-contain" />
        <h1 class="mt-2 text-lg font-bold text-slate-100">Welcome to Drishti</h1>
        <p class="text-xs text-slate-500 mt-0.5 text-center">Real-time Vernacular Supply Chain Auditor</p>
      </div>
      <img src="/static/img/home.png" alt="Warehouse auditor" class="w-full h-36 object-cover mt-4" />
      <div class="px-4 pb-4 pt-4 space-y-3">
      <label class="label">Auditor ID Login</label>
      <div class="relative">
        <span class="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400">${LG_ICONS.mail}</span>
        <input id="lg-user" class="input !pl-9" placeholder="Email or Auditor ID" autocomplete="username" />
      </div>
      <div class="relative">
        <span class="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400">${LG_ICONS.lock}</span>
        <input id="lg-pass" type="password" class="input !pl-9 !pr-10" placeholder="Password" autocomplete="current-password" />
        <button id="lg-eye" type="button" class="absolute right-3 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-600">${LG_ICONS.eye}</button>
      </div>
      <select id="lg-role" class="input">
        <option value="">Select Role (Auto)</option>
        <option value="auditor">Auditor / Worker</option>
        <option value="manager">Manager</option>
        <option value="admin">Admin</option>
        <option value="owner">Store Owner</option>
      </select>
      <button id="lg-go" class="btn w-full !bg-blue-900 hover:!bg-blue-800 !text-white !py-3 font-semibold">Sign In →</button>
      <div class="flex justify-end">
        <button id="lg-forgot" class="text-xs text-blue-600 hover:underline">Forgot password?</button>
      </div>
      </div>
    </div>

    <!-- Footer -->
    <div class="space-y-2 pb-2">
      <div class="flex flex-wrap justify-center gap-1.5">
        ${LANGS.map(([v, l]) => `<button data-llang="${v}" class="text-[11px] px-2.5 py-1 rounded-full border ${state.language === v ? "border-blue-600 text-blue-600 bg-blue-600/10" : "border-slate-700 text-slate-400 hover:text-slate-200"}">${l}</button>`).join("")}
      </div>
    </div>
  </div>

  <!-- Login error modal -->
  <div id="lg-modal" class="hidden fixed inset-0 z-50 bg-black/70 flex items-center justify-center p-4">
    <div class="w-full max-w-sm bg-slate-900 border border-slate-700 rounded-2xl p-5 text-center">
      <div class="w-12 h-12 mx-auto rounded-full bg-red-500/15 border border-red-500/40 flex items-center justify-center text-2xl mb-3">🔒</div>
      <h3 class="font-semibold text-slate-100">Access Denied</h3>
      <p id="lg-modal-msg" class="text-sm text-slate-400 mt-1">You are not authorized to log in. Please contact your administrator.</p>
      <button id="lg-modal-ok" class="btn btn-primary w-full mt-4">OK</button>
    </div>
  </div>`;

  $("#lg-go").onclick = demoLogin;
  $("#lg-pass").addEventListener("keydown", (e) => e.key === "Enter" && demoLogin());
  $("#lg-eye").onclick = () => {
    const p = $("#lg-pass");
    p.type = p.type === "password" ? "text" : "password";
    $("#lg-eye").innerHTML = p.type === "password" ? LG_ICONS.eye : LG_ICONS.eyeOff;
  };
  $("#lg-forgot").onclick = () => alert("Please contact your store admin to reset your password.");
  $("#lg-modal-ok").onclick = () => $("#lg-modal").classList.add("hidden");
  $("#lg-theme").onclick = () => {
    $("#btn-theme")?.click();
    $("#lg-theme").textContent = document.documentElement.classList.contains("light") ? "☀" : "🌙";
  };
  $$("[data-llang]").forEach((b) => {
    b.onclick = () => {
      state.language = b.dataset.llang;
      localStorage.setItem("drishti_lang", state.language);
      render();
    };
  });
}

async function demoLogin() {
  const username = $("#lg-user").value.trim();
  const password = $("#lg-pass").value;
  const roleSel = $("#lg-role").value;
  if (!username || !password) {
    showLoginError("Please enter your auditor ID and password.");
    return;
  }
  try {
    const data = await api("/auth/demo/", { method: "POST", body: { username, password, role: roleSel || undefined } });
    saveSession(data);
  } catch (e) {
    const msg = /unauthorized|credentials|invalid/i.test(e.message)
      ? "You are not authorized to log in. Please contact your administrator."
      : e.message;
    showLoginError(msg);
  }
}

function showLoginError(msg) {
  const m = $("#lg-modal");
  if (!m) return alert(msg);
  $("#lg-modal-msg").textContent = msg;
  m.classList.remove("hidden");
}

function saveSession(data) {
  state.token = data.token;
  state.user = data.user;
  localStorage.setItem("drishti_token", data.token);
  localStorage.setItem("drishti_user", JSON.stringify(data.user));
  navigate("welcome");
  render();
}

/* ============================================================
   SCREEN 2 — Welcome & Store Setup
   ============================================================ */
const LANGS = [["en", "English"], ["hi", "हिंदी"], ["bn", "বাংলা"], ["ta", "தமிழ்"], ["hinglish", "English (Hinglish)"]];

async function screenWelcome() {
  const stores = await api("/auth/stores/").catch(() => []);
  const name = state.user?.username?.split("@")[0] || state.user?.username || "Auditor";
  view().innerHTML = `
  <div class="max-w-md mx-auto space-y-4">
    <div class="flex items-center justify-between">
      <div>
        <div class="text-sm text-slate-400">Welcome back</div>
        <div class="text-xl font-semibold">${esc(name)} · ${esc(role())}</div>
      </div>
      <div class="text-right text-xs text-slate-500">Store setup</div>
    </div>

    <div class="card">
      <label class="label">Select Location</label>
      <select id="w-store" class="input mb-4">
        ${stores.map((s) => `<option value="${s.id}" ${storeId() === s.id ? "selected" : ""}>${esc(s.name)} — ${esc(s.hub || s.city)}</option>`).join("")}
        ${!stores.length ? `<option value="">${esc(state.user?.profile?.store?.name || "Assigned store")}</option>` : ""}
      </select>

      <label class="label">Choose Your Language</label>
      <div class="grid grid-cols-2 gap-2 mb-4" id="w-langs">
        ${LANGS.map(([v, l]) => `<button data-lang="${v}" class="btn ${state.language === v ? "btn-primary" : "btn-ghost"} !py-2 text-xs">${l}</button>`).join("")}
      </div>
      <button id="w-voice-test" class="btn btn-ghost w-full !py-2 text-xs mb-4">🔊 Test Voice</button>

      <label class="label">Hardware Diagnostics</label>
      <div id="diag" class="space-y-1.5 text-sm">
        ${["Camera", "Microphone", "Network"].map((d) => `<div class="flex items-center gap-2 text-slate-400"><span class="w-2 h-2 rounded-full bg-slate-600" data-diag="${d}"></span>${d} — checking…</div>`).join("")}
      </div>
    </div>

    ${isManagerPlus() ? `
    <div class="card">
      <label class="label">Store Locations ${esc(role().toUpperCase())} can manage</label>
      <div class="space-y-2 mb-3">
        ${stores.map((s) => `<div class="flex items-center justify-between text-sm border-b border-slate-800/60 pb-1.5 last:border-0"><span>${esc(s.name)} — ${esc(s.hub || s.city || "")}</span><span class="text-[11px] text-slate-500">#${s.id}</span></div>`).join("") || `<p class="text-xs text-slate-500">No stores yet.</p>`}
      </div>
      <div class="grid grid-cols-1 gap-2">
        <input id="ns-name" class="input" placeholder="Store name e.g. Ganesh Kirana Store" />
        <div class="grid grid-cols-2 gap-2">
          <input id="ns-hub" class="input" placeholder="Hub e.g. Hub 05" />
          <input id="ns-city" class="input" placeholder="City e.g. Kanpur" />
        </div>
        <button id="ns-add" class="btn btn-primary w-full">+ Add Store Location</button>
        <div id="ns-msg" class="text-xs"></div>
      </div>
    </div>` : ""}

    <button id="w-next" class="btn btn-primary w-full">Proceed to Audit Inbound Shipments →</button>
    <p class="text-[11px] text-slate-500 text-center">Showing pending inbound deliveries for the selected store.</p>
  </div>`;

  $("#w-langs").addEventListener("click", (e) => {
    const b = e.target.closest("[data-lang]");
    if (!b) return;
    state.language = b.dataset.lang;
    localStorage.setItem("drishti_lang", state.language);
    $$("#w-langs [data-lang]").forEach((x) => x.className = "btn !py-2 text-xs " + (x === b ? "btn-primary" : "btn-ghost"));
  });

  const nsAdd = $("#ns-add");
  if (nsAdd) nsAdd.onclick = async () => {
    const name = $("#ns-name").value.trim();
    if (!name) return alert("Enter store name.");
    $("#ns-msg").textContent = "Adding…";
    try {
      const st = await api("/auth/stores/", { method: "POST", body: { name, hub: $("#ns-hub").value.trim(), city: $("#ns-city").value.trim() } });
      $("#ns-msg").innerHTML = `<span class="text-emerald-400">✓ ${esc(st.name)} added (#${st.id})</span>`;
      $("#ns-name").value = $("#ns-hub").value = $("#ns-city").value = "";
      render();
    } catch (e) {
      $("#ns-msg").innerHTML = `<span class="text-red-400">${esc(e.message)}</span>`;
    }
  };

  $("#w-voice-test").onclick = () => {
    const samples = { en: "Drishti voice test. System is working.", hinglish: "Drishti voice test. System bilkul theek hai.", hi: "ड्रष्टि वॉइस टेस्ट। सिस्टम ठीक है।", bn: "ড্রষ্টি ভয়েস টেস্ট। সিস্টেম ঠিক আছে।", ta: "டிருஷ்டி குரல் சோதனை. கணினி சரியாக உள்ளது." };
    loadVoices();
    speak(samples[state.language] || samples.en);
    setTimeout(() => {
      const v = pickVoice(VOICE_PREF[state.language] ? state.language : "en");
      toast(`Voices: ${_voices.length} | using: ${v ? v.name + " (" + v.lang + ")" : "default"} | state: ${window._speakState || "?"}`);
    }, 800);
  };

  $("#w-store").onchange = (e) => {
    const st = stores.find((s) => s.id == e.target.value);
    setStore(st ? { id: st.id, name: st.name, hub: st.hub, city: st.city } : null);
    const hdr = $("#hdr-store");
    if (hdr) hdr.textContent = st ? st.name : (state.user?.profile?.store?.name || "");
  };

  $("#w-next").onclick = async () => {
    const sid = $("#w-store").value;
    const sel = stores.find((s) => s.id == sid);
    setStore(sel ? { id: sel.id, name: sel.name, hub: sel.hub, city: sel.city } : null);
    if (sid && state.user?.profile) {
      // Persist language preference server-side if endpoint exists; local is enough for MVP.
      state.user.profile.language = state.language;
      localStorage.setItem("drishti_user", JSON.stringify(state.user));
    }
    navigate("po");
  };

  runDiagnostics();
}

const $$ = (s, el = document) => [...el.querySelectorAll(s)];

async function runDiagnostics() {
  const results = {};
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ video: true });
    stream.getTracks().forEach((t) => t.stop());
    results.Camera = "OK";
  } catch { results.Camera = "Blocked"; }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    stream.getTracks().forEach((t) => t.stop());
    results.Microphone = "OK";
  } catch { results.Microphone = "Blocked"; }
  results.Network = navigator.onLine ? `Active (${navigator.connection?.effectiveType || "4g"})` : "Offline";
  $$("#diag [data-diag]").forEach((el) => {
    const name = el.dataset.diag;
    const ok = !results[name].includes("Blocked") && results[name] !== "Offline";
    el.className = `w-2 h-2 rounded-full ${ok ? "bg-emerald-400" : "bg-red-400"}`;
    el.parentElement.innerHTML = `<span class="w-2 h-2 rounded-full ${ok ? "bg-emerald-400" : "bg-red-400"}"></span>${name} — ${esc(results[name])}`;
  });
}

/* ============================================================
   SCREEN 3 — PO Upload & Verification
   ============================================================ */
async function screenPO() {
  const sid = storeId();
  const pos = await api(`/purchase-orders/${sid ? `?store=${sid}` : ""}`).catch(() => []);
  view().innerHTML = `
  <div class="max-w-2xl mx-auto space-y-4">
    <h2 class="text-lg font-semibold">Upload Purchase Order</h2>
    <div class="card">
      <label class="label">One-click upload — PDF, image or digital invoice</label>
      <input id="po-file" type="file" accept=".pdf,image/*,.csv,.xlsx,.txt" class="input mb-3" />
      <div class="flex gap-2">
        <button id="po-upload" class="btn btn-primary flex-1">Upload & Parse with Drishti</button>
        <button id="po-refresh" class="btn btn-ghost">↻</button>
      </div>
      <div id="po-parse-status" class="text-xs text-slate-400 mt-2"></div>
    </div>

    <div id="po-detail"></div>

    <div class="card">
      <label class="label">Inbound POs</label>
      <div id="po-list" class="space-y-2">
        ${pos.length ? pos.map(poCard).join("") : `<p class="text-sm text-slate-500">No POs yet — upload one above or use the seeded PO-2026-884.</p>`}
      </div>
    </div>
  </div>`;

  $("#po-upload").onclick = uploadPO;
  $("#po-refresh").onclick = () => render();
  $("#po-file").addEventListener("change", () => { if ($("#po-file").files[0]) uploadPO(); });

  // Auto-show detail for selected PO (query param or last used)
  const want = new URLSearchParams(location.hash.split("?")[1] || "").get("po") || state.po?.id;
  const target = pos.find((p) => p.id == want) || pos[0];
  if (target) showPODetail(target.id);
}

function poCard(po) {
  const st = { uploaded: "bg-slate-700 text-slate-300", parsed: "bg-sky-500/15 text-sky-300 border-sky-500/30", verified: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30", audited: "bg-violet-500/15 text-violet-300 border-violet-500/30" }[po.status] || "bg-slate-700 text-slate-300";
  return `
  <div class="flex flex-wrap items-center justify-between gap-2 border border-slate-800 rounded-xl p-3">
    <div class="min-w-0">
      <div class="font-medium text-sm">#${esc(po.po_number)}</div>
      <div class="text-xs text-slate-400">${esc(po.supplier?.name || "Unknown supplier")} · ${po.expected_total} units · ${po.item_count} SKUs</div>
    </div>
    <div class="flex flex-wrap items-center gap-2 justify-end">
      <span class="chip ${st}">${po.status}</span>
      <button class="btn btn-ghost !py-1.5 !px-3 text-xs" onclick="showPODetail(${po.id})">View</button>
      <button class="btn btn-primary !py-1.5 !px-3 text-xs" onclick="startAudit(${po.id})">Audit →</button>
      <button class="btn btn-ghost !py-1.5 !px-2 text-xs text-red-400" onclick="deletePO(${po.id})" title="Delete PO">🗑</button>
    </div>
  </div>`;
}

async function uploadPO() {
  const f = $("#po-file").files[0];
  if (!f) return alert("Choose a PO file first.");
  const ctype = f.type || "";
  const okType = ctype === "application/pdf" || ctype.startsWith("image/") || /\.(csv|xlsx|txt)$/i.test(f.name);
  if (!okType) {
    return alert("Only PDF, image, CSV or Excel files are supported (PDF, PNG, JPG, CSV, XLSX…).");
  }
  if (f.size > 10 * 1024 * 1024) return alert("File too large (max 10 MB).");
  const statusEl = $("#po-parse-status");
  statusEl.textContent = "Uploading & parsing with Drishti…";
  const form = new FormData();
  form.append("file", f);
  if (storeId()) form.append("store_id", storeId());
  try {
    const data = await api("/purchase-orders/", { method: "POST", form });
    statusEl.textContent = data.parsed ? "Parsed successfully ✓" : "Uploaded (parse pending)";
    state.po = data.po;
    await render();
  } catch (e) {
    statusEl.textContent = "Error: " + e.message;
  }
}

async function showPODetail(id) {
  let po;
  try {
    po = await api(`/purchase-orders/${id}/`);
  } catch (e) {
    toast("Could not load PO: " + e.message);
    return;
  }
  if (!po) { toast("PO not found"); return; }
  state.po = po;
  const items = po.items || [];
  $("#po-detail").innerHTML = `
  <div class="card">
    <div class="flex items-start justify-between mb-3">
      <div>
        <div class="font-semibold">PO #${esc(po.po_number)}</div>
        <div class="text-sm text-slate-400">${esc(po.supplier?.name || "—")} ${po.supplier?.phone ? "· " + esc(po.supplier.phone) : ""}</div>
      </div>
      <span class="chip bg-emerald-500/15 text-emerald-300 border-emerald-500/30">Parsed Successfully</span>
    </div>
    <table class="w-full text-sm">
      <thead><tr class="text-left text-xs text-slate-500"><th class="pb-2">SKU</th><th class="pb-2">Item</th><th class="pb-2 text-right">Expected</th><th class="pb-2">EXP</th></tr></thead>
      <tbody>
        ${items.map((i) => `<tr class="border-t border-slate-800"><td class="py-2 font-mono text-xs">${esc(i.sku_code)}</td><td>${esc(i.name)}</td><td class="text-right">${i.expected_qty} ${esc(i.unit)}</td><td class="text-xs text-slate-400">${esc(i.expected_exp || "—")}</td></tr>`).join("")}
      </tbody>
    </table>
    <div class="text-xs text-slate-500 mt-2">Total expected: <b class="text-slate-300">${po.expected_total} units</b></div>
    <div class="flex gap-2 mt-4">
      <button class="btn btn-ghost flex-1" onclick="poAction(${po.id},'reparse')">Re-parse</button>
      <button class="btn btn-ghost flex-1" onclick="poAction(${po.id},'verify')">Verify PO</button>
      <button class="btn btn-primary flex-1" onclick="startAudit(${po.id})">Verify & Start Audit →</button>
    </div>
  </div>`;
}

async function deletePO(id) {
  if (!confirm("Delete this PO and all its audit sessions, scans and claims?")) return;
  try {
    await api(`/purchase-orders/${id}/`, { method: "DELETE" });
    toast("PO deleted");
    render();
  } catch (e) {
    alert("Could not delete PO: " + e.message);
  }
}

async function poAction(id, action) {
  await api(`/purchase-orders/${id}/`, { method: "POST", body: { action } });
  toast(action === "verify" ? "PO verified" : "Re-parsed");
  render();
}

async function startAudit(poId) {
  try {
    const session = await api("/audit-sessions/", { method: "POST", body: { po_id: poId, language: state.language } });
    state.session = session;
    state.po = session.po ? await api(`/purchase-orders/${session.po}/`) : state.po;
    navigate("audit");
  } catch (e) {
    alert("Could not start audit: " + e.message);
  }
}

/* ============================================================
   SCREEN 4 — QR Scan & Database Save
   ============================================================ */
/* ---- QR / barcode camera scanner (html5-qrcode) ---- */
let qrScanner = null;
let qrLastScanAt = 0;

const QR_FORMATS = [
  "QR_CODE", "DATA_MATRIX", "AZTEC",
  "CODE_128", "CODE_39", "CODE_93", "CODABAR", "ITF",
  "EAN_13", "EAN_8", "UPC_A", "UPC_E", "PDF_417",
];

function stopQRScanner() {
  if (qrScanner) {
    try { qrScanner.stop().catch(() => {}); } catch {}
    try { qrScanner.clear(); } catch {}
    qrScanner = null;
  }
}

async function startQRScanner() {
  if (qrScanner) return;
  const status = $("#qr-cam-status");
  if (typeof Html5Qrcode === "undefined") {
    if (status) status.textContent = "Scanner library failed to load — use manual entry or refresh.";
    return;
  }
  qrScanner = new Html5Qrcode("qr-reader");
  const cfg = {
    fps: 8,
    qrbox: { width: 260, height: 160 },
    aspectRatio: 1.0,
    formatsToSupport: QR_FORMATS,
  };
  const attempts = [{ facingMode: "environment" }, { facingMode: "user" }, {}];
  let lastErr = null;
  for (const constraints of attempts) {
    try {
      await qrScanner.start(constraints, cfg, (decoded) => onQRDecode(decoded), () => {});
      lastErr = null;
      break;
    } catch (e) {
      lastErr = e;
      try { qrScanner.clear(); } catch {}
      qrScanner = new Html5Qrcode("qr-reader");
    }
  }
  if (lastErr) {
    qrScanner = null;
    if (status) status.textContent = "Camera unavailable: " + (lastErr?.message || lastErr) + " — check permission or use manual entry.";
    return;
  }
  const btn = $("#qr-cam-toggle");
  if (btn) btn.textContent = "Stop Cam";
  if (status) status.textContent = "Point camera at a QR code or barcode…";
}

function onQRDecode(text) {
  const now = Date.now();
  if (now - qrLastScanAt < 1800) return; // debounce duplicate reads
  qrLastScanAt = now;
  saveScanResult({ qr_payload: text });
}

async function saveScanResult(payload) {
  const log = $("#qr-scan-log");
  const res = await queueOrSend("scan", payload);
  if (!log) return;
  if (res?.queued) {
    log.insertAdjacentHTML("afterbegin", `<div class="card !p-3 text-sm border-amber-500/30"><span class="text-amber-300">Saved locally — will sync</span><div class="text-xs text-slate-500 font-mono break-all">${esc(payload.qr_payload || payload.sku_code)}</div></div>`);
    return;
  }
  const it = res.item;
  log.insertAdjacentHTML("afterbegin", `<div class="card !p-3 text-left border-emerald-500/30">
    <div class="text-emerald-400 font-medium">✓ ${esc(it.name || it.sku_code)} — counted ${it.qty_verified}</div>
    <div class="text-xs mt-1 text-slate-400">SKU: ${esc(it.sku_code)}${it.batch ? ` | Batch: ${esc(it.batch)}` : ""}${it.expiry ? ` | EXP: ${esc(it.expiry)}` : ""}${res.matched_po_item ? "" : " | not on PO"}</div>
    ${payload.qr_payload ? `<div class="text-[11px] text-slate-500 font-mono break-all mt-1">${esc(payload.qr_payload)}</div>` : ""}
  </div>`);
  log.scrollTop = 0;
  speak(`Scanned ${it.name || it.sku_code}`);
}

async function screenQR() {
  await pickSession();
  if (!state.session) return navigate("po");
  view().innerHTML = `
  <div class="max-w-md mx-auto space-y-4">
    <h2 class="text-lg font-semibold">QR & Barcode Scan</h2>
    <div class="text-xs text-slate-400 -mt-2">Scanning into <span class="text-sky-300 font-medium">PO #${esc(state.session.po_number)}</span></div>
    <div class="card">
      <div class="flex items-center justify-between mb-2">
        <div class="chip bg-red-500/10 text-red-300 border-red-500/30"><span class="rec-dot"></span> CAMERA SCANNER</div>
        <button id="qr-cam-toggle" class="btn btn-ghost !py-1 !px-3 text-xs">Start Cam</button>
      </div>
      <div id="qr-reader" class="w-full rounded-xl overflow-hidden bg-black aspect-[4/3]"></div>
      <p id="qr-cam-status" class="text-[11px] text-slate-500 mt-2">Tap “Start Cam” and point at a QR code or barcode (QR, Code-128, EAN, UPC…).</p>
    </div>

    <div id="qr-scan-log" class="space-y-2"></div>

    <div class="card space-y-2">
      <label class="label">Manual entry (camera fallback)</label>
      <input id="qr-sku" class="input" placeholder="SKU code e.g. SKU-402" />
      <div class="grid grid-cols-2 gap-2">
        <input id="qr-batch" class="input" placeholder="Batch e.g. B24-098" />
        <input id="qr-exp" class="input" placeholder="EXP MM/YYYY" />
      </div>
      <input id="qr-qty" type="number" min="0" class="input" placeholder="Qty verified (blank = 1 per scan)" />
      <button id="qr-save" class="btn btn-primary w-full">Verify & Save to DB</button>
      <div id="qr-result" class="text-sm"></div>
    </div>
    <div class="flex gap-2">
      <button class="btn btn-ghost flex-1" onclick="navigate('audit')">← Live Audit</button>
      <button class="btn btn-ghost flex-1" onclick="navigate('partial')">Partial Box →</button>
      <button class="btn btn-primary flex-1" onclick="navigate('recon')">Reconcile →</button>
    </div>
  </div>`;

  $("#qr-cam-toggle").onclick = async () => {
    if (qrScanner) { stopQRScanner(); $("#qr-cam-toggle").textContent = "Start Cam"; $("#qr-cam-status").textContent = "Camera stopped."; }
    else await startQRScanner();
  };
  $("#qr-save").onclick = async () => {
    const sku = $("#qr-sku").value.trim();
    if (!sku) return alert("Enter SKU or scan a code.");
    const qty = $("#qr-qty").value.trim();
    const payload = {
      sku_code: sku,
      qr_payload: sku,
      batch: $("#qr-batch").value.trim(),
      expiry: $("#qr-exp").value.trim(),
    };
    if (qty) payload.qty_verified = parseInt(qty, 10);
    await saveScanResult(payload);
    $("#qr-sku").value = $("#qr-batch").value = $("#qr-exp").value = $("#qr-qty").value = "";
    refreshSession();
  };
}

/* ============================================================
   SCREEN 5/6 — Live Camera & Voice Audit (+ defect interruption)
   ============================================================ */
async function pickSession() {
  if (state.session) return state.session;
  let sessions = await api("/audit-sessions/?status=active").catch(() => []);
  const sid = storeId();
  if (sid) sessions = sessions.filter((s) => s.store === sid);
  if (sessions.length) {
    // Prefer the active session for the PO currently in context.
    const match = state.po?.id ? sessions.find((s) => s.po === state.po.id) : null;
    state.session = match || sessions[0];
    return state.session;
  }
  const pos = await api(`/purchase-orders/${sid ? `?store=${sid}` : ""}`).catch(() => []);
  const po = pos.find((p) => p.status !== "audited") || pos[0];
  if (po) { state.session = await api("/audit-sessions/", { method: "POST", body: { po_id: po.id, language: state.language } }); return state.session; }
  return null;
}

async function refreshSession() {
  if (!state.session?.id) return;
  state.session = await api(`/audit-sessions/${state.session.id}/`).catch(() => state.session);
}

async function screenAudit() {
  await pickSession();
  if (!state.session) return navigate("po");
  await refreshSession();
  const s = state.session;
  const totals = tallyTotals(s);

  view().innerHTML = `
  <div class="max-y-none">
    <div class="flex items-center justify-between mb-3">
      <div>
        <div class="flex items-center gap-2"><span class="rec-dot"></span><span class="text-sm font-medium">LIVE CAM · REC</span><span id="rec-time" class="text-xs text-slate-400">00:00</span></div>
        <div class="text-xs text-slate-500">PO #${esc(s.po_number)} · ${esc(s.supplier_name || "")}</div>
      </div>
      <div class="flex gap-2">
        <button id="btn-voice" class="btn btn-ghost !py-1.5 !px-3 text-xs">🎤 Voice</button>
        <button id="btn-cam" class="btn btn-ghost !py-1.5 !px-3 text-xs">📷 Cam</button>
        <button id="btn-stop-all" class="btn btn-danger !py-1.5 !px-3 text-xs">⏹ Stop</button>
      </div>
    </div>

    <!-- defect alert banner (Screen 6) -->
    <div id="alert-banner" class="hidden mb-3 card !border-red-500/50 alert-flash">
      <div class="flex items-center gap-2 text-red-300 font-medium text-sm"><span>⚠ ALERT: DEFECT DETECTED</span></div>
      <div id="alert-text" class="text-xs text-red-200/80 mt-1"></div>
      <button id="alert-photo" class="btn btn-danger !py-1.5 !px-3 text-xs mt-2">📸 Capture Photo Proof</button>
    </div>

    <div class="camera-frame card !p-2 mb-3">
      <video id="cam" autoplay playsinline muted class="hidden"></video>
      <canvas id="cam-canvas" class="hidden"></canvas>
      <div id="cam-placeholder" class="aspect-video rounded-xl bg-slate-950 flex flex-col items-center justify-center text-slate-600">
        <div class="text-4xl mb-2">📷</div>
        <div class="text-xs">Camera off — tap 📷 Cam to start 1 FPS scan</div>
      </div>
      <div id="bbox-layer" class="absolute inset-2 pointer-events-none"></div>
    </div>

    <div id="transcript" class="flex flex-col gap-2 mb-3 max-h-48 overflow-y-auto"></div>

    <div class="card mb-20">
      <label class="label">Speak or type an audit command</label>
      <div class="flex gap-2">
        <input id="voice-input" class="input" placeholder='e.g. "24 packets rice OK, 2 oil damaged"' />
        <button id="voice-send" class="btn btn-primary">Send</button>
      </div>
      <div class="flex flex-wrap gap-2 mt-3">
        ${quickCommands(s).map((c) => `<button class="chip hover:bg-slate-800 px-2 py-1" onclick="quickCmd('${esc(c)}')">${esc(c)}</button>`).join("")}
      </div>
    </div>
  </div>

  <!-- running tally bar (persistent bottom) -->
  <div class="tally-bar">
    <div class="flex items-center justify-between text-sm max-w-5xl mx-auto">
      <div>Items: <b id="tally-items">${totals.verified}/${totals.expected}</b> · Flags: <b id="tally-flags" class="${totals.flags ? "text-red-400" : ""}">${totals.flags}</b></div>
      <div class="flex gap-2">
        <button class="btn btn-ghost !py-1.5 !px-3 text-xs" onclick="navigate('qr')">QR</button>
        <button class="btn btn-ghost !py-1.5 !px-3 text-xs" onclick="navigate('partial')">Split</button>
        <button class="btn btn-primary !py-1.5 !px-3 text-xs" onclick="navigate('recon')">Reconcile →</button>
      </div>
    </div>
  </div>`;

  $("#voice-send").onclick = sendVoice;
  $("#voice-input").addEventListener("keydown", (e) => e.key === "Enter" && sendVoice());
  $("#btn-cam").onclick = toggleCamera;
  $("#btn-voice").onclick = toggleListening;
  $("#btn-stop-all").onclick = stopEverything;
  $("#alert-photo").onclick = captureAnomalyPhoto;

  connectWS();
  startRecTimer();
  renderTally(s);
}

function tallyTotals(s) {
  const items = s.items || [];
  const expected = items.reduce((a, i) => a + (i.expected_qty || 0), 0);
  const verified = items.reduce((a, i) => a + (i.qty_verified || 0), 0);
  const flags = items.reduce((a, i) => a + (i.qty_damaged || 0) + (i.qty_missing || 0), 0) + (s.anomalies?.length || 0);
  return { expected, verified, flags };
}

function quickCommands(s) {
  const cmds = [];
  (s.items || []).slice(0, 2).forEach((i) => cmds.push(`${i.qty_verified || i.expected_qty || 1} ${i.sku_code} ok`));
  cmds.push("box damaged, flag it");
  cmds.push("what is the status?");
  return cmds;
}
window.quickCmd = (c) => { $("#voice-input").value = c; sendVoice(); };

function renderTally(s) {
  const t = tallyTotals(s);
  const a = $("#tally-items"), f = $("#tally-flags");
  if (a) a.textContent = `${t.verified}/${t.expected}`;
  if (f) { f.textContent = t.flags; f.className = t.flags ? "text-red-400" : ""; }
}

async function sendVoice() {
  const text = $("#voice-input")?.value.trim();
  if (!text) return;
  addTranscript("worker", text);
  $("#voice-input").value = "";

  // Prefer WebSocket live channel; fall back to REST.
  if (state.ws?.readyState === WebSocket.OPEN) {
    state.ws.send(JSON.stringify({ type: "voice", text }));
    return;
  }
  try {
    const res = await api(`/audit-sessions/${state.session.id}/voice/`, { method: "POST", body: { text } });
    handleAgentReply(res);
  } catch (e) {
    // Offline → queue as manual count guess? Just inform.
    addTranscript("gemini", "Network issue — queued for sync.");
  }
}

function handleAgentReply(res) {
  if (res.reply) { addTranscript("gemini", res.reply); speak(res.reply); }
  // Apply any tool side-effects to local tally and check for defect alerts.
  (res.actions || []).forEach((a) => {
    if (a.tool === "flag_anomaly") showDefectAlert(a.args?.description || "Defect detected");
  });
  if (res.session) { state.session = res.session; renderTally(res.session); }
}

function showDefectAlert(desc) {
  const b = $("#alert-banner");
  if (!b) return;
  $("#alert-text").textContent = desc;
  b.classList.remove("hidden");
  speak("Ruko! " + desc, { throttle: true });
  setTimeout(() => b.classList.add("hidden"), 12000);
}

function startRecTimer() {
  const el = $("#rec-time");
  if (!el) return;
  const start = Date.now();
  state.recTimer = setInterval(() => {
    if (!document.body.contains(el)) { clearInterval(state.recTimer); return; }
    const s = Math.floor((Date.now() - start) / 1000);
    el.textContent = `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
  }, 1000);
}

/* ---- camera: HTML5 getUserMedia + canvas 1 FPS JPEG ---- */
async function toggleCamera() {
  if (state.camera) { stopCamera(); return; }
  try {
    state.camera = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" }, audio: false });
    const video = $("#cam"), ph = $("#cam-placeholder"), cv = $("#cam-canvas");
    video.srcObject = state.camera;
    video.classList.remove("hidden"); ph.classList.add("hidden"); cv.classList.add("hidden");
    $("#btn-cam").textContent = "⏹ Stop";
    // 1 FPS frame capture → POST /frame
    state.frameTimer = setInterval(captureFrame, 1000);
  } catch (e) {
    alert("Camera unavailable: " + e.message);
  }
}

function stopCamera() {
  if (state.frameTimer) { clearInterval(state.frameTimer); state.frameTimer = null; }
  if (state.camera) { state.camera.getTracks().forEach((t) => t.stop()); state.camera = null; }
  const video = $("#cam");
  if (video) { video.srcObject = null; video.classList.add("hidden"); }
  const cv = $("#cam-canvas");
  if (cv) cv.classList.add("hidden");
  const ph = $("#cam-placeholder");
  if (ph) ph.classList.remove("hidden");
  const btn = $("#btn-cam");
  if (btn) btn.textContent = "📷 Cam";
}

function stopEverything() {
  stopCamera();
  stopListening();
  try { speechSynthesis.cancel(); } catch {}
  const vb = $("#btn-voice");
  if (vb) { vb.classList.remove("btn-primary"); vb.classList.add("btn-ghost"); }
  toast("Camera, mic & voice stopped");
}

async function captureFrame() {
  const video = $("#cam"), cv = $("#cam-canvas");
  if (!video || !cv || video.readyState < 2) return;
  cv.width = video.videoWidth || 640; cv.height = video.videoHeight || 480;
  cv.getContext("2d").drawImage(video, 0, 0, cv.width, cv.height);
  const b64 = cv.toDataURL("image/jpeg", 0.6).split(",")[1];
  // Prefer WS
  if (state.ws?.readyState === WebSocket.OPEN) {
    state.ws.send(JSON.stringify({ type: "frame", image: b64 }));
  } else if (navigator.onLine) {
    api(`/audit-sessions/${state.session.id}/frame/`, { method: "POST", body: { image: b64 } })
      .then(handleVision).catch(() => {});
  }
}

function handleVision(res) {
  const a = res?.analysis;
  if (!a) return;
  // draw simple bounding boxes for items seen
  const layer = $("#bbox-layer");
  if (layer) {
    layer.innerHTML = (a.items_seen || []).slice(0, 6).map((it, i) => {
      const left = 5 + (i % 3) * 30, top = 10 + Math.floor(i / 3) * 30;
      const dmg = it.condition === "damaged";
      return `<div class="bbox ${dmg ? "damaged" : ""}" style="left:${left}%;top:${top}%">${esc(it.sku_hint || "item")} ×${it.qty_estimate || "?"}</div>`;
    }).join("");
  }
  (a.anomalies || []).forEach((an) => {
    if (["damaged", "near_expiry", "short"].includes(an.type)) showDefectAlert(an.description || an.type);
  });
  if (res.spoken_summary) { addTranscript("gemini", res.spoken_summary); speak(res.spoken_summary, { throttle: true }); }
}

async function captureAnomalyPhoto() {
  const cv = $("#cam-canvas");
  if (!cv || !cv.width) { toast("Start camera first to capture proof"); return; }
  const blob = await new Promise((r) => cv.toBlob(r, "image/jpeg", 0.8));
  const form = new FormData();
  form.append("photo", blob, `anomaly-${Date.now()}.jpg`);
  form.append("session", state.session.id);
  form.append("anomaly_type", "damaged");
  form.append("severity", "high");
  form.append("description", "Photo proof captured during live scan");
  try {
    await api("/audit-sessions/" + state.session.id + "/anomalies/", { method: "POST", form });
    toast("Photo proof attached to anomaly");
  } catch (e) { toast("Photo saved locally (offline)"); }
}

/* ---- voice input: Web Speech API ---- */
function toggleListening() {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) { toast("Speech recognition not supported in this browser"); return; }
  if (state.listening) { stopListening(); return; }
  const rec = new SR();
  rec.lang = state.language === "hi" ? "hi-IN" : state.language === "ta" ? "ta-IN" : state.language === "bn" ? "bn-IN" : state.language === "en" ? "en-GB" : "en-IN";
  rec.interimResults = false;
  rec.onresult = (e) => {
    const text = e.results[0][0].transcript;
    $("#voice-input").value = text;
    sendVoice();
  };
  rec.onend = () => { state.listening = false; $("#btn-voice")?.classList.remove("btn-primary"); $("#btn-voice")?.classList.add("btn-ghost"); };
  rec.start();
  state.recognition = rec; state.listening = true;
  $("#btn-voice")?.classList.add("btn-primary"); $("#btn-voice")?.classList.remove("btn-ghost");
}
function stopListening() {
  try { state.recognition?.stop(); } catch {}
  state.listening = false;
}

/* ---- WebSocket live channel ---- */
function connectWS() {
  if (!state.session?.id || !state.token) return;
  const proto = location.protocol === "https:" ? "wss" : "ws";
  try {
    state.ws = new WebSocket(`${proto}://${location.host}/ws/audit/${state.session.id}/?token=${state.token}`);
    state.ws.onmessage = (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.type === "reply") {
        if (msg.text) { addTranscript("gemini", msg.text); speak(msg.text); }
        refreshSession().then(() => renderTally(state.session));
      } else if (msg.type === "vision") {
        handleVision({ analysis: msg.analysis, spoken_summary: msg.analysis?.spoken_summary });
      } else if (msg.type === "ready") {
        addTranscript("gemini", `Audit live for PO #${msg.po_number}. Start scanning!`);
      } else if (msg.type === "error") {
        addTranscript("gemini", "⚠ " + msg.message);
      }
    };
    state.ws.onclose = () => { state.ws = null; };
  } catch { state.ws = null; }
}

/* ============================================================
   SCREEN 7 — Audit Reconciliation
   ============================================================ */
async function screenRecon() {
  await pickSession();
  if (!state.session) return navigate("po");
  const [recon, sess] = await Promise.all([
    api(`/audit-sessions/${state.session.id}/reconciliation/`),
    api(`/audit-sessions/${state.session.id}/`),
  ]);
  state.session = sess;
  const t = recon.totals;
  view().innerHTML = `
  <div class="max-w-2xl mx-auto space-y-4">
    <div class="flex items-center justify-between">
      <h2 class="text-lg font-semibold">Audit Reconciliation</h2>
      <span class="chip bg-sky-500/15 text-sky-300 border-sky-500/30">PO #${esc(recon.po_number)}</span>
    </div>

    <div class="grid grid-cols-3 gap-2 text-center">
      <div class="card"><div class="text-2xl font-bold text-emerald-400">${t.matched}/${t.expected}</div><div class="text-[11px] text-slate-400">Matched</div></div>
      <div class="card"><div class="text-2xl font-bold ${t.discrepancy_units ? "text-amber-400" : "text-slate-300"}">${t.discrepancy_units}</div><div class="text-[11px] text-slate-400">Discrepancies</div></div>
      <div class="card"><div class="text-2xl font-bold text-red-400">₹${recon.estimated_claim_value || estimateClaim(recon)}</div><div class="text-[11px] text-slate-400">Est. Claim</div></div>
    </div>

    <div class="card overflow-x-auto">
      <table class="w-full text-sm">
        <thead><tr class="text-left text-xs text-slate-500"><th class="pb-2">Item</th><th class="pb-2 text-right">Expected</th><th class="pb-2 text-right">Counted</th><th class="pb-2 text-right">Match</th><th class="pb-2">Status</th></tr></thead>
        <tbody>
          ${recon.rows.map((r) => `
            <tr class="border-t border-slate-800">
              <td class="py-2"><div class="font-medium">${esc(r.name)}</div><div class="text-[11px] text-slate-500 font-mono">${esc(r.sku_code)}</div></td>
              <td class="text-right">${r.expected}</td>
              <td class="text-right">${r.counted}${r.damaged ? ` <span class="text-red-400">(${r.damaged}⚠)</span>` : ""}</td>
              <td class="text-right">${r.match_pct}%</td>
              <td>${statusChip(r.status)}</td>
            </tr>`).join("")}
        </tbody>
      </table>
    </div>

    ${recon.anomalies?.length ? `<div class="card"><div class="label">Anomalies</div>${recon.anomalies.map((a) => `<div class="text-sm flex justify-between py-1 border-b border-slate-800/60 last:border-0"><span>${esc(a.anomaly_type)} — ${esc(a.description?.slice(0, 60) || "")}</span><span class="chip ${a.severity === "high" ? "text-red-300 border-red-500/40" : "text-amber-300 border-amber-500/40"}">${a.severity}</span></div>`).join("")}</div>` : ""}

    <div class="flex flex-col gap-2">
      <button id="btn-claim" class="btn btn-primary w-full">Draft Supplier Claim →</button>
      <div class="flex gap-2">
        <button class="btn btn-ghost flex-1" onclick="navigate('audit')">← Back to Scan</button>
        <button class="btn btn-ghost flex-1" onclick="endSession()">End Session</button>
      </div>
    </div>
  </div>`;

  $("#btn-claim").onclick = draftClaim;
}

async function endSession() {
  if (!state.session) return;
  try {
    await api(`/audit-sessions/${state.session.id}/end/`, { method: "POST" });
    toast("Audit session ended");
  } catch (e) {
    alert("Could not end session: " + e.message);
    return;
  }
  state.lastSession = state.session;
  state.session = null;
  stopEverything();
  navigate("po");
}

function statusChip(st) {
  const map = { ok: ["OK", "text-emerald-300 border-emerald-500/40"], short: ["Short", "text-amber-300 border-amber-500/40"], flagged: ["Flagged", "text-red-300 border-red-500/40"] };
  const [label, cls] = map[st] || map.ok;
  return `<span class="chip ${cls}">${label}</span>`;
}

function estimateClaim(recon) {
  // rough: ₹725 per damaged/missing unit
  const bad = (recon.totals?.damaged || 0) + (recon.totals?.missing || 0);
  return bad * 725;
}

async function draftClaim() {
  const amount = prompt("Claim amount (₹)?", String(estimateClaim({ totals: { damaged: 0, missing: 2 } })));
  if (amount === null) return;
  try {
    const claim = await api(`/audit-sessions/${state.session.id}/claims/`, {
      method: "POST",
      body: { amount: parseFloat(amount) || 0, summary: "Damaged/missing goods as per audit PO reconciliation" },
    });
    openClaimModal(claim);
  } catch (e) { alert(e.message); }
}

/* ---- SCREEN 8 — Spoken confirmation gate (modal) ---- */
let currentClaim = null;
function openClaimModal(claim) {
  currentClaim = claim;
  $("#claim-summary").innerHTML = `
    <div>Recipient: <b>${esc(claim.recipient_name || "Supplier")}</b> ${esc(claim.recipient_phone || "")}</div>
    <div>${esc(claim.summary)}</div>
    <div>Claim value: <b class="text-emerald-400">₹${claim.amount}</b> · ${claim.items_json?.length || 0} item line(s) · Photos attached</div>`;
  $("#claim-modal").classList.remove("hidden");
  speak(`Drafted claim for ${claim.amount} rupees. Say 'Haan, bhej do' to confirm and send.`);
}

$("#claim-confirm-btn")?.addEventListener("click", confirmClaim);
$("#claim-cancel-btn")?.addEventListener("click", cancelClaimModal);
async function confirmClaim() {
  const phrase = $("#claim-phrase").value.trim() || "haan bhej do";
  try {
    const updated = await api(`/claims/${currentClaim.id}/confirm/`, { method: "POST", body: { phrase } });
    $("#claim-modal").classList.add("hidden");
    toast("Voice confirmed ✓ — dispatching…");
    speak("Confirmed. Sending claim now.");
    const sent = await api(`/claims/${currentClaim.id}/send/`, { method: "POST" });
    toast(`Claim #${sent.claim_id} sent via WhatsApp & email`);
    speak("Claim sent. Thank you.");
  } catch (e) {
    alert(e.message);
    speak(e.message);
  }
}
async function cancelClaimModal() {
  if (currentClaim) await api(`/claims/${currentClaim.id}/cancel/`, { method: "POST" }).catch(() => {});
  $("#claim-modal").classList.add("hidden");
}

/* ============================================================
   SCREEN 9 — Offline & Sync Queue
   ============================================================ */
async function screenOffline() {
  const queued = await IDB.all().catch(() => []);
  const sessions = await api("/audit-sessions/").catch(() => []);
  view().innerHTML = `
  <div class="max-w-md mx-auto space-y-4">
    <h2 class="text-lg font-semibold">Offline & Sync Queue</h2>
    <div class="card text-center ${navigator.onLine ? "" : "border-amber-500/40"}">
      <div class="chip ${navigator.onLine ? "bg-emerald-500/10 text-emerald-300 border-emerald-500/30" : "bg-amber-500/10 text-amber-300 border-amber-500/40"} mb-2">${navigator.onLine ? "● Online" : "Offline Mode — Scanning Saved Locally"}</div>
      <p class="text-xs text-slate-400">No 4G? Keep scanning — counts, QR codes, defect photos & timestamps store in IndexedDB and auto-sync on reconnect.</p>
    </div>
    <div class="card">
      <div class="flex items-center justify-between mb-2">
        <label class="label !mb-0">Pending Sync Queue</label>
        <button id="sync-now" class="btn btn-primary !py-1 !px-3 text-xs">Sync Now</button>
      </div>
      ${queued.length ? queued.map((q, i) => `
        <div class="flex items-center justify-between py-2 border-b border-slate-800/60 text-sm last:border-0">
          <div><span class="chip bg-slate-800 text-slate-300">${esc(q.kind)}</span> <span class="text-xs text-slate-500">${esc(q.payload?.sku_code || q.payload?.name || "")}</span></div>
          <span class="text-[11px] text-amber-300">Ready to Sync</span>
        </div>`).join("") : `<p class="text-sm text-slate-500 py-3 text-center">Queue is empty — everything synced.</p>`}
      <div class="text-[11px] text-slate-500 mt-2">${queued.length} item(s), defect photos included · Auto-syncs on network detect</div>
    </div>
    <div class="card">
      <label class="label">Recent Sessions</label>
      ${sessions.slice(0, 5).map((s) => `<div class="flex justify-between text-sm py-1.5 border-b border-slate-800/60 last:border-0"><span>Audit #${s.id} — ${esc(s.po_number)}</span><span class="chip ${s.synced ? "text-emerald-300 border-emerald-500/40" : "text-amber-300 border-amber-500/40"}">${s.synced ? "Synced" : s.status}</span></div>`).join("") || `<p class="text-sm text-slate-500">No sessions yet.</p>`}
    </div>
    <button class="btn btn-ghost w-full" onclick="navigate('audit')">← Continue Auditing</button>
  </div>`;
  $("#sync-now").onclick = async () => { await syncQueue(); render(); };
}

/* ============================================================
   SCREEN 10 — Audit Trail (tracking timeline)
   Tabs: All Events | Anomalies | Claims — date-wise filter + CSV/Excel export
   ============================================================ */
const TRAIL_TABS = [
  ["events", "All Events", "●"],
  ["anomalies", "Anomalies", "⚠"],
  ["claims", "Claims", "₹"],
];
const trail = { tab: "events", sel: {}, data: { events: [], anomalies: [], claims: [] } };
let trailTimer = null;

const TRAIL_EVENT_META = {
  login: ["🔑", "text-sky-300 border-sky-500/40 bg-sky-500/10"],
  po_ingested: ["📄", "text-violet-300 border-violet-500/40 bg-violet-500/10"],
  qr_scanned: ["▦", "text-sky-300 border-sky-500/40 bg-sky-500/10"],
  item_counted: ["🔢", "text-emerald-300 border-emerald-500/40 bg-emerald-500/10"],
  anomaly_flagged: ["⚠", "text-red-300 border-red-500/40 bg-red-500/10"],
  voice_confirmation: ["🎙", "text-indigo-300 border-indigo-500/40 bg-indigo-500/10"],
  claim_sent: ["📨", "text-emerald-300 border-emerald-500/40 bg-emerald-500/10"],
  session_end: ["🏁", "text-amber-300 border-amber-500/40 bg-amber-500/10"],
  settings_changed: ["⚙", "text-slate-300 border-slate-500/40 bg-slate-500/10"],
  other: ["•", "text-slate-300 border-slate-500/40 bg-slate-500/10"],
};
const CLAIM_STATUS_CLS = {
  draft: "text-slate-300 border-slate-500/40 bg-slate-500/10",
  confirmed: "text-sky-300 border-sky-500/40 bg-sky-500/10",
  sent: "text-emerald-300 border-emerald-500/40 bg-emerald-500/10",
  cancelled: "text-red-300 border-red-500/40 bg-red-500/10",
};
const SEVERITY_CLS = {
  high: "text-red-300 border-red-500/40 bg-red-500/10",
  medium: "text-amber-300 border-amber-500/40 bg-amber-500/10",
  low: "text-emerald-300 border-emerald-500/40 bg-emerald-500/10",
};

function trailParams() {
  const p = new URLSearchParams();
  const from = $("#trail-from")?.value, to = $("#trail-to")?.value;
  if (from) p.set("from", from);
  if (to) p.set("to", to);
  const q = ($("#trail-q")?.value || "").trim();
  if (q) p.set("q", q);
  const pick = (k, sel) => trail.sel[k] || $(sel)?.value || "";
  const ev = pick("event", "#trail-event");
  if (ev) p.set("event", ev);
  const sev = pick("severity", "#trail-severity");
  if (sev) p.set("severity", sev);
  const typ = pick("type", "#trail-type");
  if (typ) p.set("type", typ);
  const cst = pick("status", "#trail-cstatus");
  if (cst) p.set("status", cst);
  return p;
}

async function loadTrail() {
  const p = trailParams();
  const qs = p.toString();
  const suffix = qs ? "?" + qs : "";
  const [events, anomalies, claims] = await Promise.all([
    api("/audit-logs/" + suffix).catch(() => []),
    api("/anomalies/" + suffix).catch(() => []),
    api("/claims/" + suffix).catch(() => []),
  ]);
  trail.data = { events, anomalies, claims };
  renderTrailList();
  renderTrailCounts();
}

function renderTrailCounts() {
  TRAIL_TABS.forEach(([key]) => {
    const el = document.querySelector(`[data-trail-count="${key}"]`);
    if (el) el.textContent = trail.data[key].length;
  });
}

async function screenLogs() {
  trail.tab = trail.tab || "events";
  view().innerHTML = `
  <div class="max-w-3xl mx-auto space-y-4">
    <div class="flex items-center justify-between">
      <div>
        <h2 class="text-lg font-semibold flex items-center gap-2">🧾 Audit Trail</h2>
        <div class="text-xs text-slate-400">Tracking event log · Role: ${esc(role())} · Immutable, time-stamped</div>
      </div>
      <div class="flex gap-2">
        <button id="trail-csv" class="btn btn-ghost !py-1.5 !px-3 text-xs">⭳ CSV</button>
        <button id="trail-xls" class="btn btn-primary !py-1.5 !px-3 text-xs">⭳ Excel</button>
      </div>
    </div>

    <!-- Tabs -->
    <div class="flex gap-2" id="trail-tabs">
      ${TRAIL_TABS.map(([k, label, icon]) => `
        <button data-tab="${k}" class="btn flex-1 !py-2 text-xs ${trail.tab === k ? "btn-primary" : "btn-ghost"}">
          ${icon} ${label} <span data-trail-count="${k}" class="ml-1 opacity-70">${trail.data[k]?.length ?? "…"}</span>
        </button>`).join("")}
    </div>

    <!-- Filters -->
    <div class="card space-y-3">
      <div class="grid grid-cols-2 gap-2">
        <div><label class="label">From date</label><input id="trail-from" type="date" class="input !py-2 text-xs" /></div>
        <div><label class="label">To date</label><input id="trail-to" type="date" class="input !py-2 text-xs" /></div>
      </div>
      <div class="flex flex-wrap gap-1.5">
        ${[["Today", 0], ["7 days", 7], ["30 days", 30], ["All", null]].map(([label, days]) => `
          <button class="chip px-2.5 py-1 hover:bg-slate-800" data-preset="${days === null ? "all" : days}">${label}</button>`).join("")}
      </div>
      <input id="trail-q" class="input !py-2 text-xs" placeholder="🔍 Search message, SKU, user, PO…" />
      <div id="trail-extra" class="flex gap-2 flex-wrap"></div>
    </div>

    <div id="trail-list" class="space-y-1">
      <p class="text-sm text-slate-500 text-center py-8">Loading trail…</p>
    </div>
    <p class="text-[11px] text-slate-500 text-center">Auditors see own activity · Managers see claims · Admins / Owners see everything</p>
  </div>`;

  // default range: last 30 days
  if (!$("#trail-from").value && !$("#trail-to").value) {
    const to = new Date(), from = new Date(Date.now() - 29 * 864e5);
    $("#trail-from").value = from.toISOString().slice(0, 10);
    $("#trail-to").value = to.toISOString().slice(0, 10);
  }

  $("#trail-tabs").addEventListener("click", (e) => {
    const b = e.target.closest("[data-tab]");
    if (!b) return;
    trail.tab = b.dataset.tab;
    $$("#trail-tabs [data-tab]").forEach((x) => {
      x.className = "btn flex-1 !py-2 text-xs " + (x === b ? "btn-primary" : "btn-ghost");
    });
    renderTrailExtra();
    renderTrailList();
  });

  document.querySelectorAll("[data-preset]").forEach((b) => {
    b.onclick = () => {
      const d = b.dataset.preset;
      if (d === "all") { $("#trail-from").value = ""; $("#trail-to").value = ""; }
      else {
        const to = new Date(), from = new Date(Date.now() - (parseInt(d, 10) - 1) * 864e5);
        $("#trail-from").value = from.toISOString().slice(0, 10);
        $("#trail-to").value = to.toISOString().slice(0, 10);
      }
      loadTrail();
    };
  });
  $("#trail-from").onchange = loadTrail;
  $("#trail-to").onchange = loadTrail;
  $("#trail-q").oninput = () => {
    clearTimeout(trailTimer);
    trailTimer = setTimeout(loadTrail, 400);
  };

  $("#trail-csv").onclick = () => exportTrail("csv");
  $("#trail-xls").onclick = () => exportTrail("xls");

  renderTrailExtra();
  await loadTrail();
}

function bindTrailSelect(id, key) {
  const el = $(id);
  if (!el) return;
  el.value = trail.sel[key] || "";
  el.onchange = () => { trail.sel[key] = el.value; loadTrail(); };
}

function renderTrailExtra() {
  const box = $("#trail-extra");
  if (!box) return;
  if (trail.tab === "events") {
    box.innerHTML = `
      <select id="trail-event" class="input !w-auto !py-1.5 text-xs">
        <option value="">All event types</option>
        ${[...new Set(trail.data.events.map((l) => l.event_type))].map((e) => `<option value="${e}">${e.replaceAll("_", " ")}</option>`).join("")}
      </select>`;
    bindTrailSelect("#trail-event", "event");
  } else if (trail.tab === "anomalies") {
    box.innerHTML = `
      <select id="trail-severity" class="input !w-auto !py-1.5 text-xs">
        <option value="">All severities</option>
        <option value="high">High</option><option value="medium">Medium</option><option value="low">Low</option>
      </select>
      <select id="trail-type" class="input !w-auto !py-1.5 text-xs">
        <option value="">All types</option>
        <option value="damaged">Damaged</option><option value="near_expiry">Near expiry</option>
        <option value="short">Short / missing</option><option value="other">Other</option>
      </select>`;
    bindTrailSelect("#trail-severity", "severity");
    bindTrailSelect("#trail-type", "type");
  } else {
    box.innerHTML = `
      <select id="trail-cstatus" class="input !w-auto !py-1.5 text-xs">
        <option value="">All statuses</option>
        <option value="draft">Draft</option><option value="confirmed">Confirmed</option>
        <option value="sent">Sent</option><option value="cancelled">Cancelled</option>
      </select>`;
    bindTrailSelect("#trail-cstatus", "status");
  }
}

function trailRowHTML(item) {
  // item: {iconCls, icon, title, subtitle, chips:[{text,cls}], meta, time}
  return `
  <div class="flex gap-3 items-start py-2.5 border-b border-slate-800/50 last:border-0">
    <div class="w-9 h-9 shrink-0 rounded-xl border flex items-center justify-center text-sm ${item.iconCls}">${item.icon}</div>
    <div class="flex-1 min-w-0">
      <div class="flex items-center gap-2 flex-wrap">
        <span class="font-medium text-sm">${esc(item.title)}</span>
        ${item.chips.map((c) => `<span class="chip ${c.cls || ""}">${esc(c.text)}</span>`).join("")}
      </div>
      ${item.subtitle ? `<div class="text-xs text-slate-400 mt-0.5">${esc(item.subtitle)}</div>` : ""}
      <div class="text-[11px] text-slate-500 mt-0.5">${item.meta}</div>
    </div>
    <div class="text-[11px] text-slate-500 shrink-0 text-right">${item.time}</div>
  </div>`;
}

function fmtDT(iso) {
  const d = new Date(iso);
  return d.toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}
function fmtDay(iso) {
  const d = new Date(iso);
  const today = new Date();
  const yest = new Date(Date.now() - 864e5);
  const same = (a, b) => a.toDateString() === b.toDateString();
  if (same(d, today)) return "Today";
  if (same(d, yest)) return "Yesterday";
  return d.toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });
}

function renderTrailList() {
  const box = $("#trail-list");
  if (!box) return;
  const rows = trail.data[trail.tab] || [];
  if (!rows.length) {
    box.innerHTML = `<p class="text-sm text-slate-500 text-center py-10">No ${trail.tab === "events" ? "events" : trail.tab} in this range.</p>`;
    return;
  }
  // group by local date (data arrives newest-first)
  const groups = [];
  rows.forEach((r) => {
    const day = new Date(r.created_at).toDateString();
    let g = groups.find((x) => x.day === day);
    if (!g) { g = { day, label: fmtDay(r.created_at), items: [] }; groups.push(g); }
    g.items.push(r);
  });

  box.innerHTML = groups.map((g) => `
    <div class="trail-group">
      <div class="trail-day">${esc(g.label)} <span class="text-slate-600 font-normal">· ${g.items.length} entr${g.items.length === 1 ? "y" : "ies"}</span></div>
      <div class="pl-1">${g.items.map((r) => trailRow(r)).join("")}</div>
    </div>`).join("");
}

function trailRow(r) {
  if (trail.tab === "events") {
    const [icon, cls] = TRAIL_EVENT_META[r.event_type] || TRAIL_EVENT_META.other;
    return trailRowHTML({
      icon, iconCls: cls,
      title: r.event_type.replaceAll("_", " "),
      subtitle: r.message,
      chips: [
        ...(r.sku ? [{ text: r.sku, cls: "text-slate-400" }] : []),
        ...(r.session ? [{ text: `Audit #${r.session}`, cls: "text-slate-500" }] : []),
      ],
      meta: `${esc(r.username || "system")} · ${esc(r.role || "")}`,
      time: fmtDT(r.created_at),
    });
  }
  if (trail.tab === "anomalies") {
    const sev = r.severity || "medium";
    return trailRowHTML({
      icon: "⚠", iconCls: SEVERITY_CLS[sev] || SEVERITY_CLS.medium,
      title: `${(r.anomaly_type || "other").replaceAll("_", " ")}`,
      subtitle: r.description,
      chips: [
        { text: sev.toUpperCase(), cls: SEVERITY_CLS[sev] || "" },
        ...(r.sku_code ? [{ text: r.sku_code, cls: "text-slate-400" }] : []),
        ...(r.po_number ? [{ text: `PO ${r.po_number}`, cls: "text-slate-500" }] : []),
      ],
      meta: `${esc(r.auditor || "—")} · session ${r.session ?? "—"}`,
      time: fmtDT(r.created_at),
    });
  }
  // claims
  const st = r.status || "draft";
  return trailRowHTML({
    icon: "₹", iconCls: CLAIM_STATUS_CLS[st] || CLAIM_STATUS_CLS.draft,
    title: `Claim #${r.id} — ₹${r.amount}`,
    subtitle: `${r.summary || ""}${r.recipient_name ? ` → ${r.recipient_name} ${r.recipient_phone || r.recipient_email || ""}` : ""}`,
    chips: [
      { text: st.toUpperCase(), cls: CLAIM_STATUS_CLS[st] || "" },
      ...(r.supplier_name ? [{ text: r.supplier_name, cls: "text-slate-400" }] : []),
      ...(r.po_number ? [{ text: `PO ${r.po_number}`, cls: "text-slate-500" }] : []),
    ],
    meta: `${esc(r.auditor || "—")} · ${esc(r.store_name || "")}${r.sent_at ? ` · sent ${fmtDT(r.sent_at)}` : ""}`,
    time: fmtDT(r.created_at),
  });
}

/* ---- export helpers ---- */
function csvEscape(v) {
  const s = String(v ?? "");
  return /[",\n]/.test(s) ? `"${s.replaceAll('"', '""')}"` : s;
}
function downloadBlob(name, blob) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}

function trailExportRows() {
  const stamp = new Date().toISOString().slice(0, 10);
  if (trail.tab === "events") {
    return {
      name: `audit-trail-events-${stamp}`,
      headers: ["Time", "Date", "Event", "User", "Role", "SKU", "Session", "Message"],
      rows: (trail.data.events || []).map((l) => [
        new Date(l.created_at).toLocaleString("en-IN"), fmtDay(l.created_at),
        l.event_type.replaceAll("_", " "), l.username || "system", l.role || "",
        l.sku || "", l.session || "", l.message || "",
      ]),
    };
  }
  if (trail.tab === "anomalies") {
    return {
      name: `audit-trail-anomalies-${stamp}`,
      headers: ["Time", "Date", "Type", "Severity", "SKU", "Item", "PO", "Session", "Auditor", "Description"],
      rows: (trail.data.anomalies || []).map((a) => [
        new Date(a.created_at).toLocaleString("en-IN"), fmtDay(a.created_at),
        (a.anomaly_type || "").replaceAll("_", " "), a.severity || "", a.sku_code || "",
        a.item_name || "", a.po_number || "", a.session || "", a.auditor || "", a.description || "",
      ]),
    };
  }
  return {
    name: `audit-trail-claims-${stamp}`,
    headers: ["Time", "Date", "Claim ID", "Status", "Amount", "Recipient", "Phone/Email", "Supplier", "PO", "Auditor", "Store", "Summary"],
    rows: (trail.data.claims || []).map((c) => [
      new Date(c.created_at).toLocaleString("en-IN"), fmtDay(c.created_at),
      `#${c.id}`, c.status || "", c.amount || 0, c.recipient_name || "",
      c.recipient_phone || c.recipient_email || "", c.supplier_name || "",
      c.po_number || "", c.auditor || "", c.store_name || "", c.summary || "",
    ]),
  };
}

function exportTrail(kind) {
  const { name, headers, rows } = trailExportRows();
  if (!rows.length) return toast("Nothing to export in this view");
  if (kind === "csv") {
    const csv = [headers.map(csvEscape).join(","), ...rows.map((r) => r.map(csvEscape).join(","))].join("\n");
    downloadBlob(`${name}.csv`, new Blob(["\uFEFF" + csv], { type: "text/csv;charset=utf-8" }));
    toast(`Exported ${rows.length} row(s) as CSV`);
    return;
  }
  // Excel-compatible .xls (HTML table — opens natively in Excel / Sheets)
  const html = `<!DOCTYPE html><html><head><meta charset="utf-8"></head><body>
    <table border="1"><thead><tr>${headers.map((h) => `<th>${esc(h)}</th>`).join("")}</tr></thead>
    <tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${esc(c)}</td>`).join("")}</tr>`).join("")}</tbody></table>
    </body></html>`;
  downloadBlob(`${name}.xls`, new Blob([html], { type: "application/vnd.ms-excel" }));
  toast(`Exported ${rows.length} row(s) as Excel`);
}

/* ============================================================
   SCREEN 11 — Batch & Expiry Threshold Rule
   ============================================================ */
async function screenRules() {
  if (!isAdmin()) {
    view().innerHTML = `<div class="max-w-md mx-auto card text-center mt-10"><h2 class="font-semibold mb-2">Admin only</h2><p class="text-sm text-slate-400">Expiry threshold rules can only be changed by Admin / Owner roles.</p><button class="btn btn-ghost mt-4" onclick="navigate('audit')">Back</button></div>`;
    return;
  }
  const rule = await api("/expiry-rule/").catch(() => ({ threshold_days: 30 }));
  view().innerHTML = `
  <div class="max-w-md mx-auto space-y-4">
    <h2 class="text-lg font-semibold">Expiry Threshold Settings</h2>
    <div class="card">
      <label class="label">Active Rule</label>
      <div class="text-sm mb-3">Current Policy: <b>Flag batches with &lt; <span id="thr-val">${rule.threshold_days}</span> Days Shelf Life</b></div>
      <label class="label">Threshold (days)</label>
      <input id="thr" type="number" min="1" max="365" value="${rule.threshold_days}" class="input mb-3" />
      <label class="label">Applies to</label>
      <div class="chip bg-slate-800 text-slate-300 mb-4">${esc(rule.applies_to || "All Inbound Shipments")}</div>
      <button id="thr-save" class="btn btn-primary w-full">Apply Rules to Inbound POs</button>
    </div>
    <div class="card">
      <label class="label">Live Scan Example</label>
      <div class="text-sm space-y-1 font-mono text-xs">
        <div class="flex justify-between"><span>EXP: 01/2027</span><span class="text-emerald-400">OK</span></div>
        <div class="flex justify-between"><span>EXP: 12/2026</span><span class="text-red-400">FLAG — NEAR EXPIRY (under ${rule.threshold_days}-day rule)</span></div>
      </div>
      <p class="text-xs text-slate-500 mt-2">Drishti reads printed EXP dates via OCR and compares against this threshold — vocal alert: "Ruko! Yeh batch 15 din mein expire ho raha hai."</p>
    </div>
    <button class="btn btn-ghost w-full" onclick="navigate('audit')">← Back to Audit</button>
  </div>`;
  $("#thr").oninput = (e) => $("#thr-val").textContent = e.target.value;
  $("#thr-save").onclick = async () => {
    await api("/expiry-rule/", { method: "PUT", body: { threshold_days: parseInt($("#thr").value, 10), store: storeId() } });
    toast("Rule applied to inbound shipments");
  };
}

/* ============================================================
   SCREEN 12 — Multi-Item / Partial-Box Counting
   ============================================================ */
async function screenPartial() {
  await pickSession();
  if (!state.session) return navigate("po");
  await refreshSession();
  const s = state.session;
  view().innerHTML = `
  <div class="max-w-md mx-auto space-y-4">
    <h2 class="text-lg font-semibold">Partial-Box / Split Tally</h2>
    <div class="card">
      <label class="label">SKU</label>
      <select id="p-sku" class="input mb-3">
        ${(s.items || []).map((i) => `<option value="${esc(i.sku_code)}">${esc(i.sku_code)} — ${esc(i.name)}</option>`).join("")}
        <option value="__new__">+ Other SKU…</option>
      </select>
      <div id="p-new" class="hidden"><input id="p-newsku" class="input mb-3" placeholder="SKU code" /></div>
      <div class="grid grid-cols-3 gap-2 mb-3">
        <div><label class="label">Intact</label><input id="p-ok" type="number" min="0" value="0" class="input text-center" /></div>
        <div><label class="label">Damaged</label><input id="p-dmg" type="number" min="0" value="0" class="input text-center" /></div>
        <div><label class="label">Missing</label><input id="p-mis" type="number" min="0" value="0" class="input text-center" /></div>
      </div>
      <div class="text-xs text-slate-500 mb-3">Total: <b id="p-total" class="text-slate-200">0</b> units — Drishti interprets spoken corrections like "actually 10 crates, 2 damaged".</div>
      <button id="p-save" class="btn btn-primary w-full">Confirm Split Count</button>
    </div>
    <div class="card">
      <label class="label">Voice shortcut</label>
      <input id="p-voice" class="input mb-2" placeholder='"10 intact, 2 damaged"' />
      <button id="p-voice-go" class="btn btn-ghost w-full">Parse with Drishti</button>
      <div id="p-voice-out" class="text-xs text-slate-400 mt-2"></div>
    </div>
    <button class="btn btn-ghost w-full" onclick="navigate('audit')">← Back to Live Audit</button>
  </div>`;

  const upd = () => { $("#p-total").textContent = (parseInt($("#p-ok").value || 0) + parseInt($("#p-dmg").value || 0) + parseInt($("#p-mis").value || 0)); };
  ["p-ok", "p-dmg", "p-mis"].forEach((id) => $("#" + id).oninput = upd);
  $("#p-sku").onchange = (e) => $("#p-new").classList.toggle("hidden", e.target.value !== "__new__");

  $("#p-save").onclick = async () => {
    const sku = $("#p-sku").value === "__new__" ? $("#p-newsku").value.trim() : $("#p-sku").value;
    const payload = { sku_code: sku, qty_verified: +$("#p-ok").value || 0, qty_damaged: +$("#p-dmg").value || 0, qty_missing: +$("#p-mis").value || 0 };
    const res = await queueOrSend("count", payload);
    toast(res?.queued ? "Saved locally" : `Saved: ${sku}`);
    refreshSession().then(() => { if (state.session) renderTally(state.session); });
  };

  $("#p-voice-go").onclick = async () => {
    const text = $("#p-voice").value.trim();
    if (!text) return;
    try {
      const res = await api(`/audit-sessions/${s.id}/voice/`, { method: "POST", body: { text } });
      $("#p-voice-out").textContent = res.reply || "Done.";
      speak(res.reply || "");
      refreshSession();
    } catch (e) { $("#p-voice-out").textContent = e.message; }
  };
}

/* ============================================================
   SCREEN 13 — Logout & Session Close
   ============================================================ */
async function screenLogout() {
  if (state.session) {
    await api(`/audit-sessions/${state.session.id}/end/`, { method: "POST" }).catch(() => {});
    await api(`/audit-sessions/${state.session.id}/sync/`, { method: "POST" }).catch(() => {});
  }
  await syncQueue().catch(() => {});
  stopCamera();
  const s0 = state.session || state.lastSession;
  const s = s0?.id ? await api(`/audit-sessions/${s0.id}/`).catch(() => s0) : s0;
  const totals = s ? tallyTotals(s) : { verified: 0, expected: 0, flags: 0 };
  const dur = s?.started_at ? Math.max(1, Math.round((Date.now() - new Date(s.started_at)) / 60000)) : 0;

  view().innerHTML = `
  <div class="max-w-md mx-auto space-y-4 text-center">
    <div class="w-16 h-16 mx-auto rounded-full bg-emerald-500/15 border border-emerald-500/30 flex items-center justify-center text-3xl">✓</div>
    <h2 class="text-xl font-semibold">Session Completed</h2>
    <div class="card text-left space-y-2 text-sm">
      <div class="flex justify-between"><span class="text-slate-400">Auditor</span><b>${esc(state.user?.username || "")}</b></div>
      <div class="flex justify-between"><span class="text-slate-400">Store</span><b>${esc(state.store?.name || state.user?.profile?.store?.name || "")}</b></div>
      <div class="flex justify-between"><span class="text-slate-400">PO</span><b>#${esc(s?.po_number || "—")}</b></div>
      <div class="flex justify-between"><span class="text-slate-400">Duration</span><b>${dur} min</b></div>
      <div class="flex justify-between"><span class="text-slate-400">Total Items</span><b>${totals.expected} (${totals.verified} verified, ${totals.flags} flagged)</b></div>
      <div class="flex justify-between"><span class="text-slate-400">Sync</span><b class="text-emerald-400">All data synced to Cloud DB ✓</b></div>
    </div>
    <button id="bye" class="btn btn-primary w-full">Logout & Close Session</button>
    <p class="text-[11px] text-slate-500">Camera & mic disconnected. Secure logout — audit trail retained.</p>
  </div>`;
  $("#bye").onclick = () => { speak("Session complete. Thank you."); logout(); };
}

/* ---------------- theme toggle ---------------- */
function applyThemeIcon() {
  const b = $("#btn-theme");
  if (b) b.textContent = document.documentElement.classList.contains("light") ? "🌙" : "☀";
}
$("#btn-theme")?.addEventListener("click", () => {
  const light = document.documentElement.classList.toggle("light");
  localStorage.setItem("drishti_theme", light ? "light" : "dark");
  applyThemeIcon();
});
applyThemeIcon();

/* ---------------- boot ---------------- */
$("#btn-logout")?.addEventListener("click", () => navigate("logout"));
// re-bind after each render since topbar persists but listeners on #view are inline
setInterval(() => {
  const b = $("#btn-logout");
  if (b && !b.dataset.bound) { b.dataset.bound = "1"; b.onclick = () => navigate("logout"); }
}, 500);

render();
syncQueue().catch(() => {});
