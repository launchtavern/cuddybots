const state = {
  bots: [],
  models: [],
  chats: [],
  knowledge: [],
  sharedMemories: [],
  botMemories: [],
  routines: [],
  tasks: [],
  activeTab: "chat",
  activeBotId: "general-assistant",
  activeChatId: null,
  streaming: false,
  local_srvOnline: false,
  local_srvStatus: null,
  localGgufs: [],
  chatSearchQuery: "",
  showArchivedChats: false,
  archivedCount: 0,
  renamingChatId: null,
  currentMessages: [],
  speakingMsgId: null,
  streamingChats: new Map(),
};

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

function fmtLocalTime(isoStr) {
  if (!isoStr) return "";
  try {
    const d = new Date(isoStr);
    if (isNaN(d.getTime())) return String(isoStr);
    return d.toLocaleString(undefined, { month: "short", day: "numeric", year: "numeric", hour: "numeric", minute: "2-digit" });
  } catch (_) {
    return String(isoStr);
  }
}

function syncComposerStreamUi() {
  const isCurStreaming = !!(state.activeChatId && state.streamingChats && state.streamingChats.has(state.activeChatId));
  const sendBtn = $("#btn-send");
  const stopBtn = $("#btn-stop");
  if (sendBtn) {
    sendBtn.disabled = isCurStreaming;
    sendBtn.textContent = isCurStreaming ? "Thinking..." : "Send";
    sendBtn.classList.toggle("hidden", isCurStreaming);
  }
  if (stopBtn) {
    stopBtn.classList.toggle("hidden", !isCurStreaming);
    stopBtn.disabled = false;
  }
}

function toast(msg) {
  const wrap = $("#toast-wrap");
  if (!wrap) return;
  const text = String(msg || "");
  const cat = text.split("(")[0].trim().slice(0, 28).toLowerCase();
  // P4: deduplicate rapid repeated toasts with same prefix & cap stack to 3
  Array.from(wrap.children).forEach((child) => {
    if (child.dataset && child.dataset.toastCat === cat) child.remove();
  });
  while (wrap.children.length >= 3) {
    wrap.firstElementChild.remove();
  }
  const el = document.createElement("div");
  el.className = "toast";
  el.dataset.toastCat = cat;
  el.textContent = text;
  wrap.appendChild(el);
  setTimeout(() => el.remove(), 3500);
}

async function api(url, opts = {}) {
  // Always send Content-Type: application/json on JSON API calls (opts.headers can no longer drop it).
  const { headers: callerHeaders, ...restOpts } = opts || {};
  const res = await fetch(url, {
    ...restOpts,
    headers: { "Content-Type": "application/json", ...(callerHeaders || {}) },
  });
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 && data && data.auth_required && typeof showMobileAuthModal === "function") {
    showMobileAuthModal();
  }
  if (!res.ok) throw new Error(data.error || ("HTTP " + res.status));
  return data;
}

function escHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function renderMarkdown(raw) {
  const blocks = [];
  let text = String(raw || "").replace(/```([a-zA-Z0-9_-]*)\n([\s\S]*?)```/g, (_, lang, code) => {
    const idx = blocks.length;
    blocks.push({ lang: lang || "code", code });
    return "@@CODEBLOCK_" + idx + "@@";
  });
  text = escHtml(text);
  text = text.replace(/`([^`]+)`/g, "<code>$1</code>");
  // Render labeled Markdown links before autolinking bare URLs.
  text = text.split(/(<code>[\s\S]*?<\/code>)/g).map(part => {
    if (part.startsWith("<code>")) return part;
    part = part.replace(/\[([^\[\]\n]+)\]\((https?:\/\/[^\s<>"\)]+)\)/g,
      (_, label, url) => '<a href="' + url + '" target="_blank" rel="noopener">' + label + '</a>');
    return part.split(/(<a\b[^>]*>[\s\S]*?<\/a>)/g).map(piece => {
      if (piece.startsWith("<a ")) return piece;
      return piece.replace(/(https?:\/\/[^\s<>"'\)\]]+)/g, '<a href="$1" target="_blank" rel="noopener">$1</a>');
    }).join("");
  }).join("");
  text = text.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  text = text.replace(/\*([^*]+)\*/g, "<em>$1</em>");
  text = text.replace(/^### (.+)$/gm, "<h4>$1</h4>");
  text = text.replace(/^## (.+)$/gm, "<h3>$1</h3>");
  text = text.replace(/^# (.+)$/gm, "<h2>$1</h2>");
  text = text.replace(/^&gt; (.+)$/gm, "<blockquote>$1</blockquote>");
  const lines = text.split("\n");
  const out = [];
  let inList = false;
  const tableCells = line => {
    let value = line.trim();
    if (value.startsWith("|")) value = value.slice(1);
    if (value.endsWith("|") && !value.endsWith("\\|")) value = value.slice(0, -1);
    const cells = [];
    let cell = "";
    for (let i = 0; i < value.length; i++) {
      if (value[i] === "\\" && value[i + 1] === "|") {
        cell += "|";
        i++;
      } else if (value[i] === "|") {
        cells.push(cell.trim());
        cell = "";
      } else {
        cell += value[i];
      }
    }
    cells.push(cell.trim());
    return cells;
  };
  for (let lineIndex = 0; lineIndex < lines.length; lineIndex++) {
    const line = lines[lineIndex];
    if (line.includes("|") && lineIndex + 1 < lines.length && lines[lineIndex + 1].includes("|")) {
      const headers = tableCells(line);
      const separators = tableCells(lines[lineIndex + 1]);
      if (headers.length === separators.length && separators.every(cell => /^:?-+:?$/.test(cell))) {
        if (inList) { out.push("</ul>"); inList = false; }
        const align = separators.map(cell => {
          if (cell.endsWith(":")) return cell.startsWith(":") ? "center" : "right";
          return cell.startsWith(":") ? "left" : "";
        });
        const renderCell = (tag, value, i) => "<" + tag + (tag === "th" ? ' scope="col"' : "") +
          (align[i] ? ' style="text-align:' + align[i] + '"' : "") + ">" + value + "</" + tag + ">";
        let table = '<div class="md-table-wrap"><table class="md-table"><thead><tr>' +
          headers.map((cell, i) => renderCell("th", cell, i)).join("") + "</tr></thead><tbody>";
        lineIndex += 2;
        while (lineIndex < lines.length && lines[lineIndex].trim() && lines[lineIndex].includes("|") &&
               !/^@@CODEBLOCK_/.test(lines[lineIndex])) {
          const row = tableCells(lines[lineIndex]);
          const count = Math.max(headers.length, row.length);
          table += "<tr>" + Array.from({length: count}, (_, i) => renderCell("td", row[i] || "", i)).join("") + "</tr>";
          lineIndex++;
        }
        lineIndex--;
        out.push(table + "</tbody></table></div>");
        continue;
      }
    }
    if (/^[-*] /.test(line)) {
      if (!inList) { out.push("<ul>"); inList = true; }
      out.push("<li>" + line.slice(2) + "</li>");
    } else {
      if (inList) { out.push("</ul>"); inList = false; }
      if (line.trim() === "") out.push("");
      else if (/^<(h[234]|blockquote)/.test(line) || /^@@CODEBLOCK_/.test(line)) out.push(line);
      else out.push("<p>" + line + "</p>");
    }
  }
  if (inList) out.push("</ul>");
  let html = out.join("\n");
  blocks.forEach((b, idx) => {
    const b64 = btoa(unescape(encodeURIComponent(b.code)));
    const snippet = '<div class="code-block-wrap"><div class="code-block-header"><span>' + escHtml(b.lang) +
      '</span><button type="button" class="btn btn-xs btn-ghost copy-code-btn" data-code="' + b64 + '">Copy</button></div><pre><code>' +
      escHtml(b.code) + "</code></pre></div>";
    html = html.replace("@@CODEBLOCK_" + idx + "@@", () => snippet);
  });
  return html;
}

function getBot(id) { return state.bots.find((b) => b.id === id) || state.bots[0]; }
function getModel(id) { return state.models.find((m) => m.id === id) || state.models[0]; }

// Clean display names for model dropdowns: never repeat "Local", never show raw URLs or IP:port.
function stripEndpointText(name) {
  let n = String(name || "");
  n = n.replace(/\s*[\(\[]\s*(?:https?:\/\/)?(?:localhost|\d{1,3}(?:\.\d{1,3}){3}|\[::1\]|0\.0\.0\.0)(?::\d+)?(?:\/[^\)\]]*)?\s*[\)\]]/gi, "");
  n = n.replace(/https?:\/\/\S+/gi, "");
  n = n.replace(/\b(?:localhost|\d{1,3}(?:\.\d{1,3}){3})(?::\d+)?(?:\/\S*)?/gi, "");
  return n.replace(/\s{2,}/g, " ").replace(/\s+[\u00b7\-]\s*$/, "").trim();
}

function cloudProviderLabel(m) {
  const hay = (String(m.base_url || "") + " " + String(m.id || "") + " " + String(m.name || "")).toLowerCase();
  if (m.provider === "anthropic" || hay.includes("anthropic")) return "Anthropic";
  if (hay.includes("gemini") || hay.includes("googleapis")) return "Google";
  if (hay.includes("openai.com") || hay.includes("openai")) return "OpenAI";
  if (hay.includes("x.ai") || hay.includes("xai") || hay.includes("grok")) return "xAI";
  if (hay.includes("openrouter")) return "OpenRouter";
  if (hay.includes("deepseek")) return "DeepSeek";
  return "";
}

function cleanModelName(m) {
  if (!m) return "";
  let n = stripEndpointText(m.name);
  if (m.is_local) {
    n = n.replace(/^\[?local\]?\s*[:\u00b7\-]?\s*/i, "").trim();
    if (/^llama-server$/i.test(n) || !n) n = "llama-server";
    return n;
  }
  n = n.replace(/\s*\(cloud\)\s*$/i, "").trim() || "Cloud model";
  return n;
}

function modelOptionLabel(m) {
  if (!m) return "";
  const n = cleanModelName(m);
  if (m.is_local) return "[Local] " + n;
  const prov = cloudProviderLabel(m);
  const withProv = prov && !n.toLowerCase().includes(prov.toLowerCase()) ? (n + " \u00b7 " + prov) : n;
  return "[Cloud] " + withProv;
}

function ggufOptionLabel(label) {
  let n = stripEndpointText(label).replace(/^\[?local\]?\s+/i, "").trim();
  return "[Local] " + (n || "GGUF model");
}

function fitModelLabel(full, available, measure) {
  full = String(full || "");
  const basic = fitBasicModelLabel(full, available, measure);
  if (!available || basic === full || !/starts when picked/i.test(full)) return basic;
  const prefix = (full.match(/^\[(Local|Cloud)\]\s*/) || [""])[0];
  const name = full.slice(prefix.length).replace(/\s*\([^()]*\)/g, " ")
    .replace(/\s*\[[^\[\]]*\]/g, " ").replace(/[\[\]()]/g, "")
    .replace(/\.gguf\b/ig, "").replace(/\s+/g, " ").trim();
  const provider = /^Ollama:\s*/i.test(name) ? "Ollama: " : "";
  const model = name.slice(provider.length);
  const tokens = model.split(/[\s_-]+/).filter(Boolean);
  const useful = tokens.filter(t => !/^(llama\.cpp|Instruct|GGUF|Latest|Uncensored)$/i.test(t));
  const quant = useful.filter(t => /^(I?Q\d|F16|BF16|F32)/i.test(t));
  const core = useful.filter(t => !quant.includes(t));
  const family = [];
  for (const t of core) {
    family.push(t);
    if (family.length >= 2) break;
  }
  const params = core.find(t => /^\d+(?:\.\d+)?[bm]$/i.test(t));
  const detailed = [prefix + name, provider + model, name, provider + useful.join("-"),
    useful.join("-"), provider + core.join("-"), core.join("-")];
  const compact = [];
  const minimal = [];
  if (family.length) {
    const f = family[0];
    const two = family.length > 1 && !/^(?:\d+(?:\.\d+)?)[bm]?$/i.test(family[1]) ? family.join("-") : f;
    for (const base of [two, f]) {
      const n = params && !base.split("-").includes(params) ? base + "-" + params : base;
      compact.push(provider + n, n);
      minimal.push(base);
    }
  }
  const fullStatus = " (starts when picked)";
  const shortStatus = " · on demand";
  // Preserve identifying model details before shortening the startup status.
  const tiers = [
    [detailed.concat(compact.filter(n => n && (!params || /-/.test(n)))), fullStatus],
    [detailed.concat(compact), shortStatus],
    [minimal, fullStatus],
    [minimal, shortStatus]
  ];
  for (const [names, status] of tiers) {
    for (const n of names) {
      if (n && measure(n + status) <= available) return n + status;
    }
  }
  return basic;
}

function fitBasicModelLabel(full, available, measure) {
  full = String(full || "");
  if (!available || measure(full) <= available) return full;
  const prefixMatch = full.match(/^\[(Local|Cloud)\]\s*/);
  const prefix = prefixMatch ? prefixMatch[0] : "";
  let name = full.slice(prefixMatch ? prefixMatch[0].length : 0).trim();
  const size = name.match(/(\d+(?:\.\d+)?)\s*GB/i);
  const suffix = size ? " " + size[1] + "GB" : "";
  name = name.replace(/\s*\([^()]*\)/g, " ").replace(/\s*\[[^\[\]]*\]/g, " ")
    .replace(/[\[\]()]/g, "").replace(/\.gguf\b/ig, "").replace(/\s+/g, " ").trim();

  let tokens = name.split(/[\s_-]+/).filter(Boolean);
  const redundant = /^(llama\.cpp|Instruct|GGUF|Latest|Uncensored|Ollama:)$/i;
  const useful = tokens.filter((t, i) => i === 0 || !redundant.test(t));
  const join = (ts) => ts.join("-");
  const candidates = [
    prefix + name + suffix,
    prefix + name,
    name + suffix,
    name,
    join(useful) + suffix,
    join(useful)
  ];
  const quant = useful.filter(t => /^(I?Q\d|F16|BF16|F32)/i.test(t));
  const core = useful.filter(t => !quant.includes(t));
  candidates.push(join(core));
  if (core.length) {
    // Keep the model family and parameter count as complete words.
    const family = core[0];
    const params = core.find(t => /^\d+(?:\.\d+)?[bm]$/i.test(t));
    if (params && params !== family) {
      candidates.push(family + "-" + params + (quant.length ? " " + quant[quant.length - 1] : ""));
      candidates.push(family + "-" + params + suffix);
      candidates.push(family + "-" + params);
    }
    for (let n = core.length - 1; n >= 1; n--) candidates.push(join(core.slice(0, n)));
  }
  for (const c of candidates) {
    if (!c) continue;
    if (measure(c) <= available) return c;
  }
  // Extremely narrow controls: keep a complete smaller token when possible.
  const fitting = tokens.filter(t => measure(t) <= available).sort((x, y) => measure(y) - measure(x));
  if (fitting.length) return fitting[0];
  let n = name.length;
  while (n > 1 && measure(name.slice(0, n)) > available) n--;
  return name.slice(0, n);
}

function fitModelSelectOptions() {
  const canvas = fitModelSelectOptions.canvas || (fitModelSelectOptions.canvas = document.createElement("canvas"));
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  document.querySelectorAll("select").forEach((sel) => {
    const isModel = sel.matches("#header-model-select, #chat-model-select") ||
      Array.from(sel.options).some((o) => o.dataset.fullModelLabel || /^\[(Local|Cloud)\] /.test(o.textContent));
    if (!isModel) return;
    if (fitModelSelectOptions.resize && !sel.__modelFitObserved) {
      fitModelSelectOptions.resize.observe(sel);
      sel.__modelFitObserved = true;
    }
    // Refit if changing a label changes the intrinsic width of the select.
    for (let pass = 0; pass < 4; pass++) {
      const cs = getComputedStyle(sel);
      ctx.font = (cs.fontStyle || "normal") + " " + cs.fontWeight + " " + cs.fontSize + " " + cs.fontFamily;
      const width = sel.getBoundingClientRect().width;
      const available = Math.max(40, (width > 0 ? width : 200) - (parseFloat(cs.paddingLeft) || 0) - (parseFloat(cs.paddingRight) || 0) - 36);
      const measure = (text) => ctx.measureText(text).width;
      let changed = false;
      Array.from(sel.options).forEach((opt) => {
        if (!opt.dataset.fullModelLabel) {
          if (!/^\[(Local|Cloud)\] /.test(opt.textContent)) return;
          opt.dataset.fullModelLabel = opt.textContent;
        }
        const full = opt.dataset.fullModelLabel;
        const label = fitModelLabel(full, available, measure);
        if (opt.textContent !== label) {
          opt.textContent = label;
          changed = true;
        }
      });
      const selected = sel.options[sel.selectedIndex];
      if (selected && selected.dataset.fullModelLabel) sel.title = selected.dataset.fullModelLabel;
      const after = sel.getBoundingClientRect().width;
      if (changed && width > 0 && after < width) {
        sel.style.width = "280px";
        sel.style.maxWidth = "100%";
        const stabilized = sel.getBoundingClientRect().width;
        if (stabilized < 180 && sel.parentElement) {
          sel.style.width = Math.min(280, Math.max(180, sel.parentElement.clientWidth)) + "px";
        }
        continue;
      }
      if (!changed || after === width) break;
    }
    Array.from(sel.options).forEach(opt => {
      if (opt.dataset.fullModelLabel) opt.title = opt.dataset.fullModelLabel;
    });
  });
}

if (window.ResizeObserver) {
  fitModelSelectOptions.resize = new ResizeObserver(() => scheduleModelLabelFit());
}

function scheduleModelLabelFit() {
  requestAnimationFrame(fitModelSelectOptions);
}
document.addEventListener("DOMContentLoaded", () => {
  scheduleModelLabelFit();
  const observer = new MutationObserver((records) => {
    if (records.some((r) => r.addedNodes && Array.from(r.addedNodes).some((n) =>
      n.nodeType === 1 && (n.matches("option, optgroup, select") || (n.querySelector && n.querySelector("option")))))) {
      scheduleModelLabelFit();
    }
  });
  observer.observe(document.body, { childList: true, subtree: true });
  document.addEventListener("change", (e) => {
    if (e.target && e.target.matches && e.target.matches("select")) scheduleModelLabelFit();
  });
});
window.addEventListener("resize", scheduleModelLabelFit);

// ---------------- Safe Storage ----------------
function safeStorageGet(key, fallback = null) {
  try {
    const v = localStorage.getItem(key);
    return v === null ? fallback : v;
  } catch (_) {
    return fallback;
  }
}

function safeStorageSet(key, value) {
  try {
    localStorage.setItem(key, value);
  } catch (_) {}
}

// ---------------- Theme ----------------
const APP_THEMES = ["dark", "light", "midnight", "forest", "amber", "high-contrast"];
const TEMP_COLORS = ["auto", "high-contrast", "cyan", "amber", "green"];

function applyTheme(theme) {
  if (!APP_THEMES.includes(theme)) theme = "dark";
  document.documentElement.setAttribute("data-theme", theme);
  safeStorageSet("lbs_theme", theme);
  const btn = $("#btn-theme");
  if (btn) {
    btn.textContent = theme === "light" ? "☀️" : "🌙";
    btn.setAttribute("aria-label", "Theme: " + theme + ". Toggle light or dark theme");
    btn.title = "Theme: " + theme + " (click to toggle Dark/Light)";
  }
  const sel = $("#settings-theme-select");
  if (sel) sel.value = theme;
  $$("[data-theme-pick]").forEach((b) => {
    b.classList.toggle("active", b.dataset.themePick === theme);
    b.setAttribute("aria-pressed", b.dataset.themePick === theme ? "true" : "false");
  });
  document.documentElement.style.colorScheme = theme === "light" ? "light" : "dark";
}

function applyTempColor(mode) {
  if (!TEMP_COLORS.includes(mode)) mode = "auto";
  document.documentElement.setAttribute("data-temp-color", mode);
  safeStorageSet("lbs_temp_color", mode);
  const sel = $("#settings-temp-color-select");
  if (sel) sel.value = mode;
}

function initTheme() {
  applyTheme(safeStorageGet("lbs_theme", "dark"));
  applyTempColor(safeStorageGet("lbs_temp_color", "auto"));
  const tsel = $("#settings-theme-select");
  if (tsel) tsel.onchange = () => applyTheme(tsel.value);
  $$("[data-theme-pick]").forEach((b) => { b.onclick = () => applyTheme(b.dataset.themePick); });
  const csel = $("#settings-temp-color-select");
  if (csel) csel.onchange = () => applyTempColor(csel.value);
}

function toggleTheme() {
  const cur = document.documentElement.getAttribute("data-theme") || "dark";
  if (cur === "light") {
    const prev = safeStorageGet("lbs_theme_dark_last", "dark");
    applyTheme(prev === "light" ? "dark" : prev);
  } else {
    safeStorageSet("lbs_theme_dark_last", cur);
    applyTheme("light");
  }
}

// ---------------- Modal ----------------
function openModal(title, htmlStr) {
  $("#modal-title").textContent = title;
  $("#modal-body").innerHTML = htmlStr;
  const card = $("#modal-card");
  card.setAttribute("role", "dialog");
  card.setAttribute("aria-modal", "true");
  card.setAttribute("aria-labelledby", "modal-title");
  card.setAttribute("tabindex", "-1");
  if ($("#modal-backdrop").classList.contains("hidden")) window.__modalReturnFocus = document.activeElement;
  $("#modal-backdrop").classList.remove("hidden");
}
function closeModal() {
  $("#modal-backdrop").classList.add("hidden");
  $("#modal-body").innerHTML = "";
  const previous = window.__modalReturnFocus;
  window.__modalReturnFocus = null;
  if (previous && previous.isConnected && typeof previous.focus === "function") {
    try { previous.focus({ preventScroll: true }); } catch (_) {}
  }
}

// ---------------- LocalSrv 1.5 Status ----------------
let localStatusPollInFlight = false;
async function refreshLocalSrvStatus() {
  if (localStatusPollInFlight) return;
  localStatusPollInFlight = true;
  try {
    const st = await api("/api/local-server/status");
    if (st.refreshing) return;
    state.local_srvOnline = !!st.online;
    state.local_srvStatus = st;
    state.localGgufs = st.local_ggufs || [];
    const dot = $("#local_srv-dot");
    const lbl = $("#local_srv-label");
    const btn = $("#btn-local_srv-toggle");
    dot.className = "status-dot " + (st.online ? "online" : "offline");
    lbl.textContent = st.online
      ? ("Online · " + (st.server_label || "Local model server"))
      : "Offline · Local model server";
    btn.textContent = st.online ? "Stop" : "Start";
    btn.disabled = !st.can_control || (st.online && st.batch_job_running);
    if (st.batch_job_running) {
      btn.title = "Batch job is running on this PC; stop/switch disabled until it finishes";
    } else if (st.online && !st.can_control) {
      btn.title = "Started outside Cuddybots; stop it from the app that launched it";
    } else {
      btn.title = st.online ? "Stop the local llama-server" : (st.can_control ? "Start the local llama-server" : "Start llama-server or Magnitude yourself, or set LOCAL_LLAMA_EXE and LOCAL_MODELS_DIR");
    }
    populateHeaderModelSelect();
    updateActiveModelHeader();
  } catch (_) {
  } finally {
    localStatusPollInFlight = false;
  }
}

async function toggleLocalSrvServer() {
  const btn = $("#btn-local_srv-toggle");
  btn.disabled = true;
  try {
    const ep = state.local_srvOnline ? "/api/local-server/stop" : "/api/local-server/start";
    const res = await api(ep, { method: "POST" });
    toast(res.message || res.error || "Updated local server");
    setTimeout(refreshLocalSrvStatus, 1800);
  } catch (e) {
    toast("Local server control error: " + e.message);
  } finally {
    btn.disabled = false;
  }
}

// ---------------- Navigation ----------------
function switchTab(tab) {
  state.activeTab = tab;
  $$(".nav-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  $$(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === "panel-" + tab));
  updateTopbar();
  if (tab === "store") loadStore();
  if (tab === "tasks") loadTasks();
  if (tab === "knowledge") loadKnowledgeAndMemories();
  if (tab === "routines") loadRoutines();
  if (tab === "models") { renderModels(); loadIntegrations(); loadBrowserStatus(); loadAgentSettings(); }
  $("#sidebar").classList.remove("open");
}

function updateTopbar() {
  if (state.activeTab === "chat") {
    const b = getBot(state.activeBotId);
    $("#topbar-title").textContent = b ? (b.emoji + " " + b.name) : "Chat";
    $("#topbar-sub").textContent = b ? b.role : "";
  } else {
    const titles = { arena: ["⚔️ Side-by-Side Model Arena", "Head-to-head speed, live GPU watts & real power cost vs cloud"], store: ["🛍️ Store & MCP Connectors", "One-click MCP servers, browser setup, starter bots & skills"], tasks: ["✅ Team Tasks", "Open & done tasks per bot"], knowledge: ["📚 Knowledge & Memory", "Business rules + team memory"], routines: ["⏱️ Scheduled Routines", "Automated recurring runs"], models: ["⚙️ Settings & Integrations", "Local & BYOK Cloud Models, Browser Setup & Staging"] };
    const [t, s] = titles[state.activeTab] || ["Cuddybots", ""];
    $("#topbar-title").textContent = t;
    $("#topbar-sub").textContent = s;
  }
}

// ---------------- Bots & Chats ----------------
async function loadBotsAndModels() {
  const [bRes, mRes] = await Promise.all([api("/api/bots"), api("/api/models")]);
  state.bots = bRes.bots || [];
  state.models = mRes.models || [];
  modelsInitialized = true;
  if (!state.bots.find((b) => b.id === state.activeBotId) && state.bots.length) {
    state.activeBotId = state.bots[0].id;
  }
  renderBots();
  populateModelSelects();
  populateBotSelects();
  await loadChatsForBot(state.activeBotId);
}

function renderBots() {
  const el = $("#bot-list");
  el.innerHTML = state.bots.map((b) => {
    const act = b.id === state.activeBotId ? " active" : "";
    return '<div class="bot-item' + act + '" data-bot-id="' + escHtml(b.id) + '">' +
      '<div class="bot-avatar" style="background:' + escHtml(b.color) + '">' + escHtml(b.emoji) + '</div>' +
      '<div class="bot-meta"><div class="bot-name">' + escHtml(b.name) + '</div><div class="bot-role">' + escHtml(b.role) + '</div></div>' +
      '<button class="btn btn-xs btn-ghost bot-edit-btn" data-edit-bot="' + escHtml(b.id) + '" title="Edit Bot">✎</button>' +
      "</div>";
  }).join("");
}

let modelSelectionRevision = 0;
let modelsInitialized = false;

function applyChatModelUi(mid) {
  const csel = $("#chat-model-select");
  if (!csel) return;
  const resolved = resolveLiveModelId(mid);
  if (resolved) csel.value = resolved;
  syncHeaderModelSelect(resolved);
  updateChatModelBadge(resolved);
  const m = getModel(resolved);
  const hint = $("#composer-hint");
  if (hint && resolved) hint.textContent = "Model: " + (m ? modelOptionLabel(m) : resolved);
}

function rememberChatSelection(chatId, mid) {
  modelSelectionRevision++;
  const chat = state.chats.find((c) => c.id === chatId);
  if (chat) chat.model_id = mid;
  if (chatId === state.activeChatId) applyChatModelUi(mid);
}

function updateActiveModelHeader() {
  const csel = $("#chat-model-select");
  const lbl = $("#local_srv-label");
  const dot = $("#local_srv-dot");
  const btn = $("#btn-local_srv-toggle");
  const pill = $("#local_srv-pill");
  if (!csel || !lbl || !dot || !btn) return;
  const m = getModel(csel.value);
  if (m && !m.is_local) {
    lbl.textContent = "Cloud · " + modelOptionLabel(m).replace(/^\s*\[?Cloud\]?\s*[·:]?\s*/i, "");
    dot.className = "status-dot online";
    btn.style.display = "none";
    if (pill) pill.title = "Active cloud model: " + m.name;
  } else {
    const st = state.local_srvStatus;
    if (st) {
      lbl.textContent = st.online
        ? ("Online · " + (st.server_label || "Local model server"))
        : "Offline · Local model server";
      dot.className = "status-dot " + (st.online ? "online" : "offline");
    }
    btn.style.display = "";
    if (pill) pill.title = "Local model server status (llama-server, Strata, or Magnitude)";
  }
}

function messageTimestampHtml(value) {
  if (!value) return "";
  const d = new Date(value);
  if (isNaN(d.getTime())) return "";
  const time = d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  return '<time class="msg-time" datetime="' + escHtml(d.toISOString()) + '" title="' +
    escHtml(d.toLocaleString()) + '">' + escHtml(time) + "</time>";
}

function updateChatModelBadge(modelId) {
  const badge = $("#chat-model-badge");
  if (!badge) return;
  const m = getModel(modelId || ($("#chat-model-select") && $("#chat-model-select").value));
  const isLocal = !m || !!m.is_local;
  badge.textContent = isLocal ? "Local" : "Cloud";
  badge.className = "pill " + (isLocal ? "pill-local" : "pill-cloud");
  updateActiveModelHeader();
}

function resolveLiveModelId(preferred) {
  if (!state.models.length) return "";
  if (preferred && state.models.some((m) => m.id === preferred)) return preferred;
  const live = state.models.find((m) => m.running !== false && !m.starts_on_demand);
  return (live || state.models[0]).id;
}

async function maybeActivateModel(modelId) {
  const m = getModel(modelId);
  if (!m || !m.starts_on_demand) return modelId;
  const hsel = $("#header-model-select");
  const csel = $("#chat-model-select");
  const hint = $("#composer-hint");
  if (hsel) hsel.disabled = true;
  if (csel) csel.disabled = true;
  if (hint) hint.textContent = "Loading model: " + m.name + "...";
  toast("Loading model: " + m.name + "...");
  try {
    const res = await api("/api/models/activate", {
      method: "POST",
      body: JSON.stringify({ model_id: modelId }),
    });
    if (!res.ok) {
      toast(res.error || "Could not start model.");
      return resolveLiveModelId("");
    }
    toast(res.message || ("Model ready: " + m.name));
    await loadBotsAndModels();
    const liveId = (res.model && res.model.id) || resolveLiveModelId(modelId);
    return liveId;
  } catch (e) {
    toast("Could not start model: " + (e.message || e));
    return resolveLiveModelId("");
  } finally {
    if (hsel) hsel.disabled = false;
    if (csel) csel.disabled = false;
    if (hint) hint.textContent = "";
  }
}

function populateModelSelects() {
  const sel = $("#chat-model-select");
  if (!state.models.length) {
    sel.innerHTML = '<option value="" disabled selected>No models detected - Open Settings</option>';
    const hint = $("#composer-hint");
    if (hint) hint.textContent = "No models detected yet. Start Ollama or llama-server, or add a cloud key in Settings.";
  } else {
    sel.innerHTML = state.models.map((m) => {
      const rec = m.recommended_largest ? " [Largest fit]" : "";
      return '<option value="' + escHtml(m.id) + '">' + escHtml(modelOptionLabel(m) + rec) + "</option>";
    }).join("");
    const chat = state.chats.find((c) => c.id === state.activeChatId);
    const bot = getBot(state.activeBotId);
    const activeMid = resolveLiveModelId((chat && chat.model_id) || (bot && bot.default_model_id) || sel.value);
    if (activeMid) sel.value = activeMid;
  }
  populateHeaderModelSelect();
  updateChatModelBadge(sel.value);
  if (typeof populateArenaModelSelects === "function") populateArenaModelSelects();
}

function populateHeaderModelSelect() {
  const hsel = $("#header-model-select");
  if (!hsel) return;
  const ggufs = state.localGgufs || [];
  let htmlStr = "";
  if (ggufs.length) {
    htmlStr += '<optgroup label="Local GGUF models">';
    for (const g of ggufs) {
      htmlStr += '<option value="local:' + escHtml(g.variant) + '">' + escHtml(ggufOptionLabel(g.label)) + '</option>';
    }
    htmlStr += "</optgroup>";
  }
  const others = ggufs.length ? state.models.filter((m) => m.id !== "local-llama") : state.models.slice();
  const localOthers = others.filter((m) => m && m.is_local);
  const cloudOthers = others.filter((m) => m && !m.is_local);
  if (localOthers.length) {
    htmlStr += '<optgroup label="Local Models">';
    for (const m of localOthers) {
      const rec = m.recommended_largest ? " [Largest fit]" : "";
      htmlStr += '<option value="model:' + escHtml(m.id) + '">' + escHtml(modelOptionLabel(m) + rec) + '</option>';
    }
    htmlStr += "</optgroup>";
  }
  if (cloudOthers.length) {
    htmlStr += '<optgroup label="Cloud Models">';
    for (const m of cloudOthers) {
      const rec = m.recommended_largest ? " [Largest fit]" : "";
      htmlStr += '<option value="model:' + escHtml(m.id) + '">' + escHtml(modelOptionLabel(m) + rec) + '</option>';
    }
    htmlStr += "</optgroup>";
  }
  if (!modelsInitialized) {
    hsel.innerHTML = '<option value="" disabled selected>Loading models...</option>';
    return;
  }
  hsel.innerHTML = htmlStr || '<option value="" disabled selected>No models - Open Settings</option>';
  const chat = state.chats.find((c) => c.id === state.activeChatId);
  const bot = getBot(state.activeBotId);
  const activeMid = resolveLiveModelId((chat && chat.model_id) || (bot && bot.default_model_id) || $("#chat-model-select").value);
  if (ggufs.length && activeMid === "local-llama" && state.local_srvStatus && state.local_srvStatus.active_variant) {
    hsel.value = "local:" + state.local_srvStatus.active_variant;
  } else if (activeMid) {
    hsel.value = "model:" + activeMid;
  }
  if (hsel.selectedIndex === -1 && hsel.options.length > 0) {
    hsel.selectedIndex = 0;
  }
}

function syncHeaderModelSelect(mid) {
  const hsel = $("#header-model-select");
  const csel = $("#chat-model-select");
  const resolved = resolveLiveModelId(mid);
  if (csel && resolved) csel.value = resolved;
  if (!hsel || !resolved) return;
  const ggufs = state.localGgufs || [];
  if (ggufs.length && resolved === "local-llama" && state.local_srvStatus && state.local_srvStatus.active_variant) {
    hsel.value = "local:" + state.local_srvStatus.active_variant;
  } else {
    hsel.value = "model:" + resolved;
  }
  if (hsel.selectedIndex === -1 && hsel.options.length > 0) {
    hsel.selectedIndex = 0;
  }
}

function populateBotSelects() {
  const opts = state.bots.map((b) => '<option value="' + escHtml(b.id) + '">' + escHtml(b.emoji + " " + b.name) + "</option>").join("");
  $("#handoff-select").innerHTML = '<option value="">None (active bot)</option>' + opts;
  $("#tasks-filter-bot").innerHTML = '<option value="">All Bots</option>' + opts;
  $("#task-bot").innerHTML = opts;
  $("#bot-mem-select").innerHTML = opts;
}

async function loadChatsForBot(botId) {
  const params = new URLSearchParams({ bot_id: botId });
  if (state.chatSearchQuery) params.set("q", state.chatSearchQuery);
  if (state.showArchivedChats) params.set("archived", "1");
  const revision = modelSelectionRevision;
  const res = await api("/api/chats?" + params.toString());
  if (botId !== state.activeBotId) return;
  const previousChats = state.chats;
  state.chats = res.chats || [];
  if (revision !== modelSelectionRevision) {
    for (const c of state.chats) {
      const prev = previousChats.find((x) => x.id === c.id);
      if (prev) c.model_id = prev.model_id;
    }
  }
  state.archivedCount = res.archived_count || 0;
  updateArchivedToggleBtn();
  if (!state.chats.length && !state.chatSearchQuery && !state.showArchivedChats) {
    const created = await api("/api/chats", { method: "POST", body: JSON.stringify({ bot_id: botId }) });
    state.chats = [created.chat];
  }
  if (state.chats.length && !state.chats.find((c) => c.id === state.activeChatId)) {
    state.activeChatId = state.chats[0].id;
  }
  renderChats();
  if (state.activeChatId && state.chats.find((c) => c.id === state.activeChatId)) {
    await loadMessages(state.activeChatId);
  }
  updateTopbar();
}

function updateArchivedToggleBtn() {
  const btn = $("#btn-toggle-archived");
  if (!btn) return;
  if (state.showArchivedChats) {
    btn.classList.remove("hidden");
    btn.textContent = "← Back to Active Chats";
  } else if (state.archivedCount > 0) {
    btn.classList.remove("hidden");
    btn.textContent = "🗄 Archived (" + state.archivedCount + ")";
  } else {
    btn.classList.add("hidden");
  }
}

function renderChats() {
  const el = $("#chat-list");
  if (!state.chats.length) {
    el.innerHTML = '<div class="muted" style="font-size:12px;padding:6px 4px">' +
      (state.chatSearchQuery ? "No matching chats." : (state.showArchivedChats ? "No archived chats." : "No chats yet.")) +
      "</div>";
    return;
  }
  el.innerHTML = state.chats.map((c) => {
    const act = c.id === state.activeChatId ? " active" : "";
    if (state.renamingChatId === c.id) {
      return '<div class="chat-item' + act + '" data-chat-id="' + escHtml(c.id) + '">' +
        '<input type="text" class="chat-rename-input" id="chat-rename-input" value="' + escHtml(c.title) + '" data-rename-submit="' + escHtml(c.id) + '" />' +
        "</div>";
    }
    const archBtn = state.showArchivedChats
      ? '<button class="btn btn-xs btn-ghost" data-unarchive-chat="' + escHtml(c.id) + '" title="Restore Chat">↩</button>'
      : '<button class="btn btn-xs btn-ghost" data-archive-chat="' + escHtml(c.id) + '" title="Archive Chat">🗄</button>';
    return '<div class="chat-item' + act + '" data-chat-id="' + escHtml(c.id) + '">' +
      '<span class="chat-title-txt">' + escHtml(c.title) + '</span>' +
      '<span class="chat-item-actions">' +
      '<button class="btn btn-xs btn-ghost" data-rename-chat="' + escHtml(c.id) + '" title="Rename Chat">✎</button>' +
      archBtn +
      "</span></div>";
  }).join("");
  if (state.renamingChatId) {
    const inp = $("#chat-rename-input");
    if (inp) { inp.focus(); inp.select(); }
  }
}

async function loadMessages(chatId) {
  const chat = state.chats.find((c) => c.id === chatId);
  const revision = modelSelectionRevision;
  if (chat && chat.bot_id) {
    safeStorageSet("cuddybots_last_chat", JSON.stringify({ bot_id: chat.bot_id, chat_id: chat.id }));
  }
  const bot = getBot(state.activeBotId);
  syncComposerStreamUi();
  if (chat) {
    $("#chat-model-select").value = resolveLiveModelId(chat.model_id || (bot && bot.default_model_id) || "local-llama");
    updateChatModelBadge($("#chat-model-select").value);
    $("#chat-tools-toggle").checked = !!chat.tools_enabled;
    const m = getModel($("#chat-model-select").value);
    $("#composer-hint").textContent = "Model: " + (m ? modelOptionLabel(m) : "Local llama-server");
    populateHeaderModelSelect();
  }
  const res = await api("/api/chats/" + encodeURIComponent(chatId) + "/messages");
  if (state.activeChatId !== chatId) return;
  if (res.chat && revision === modelSelectionRevision) {
    const current = state.chats.find((c) => c.id === chatId);
    if (current) {
      current.model_id = res.chat.model_id;
      const activeBot = getBot(current.bot_id || state.activeBotId);
      applyChatModelUi(current.model_id || (activeBot && activeBot.default_model_id) || "local-llama");
    }
  }
  const msgs = res.messages || [];
  state.currentMessages = msgs;
  const approvals = res.approvals || [];
  $("#empty-chat").style.display = msgs.length ? "none" : "block";
  if (bot) {
    $("#empty-emoji").textContent = bot.emoji;
    $("#empty-title").textContent = "Chat with " + bot.name;
  }
  $("#messages-list").innerHTML = msgs.map((m) => renderMessageHtml(m)).join("");
  $("#approvals-list").innerHTML = approvals.map((a) => renderApprovalHtml(a)).join("");
  scrollChatBottom();
}

function renderMessageHtml(m) {
  const isUser = m.role === "user";
  const bot = m.sender_bot_id ? state.bots.find((b) => b.id === m.sender_bot_id) : null;
  const isHandoff = !isUser && m.sender_bot_id && m.sender_bot_id !== state.activeBotId;
  const label = isUser ? "You" : ((bot ? bot.emoji + " " : "") + (m.sender_name || "Bot"));
  const handoffBadge = isHandoff ? '<span class="handoff-tag">Teammate Handoff</span>' : "";
  const modelTag = (!isUser && m.model_used && m.model_used !== "tool") ? (" \u00b7 " + escHtml(stripEndpointText(m.model_used))) : "";
  let handoffChips = "";
  if (!isUser) {
    const escRe = (s) => String(s || "").replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const mentioned = state.bots.filter((b) => b.id !== state.activeBotId && new RegExp("@" + escRe(b.name.split(" ")[0]), "i").test(m.content || ""));
    const chips = mentioned.map((b) => '<button type="button" class="btn btn-xs btn-secondary handoff-chip" data-handoff-bot="' + escHtml(b.id) + '">Ask ' + escHtml(b.emoji + " " + b.name) + "</button>").join("");
    const mid = escHtml(m.id || ("m-" + Math.random().toString(36).slice(2, 8)));
    const prevUrlMatch = String(m.content || "").match(/(?:https?:\/\/(?:localhost|127\.0\.0\.1)(?::\d+)?)?(\/preview\/[a-zA-Z0-9._-]+\/[^\s)<>"']*)/i);
    const livePreviewBtn = prevUrlMatch
      ? '<a class="btn btn-xs btn-primary live-preview-btn" href="' + escHtml(previewViewPath(prevUrlMatch[1])) + '" target="_blank" rel="noopener">🔗 Live Preview</a>'
      : "";
    const isTrunc = /reached the length limit|may be incomplete\. Click \*\*Continue\*\*/i.test(m.content || "");
    const continueBtn = isTrunc
      ? '<button type="button" class="btn btn-xs btn-primary continue-reply-btn">▶ Continue</button>'
      : "";
    handoffChips = '<div class="msg-actions">' + livePreviewBtn + continueBtn + chips +
      '<button type="button" class="btn btn-xs btn-secondary check-writing-btn" data-check-msg="' + mid + '">✓ Check Writing</button>' +
      '<button type="button" class="btn btn-xs btn-ghost speak-msg-btn" data-speak-msg="' + mid + '">🔊 Read Aloud</button>' +
      '<button type="button" class="btn btn-xs btn-ghost ask-teammate-msg" data-msg-text="' + escHtml((m.content || "").slice(0, 300)) + '">↪ Ask Teammate</button>' +
      '<button type="button" class="btn btn-xs btn-ghost reply-action-btn copy-reply-btn" data-reply-msg="' + mid + '" title="Copy this reply">📋 Copy</button>' +
      '<button type="button" class="btn btn-xs btn-ghost reply-action-btn save-reply-btn" data-reply-msg="' + mid + '" title="Save this reply to your Desktop">💾 Save to Desktop</button></div>' +
      '<div class="writing-check-slot" id="wc-' + mid + '"></div>';
  }
  let savedTools = "";
  if (!isUser && Array.isArray(m.tools) && m.tools.length) {
    savedTools = '<div class="tool-status-stack" aria-label="Tool history">' + m.tools.map((t) => {
      const status = ["done", "error", "running"].includes(t.status) ? t.status : "done";
      const prefix = status === "done" ? "✓ " : status === "error" ? "✕ " : "";
      return '<div class="tool-pill ' + status + '" data-tool="' + escHtml(t.tool || "") + '">' +
        escHtml(prefix + toolPillIcon(t.tool) + " " + (t.detail || t.tool || "Working")) + "</div>";
    }).join("") + "</div>";
  }
  let content = m.content;
  if (!isUser && typeof content === "string") content = content.replace(/Running tool(?:\.\.\.|…)/gi, "");
  return '<div class="msg-row ' + (isUser ? "user" : "assistant") + '">' +
    '<div class="msg-meta"><span>' + escHtml(label) + '</span>' + handoffBadge + '<span>' + modelTag + '</span>' +
    messageTimestampHtml(m.created_at) + '</div>' + savedTools +
    '<div class="msg-bubble">' + (isUser ? escHtml(m.content).replace(/\n/g, "<br/>") : renderMarkdown(content)) + '</div>' +
    handoffChips + "</div>";
}

function renderApprovalHtml(a) {
  const status = a.status || "pending";
  let parsed = {};
  let prettyArgs = a.args_json || "{}";
  try { parsed = JSON.parse(a.args_json || "{}"); prettyArgs = JSON.stringify(parsed, null, 2); } catch (_) {}
  let summaryHtml = "";
  if (a.tool_name === "hostinger_upload_staging") {
    summaryHtml = '<div class="approval-summary">' +
      '<div><strong>Local Staging Folder:</strong> <code>' + escHtml(parsed.local_folder || ("staging/" + (parsed.project || ""))) + '</code></div>' +
      '<div><strong>Target Staging Domain:</strong> <code>' + escHtml(parsed.domain || "") + '</code> (path: <code>' + escHtml(parsed.remote_path || "/") + '</code>)</div>' +
      '<div class="muted" style="font-size:11.5px;margin-top:4px">✓ Staging allowlist verified • Live production domains &amp; deletes hard-blocked</div>' +
      '</div>';
  }
  const btns = status === "pending"
    ? '<div class="approval-btns"><button class="btn btn-sm btn-success" data-approve-id="' + escHtml(a.id) + '">✓ Approve &amp; Run</button><button class="btn btn-sm btn-danger" data-deny-id="' + escHtml(a.id) + '">✕ Deny</button></div>'
    : '<div class="muted">Result: ' + escHtml(a.result_text || status) + "</div>";
  return '<div class="approval-card ' + escHtml(status) + '">' +
    '<div class="approval-header"><span>🔐 Tool Approval Required: ' + escHtml(a.tool_name) + '</span><span class="pill">' + escHtml(status.toUpperCase()) + '</span></div>' +
    summaryHtml +
    '<pre class="approval-pre">' + escHtml(prettyArgs) + '</pre>' + btns + "</div>";
}

function scrollChatBottom() {
  const w = $("#messages-wrap");
  if (!w) return;
  if (!state.currentMessages || !state.currentMessages.length) {
    w.scrollTop = 0;
    return;
  }
  w.scrollTop = w.scrollHeight;
}

async function sendChatMessage(e) {
  e.preventDefault();
  if (!state.activeChatId || state.streamingChats.has(state.activeChatId)) return;
  if (state.uploadingAttachments > 0) {
    toast("Wait for the attachment to finish uploading, or cancel the upload.");
    return;
  }
  const input = $("#chat-input");
  let text = input.value.trim();
  if (/^\/(?:new|newchat)$/i.test(text) && !(state.attachments || []).length) {
    input.value = "";
    if (typeof window.__closeSlashPopover === "function") window.__closeSlashPopover();
    await $("#btn-new-chat").onclick();
    return;
  }
  // m1: warn if user @mentions a bot handle that does not exist
  const atMatches = text.match(/@([A-Za-z0-9_-]{2,32})/g) || [];
  for (const tag of atMatches) {
    const handle = tag.slice(1).toLowerCase();
    const matchedBot = state.bots.find((b) => {
      const n = String(b.name || "").toLowerCase();
      return n === handle || n.startsWith(handle) || n.split(/\s+/)[0] === handle;
    });
    if (!matchedBot) {
      toast("No bot named " + tag + " is installed. Install it from Bot Store or pick an installed bot.");
    }
  }
  const attached = (state.attachments || []).slice();
  if (!text && !attached.length) return;
  if (attached.length) {
    const tag = attached.map((a) => "[Attached workspace file: " + a.relative_path + "]").join("\n");
    text = text ? (tag + "\n\n" + text) : (tag + "\n\nPlease read the attached file(s) with read_workspace_file (or csv_summary for CSV files) and summarize what is in them.");
  }
  const modelId = $("#chat-model-select").value;
  const toolsEnabled = $("#chat-tools-toggle").checked;
  const handoffBotId = $("#handoff-select").value || null;

  input.value = "";
  $("#handoff-select").value = "";
  state.attachments = [];
  renderAttachChips();
  $("#empty-chat").style.display = "none";
  const streamChatId = state.activeChatId;
  const abortController = new AbortController();
  let stoppedByUser = false;
  const stopThisStream = () => {
    if (stoppedByUser) return;
    stoppedByUser = true;
    try {
      fetch("/api/chats/" + encodeURIComponent(streamChatId) + "/cancel", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
        keepalive: true,
      }).catch(() => {});
    } catch (_) {}
    try { abortController.abort(); } catch (_) {}
  };
  state.streamingChats.set(streamChatId, { abortController, stopStream: stopThisStream });
  state.streaming = state.streamingChats.size > 0;
  state.streamAbort = abortController;
  state.stopStream = stopThisStream;
  syncComposerStreamUi();

  const list = $("#messages-list");
  list.insertAdjacentHTML("beforeend", renderMessageHtml({ role: "user", content: text, created_at: new Date().toISOString() }));
  const streamId = "stream-" + Date.now();
  const activeBot = getBot(handoffBotId || state.activeBotId);
  list.insertAdjacentHTML("beforeend", '<div class="msg-row assistant" id="' + streamId + '"><div class="msg-meta"><span class="stream-sender">' +
    escHtml((activeBot ? activeBot.emoji + " " + activeBot.name : "Bot")) + '</span>' + messageTimestampHtml(new Date().toISOString()) + '</div><div class="msg-bubble stream-bubble"><em>...</em></div></div>');
  scrollChatBottom();

  let acc = "";
  let separateStreamTurn = false;
  let streamError = null;
  const renderStreamErrorHtml = (errPayload) => {
    const msg = (errPayload && errPayload.error) ? String(errPayload.error) : String(errPayload || "Unknown error");
    const isOff = !!(errPayload && errPayload.offline);
    const needsSettings = !!(errPayload && (errPayload.code === "no_models" || errPayload.bad_key || /API key|Settings/i.test(msg)));
    let btns = "";
    if (isOff) {
      btns += ' <button type="button" class="btn btn-sm btn-secondary lbs-switch-model-btn">Switch Model</button>';
    }
    if (needsSettings) {
      btns += ' <button type="button" class="btn btn-sm btn-secondary lbs-open-settings-btn">Open Settings</button>';
    }
    btns += ' <button type="button" class="btn btn-sm btn-secondary lbs-retry-msg-btn">Retry</button>';
    return '<div class="stream-error-banner" role="alert" style="color:var(--danger);font-weight:500;line-height:1.45">' +
      (isOff ? "<strong>Model server offline:</strong> " : "") + escHtml(msg) + btns + "</div>";
  };
  const wireStreamErrorButtons = (containerEl) => {
    if (!containerEl) return;
    const swBtn = containerEl.querySelector(".lbs-switch-model-btn");
    if (swBtn) {
      swBtn.onclick = () => {
        const sel = $("#chat-model-select") || $("#header-model-select");
        if (sel) { sel.focus(); sel.scrollIntoView({ behavior: "smooth", block: "center" }); }
      };
    }
    const setBtn = containerEl.querySelector(".lbs-open-settings-btn");
    if (setBtn) {
      setBtn.onclick = () => {
        const navBtn = document.querySelector('.nav-btn[data-tab="models"]');
        if (navBtn) navBtn.click();
      };
    }
    const retryBtn = containerEl.querySelector(".lbs-retry-msg-btn");
    if (retryBtn) {
      retryBtn.onclick = () => {
        const inpEl = $("#chat-input");
        if (inpEl && !state.streaming) {
          inpEl.value = text;
          inpEl.focus();
          $("#chat-form").requestSubmit();
        }
      };
    }
  };
  try {
    const res = await fetch("/api/chats/" + encodeURIComponent(streamChatId) + "/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: text, model_id: modelId, tools_enabled: toolsEnabled, handoff_bot_id: handoffBotId, reasoning_effort: getThinkingMode() }),
      signal: abortController.signal,
    });
    if (res.status === 401) {
      const errData = await res.json().catch(() => ({}));
      if (errData && errData.auth_required && typeof showMobileAuthModal === "function") {
        showMobileAuthModal();
      }
      throw new Error((errData && errData.error) || "Session expired or revoked. Pair this device again.");
    }
    if (!res.ok) {
      const errJson = await res.json().catch(() => null);
      const errObj = new Error((errJson && errJson.error) || ("Stream error HTTP " + res.status));
      errObj.payload = errJson || { error: errObj.message };
      throw errObj;
    }
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      const parts = buf.split("\n\n");
      buf = parts.pop();
      for (const part of parts) {
        const lines = part.split("\n");
        let ev = "message", dataStr = "";
        for (const l of lines) {
          if (l.startsWith("event:")) ev = l.slice(6).trim();
          if (l.startsWith("data:")) dataStr += l.slice(5).trim();
        }
        if (!dataStr) continue;
        const payload = JSON.parse(dataStr);
        const rowEl = document.getElementById(streamId);
        if (ev === "meta" && rowEl) {
          rowEl.querySelector(".stream-sender").textContent = (payload.bot_emoji || "") + " " + payload.bot_name + (payload.is_handoff ? " (Teammate Handoff)" : "");
        } else if (ev === "delta" && rowEl) {
          let chunk = payload.text || "";
          if (chunk && separateStreamTurn) {
            if (acc.trim()) {
              const trailing = (acc.match(/\s*$/) || [""])[0];
              const leading = (chunk.match(/^\s*/) || [""])[0];
              if (!(trailing + leading).includes("\n\n")) {
                acc = acc.replace(/\s+$/, "") + "\n\n";
                chunk = chunk.replace(/^\s+/, "");
              }
            }
            separateStreamTurn = false;
          }
          acc += chunk;
          const displayText = hideToolMarkup(acc).replace(/Running tool(?:\.\.\.|…)/gi, "");
          rowEl.querySelector(".stream-bubble").innerHTML = renderMarkdown(displayText) || "<em>Working…</em>";
          scrollChatBottom();        } else if (ev === "tool_status") {
          if (acc) separateStreamTurn = true;
          updateToolPill(streamId, payload);
          if (rowEl && !acc.trim()) {
            const bbl = rowEl.querySelector(".stream-bubble");
            if (bbl) bbl.innerHTML = "<em>" + escHtml(payload.detail || ("Running " + (payload.tool || "tool") + "...")) + "</em>";
          }
          refreshActivity();
        } else if (ev === "status") {
          if (acc && payload && payload.new_turn) separateStreamTurn = true;
          if (rowEl && !acc.trim() && payload && payload.detail) {
            const bbl = rowEl.querySelector(".stream-bubble");
            if (bbl) bbl.innerHTML = "<em>" + escHtml(payload.detail) + "</em>";
          }
          refreshActivity();
        } else if (ev === "approval_required" && payload.approval) {
          $("#approvals-list").insertAdjacentHTML("beforeend", renderApprovalHtml(payload.approval));
          scrollChatBottom();
        } else if (ev === "stats") {
          renderUsage(payload);
        } else if (ev === "error") {
          streamError = payload;
          if (rowEl) rowEl.querySelector(".stream-bubble").innerHTML = renderStreamErrorHtml(payload);
        }
      }
    }
    // A user Stop must keep the partial bubble already on screen. Reloading here
    // races the server save and can wipe that partial until the next page load.
    if (!stoppedByUser && state.activeChatId === streamChatId) await loadMessages(streamChatId);
    if (stoppedByUser) {
      // handled in finally
    } else if (streamError && state.activeChatId === streamChatId) {
      const listEl = $("#messages-list");
      const errRowId = "err-" + Date.now();
      listEl.insertAdjacentHTML("beforeend",
        '<div class="msg-row assistant error-notice" id="' + errRowId + '"><div class="msg-meta"><span>' +
        escHtml((activeBot ? activeBot.emoji + " " + activeBot.name : "Bot")) +
        '</span></div><div class="msg-bubble">' + renderStreamErrorHtml(streamError) + "</div></div>");
      wireStreamErrorButtons(document.getElementById(errRowId));
      scrollChatBottom();
    } else if ($("#chat-tts-toggle") && $("#chat-tts-toggle").checked && acc.trim()) {
      speakText(acc);
    }
  } catch (err) {
    const aborted = stoppedByUser || (err && (err.name === "AbortError" || /abort/i.test(String(err.message || ""))));
    if (aborted) {
      stoppedByUser = true;
    } else if (document.hidden || state.wasStreamingWhenHidden) {
      state.streamInterruptedInBackground = true;
      state.streamInterruptedChatId = streamChatId;
      const rowEl = document.getElementById(streamId);
      if (rowEl) rowEl.querySelector(".stream-bubble").innerHTML = "<em>Connection paused in background. Refreshing chat when you return...</em>";
    } else {
      const rowEl = document.getElementById(streamId);
      if (rowEl) {
        rowEl.querySelector(".stream-bubble").innerHTML = renderStreamErrorHtml(err.payload || { error: err.message });
        wireStreamErrorButtons(rowEl);
      }
    }
  } finally {
    state.streamingChats.delete(streamChatId);
    state.streaming = state.streamingChats.size > 0;
    const curEntry = state.streamingChats.get(state.activeChatId);
    state.streamAbort = curEntry ? curEntry.abortController : null;
    state.stopStream = curEntry ? curEntry.stopStream : null;
    syncComposerStreamUi();
    if (stoppedByUser) {
      // Keep the streamed partial assistant bubble in the DOM and add the Stopped note.
      // Do not call loadMessages() here: abort happens before the server finishes
      // saving the partial reply, so an early reload replaces it with the older history.
      const listEl = $("#messages-list");
      if (listEl && state.activeChatId === streamChatId) {
        listEl.insertAdjacentHTML("beforeend",
          '<div class="msg-row assistant stopped-notice"><div class="msg-bubble stream-stopped-note">Stopped</div></div>');
        scrollChatBottom();
      }
      const inp = $("#chat-input");
      if (inp) { try { inp.focus(); } catch (_) {} }
    }
  }
}

// ---------------- Bot Create/Edit Modal ----------------
function openBotModal(bot = null) {
  const isEdit = !!bot;
  const modelOpts = state.models.map((m) => '<option value="' + escHtml(m.id) + '"' + ((bot ? bot.default_model_id : "local-llama") === m.id ? " selected" : "") + '>' + escHtml(m.name) + "</option>").join("");
  openModal(isEdit ? ("Edit Bot: " + bot.name) : "Create New Bot",
    '<form id="bot-modal-form">' +
    '<div class="form-group"><label>Name</label><input class="text-input" id="bm-name" required value="' + escHtml(bot ? bot.name : "") + '" /></div>' +
    '<div class="form-group"><label>Role</label><input class="text-input" id="bm-role" value="' + escHtml(bot ? bot.role : "Specialist") + '" /></div>' +
    '<div class="form-inline"><div class="form-group" style="flex:1"><label>Emoji</label><input class="text-input" id="bm-emoji" value="' + escHtml(bot ? bot.emoji : "🤖") + '" /></div>' +
    '<div class="form-group bot-color-field" style="flex:1"><label for="bm-color">Color</label><div class="bot-color-picker"><input type="color" class="text-input" id="bm-color" aria-label="Bot color" value="' + escHtml(bot ? bot.color : "#3b82f6") + '" /><span class="bot-color-preview" aria-hidden="true"></span></div></div></div>' +
    '<div class="form-group"><label>Default Model</label><select class="select-input" id="bm-model">' + modelOpts + '</select></div>' +
    '<div class="form-group"><label>System Prompt</label><textarea class="textarea-input" id="bm-prompt" rows="7">' + escHtml(bot ? bot.system_prompt : "") + '</textarea></div>' +
    '<div class="card-footer">' + (isEdit ? '<button type="button" class="btn btn-danger btn-sm" id="bm-delete">Delete Bot</button>' : "<span></span>") +
    '<button type="submit" class="btn btn-primary">Save Bot</button></div></form>'
  );
  const colorInput = $("#bm-color");
  const colorPreview = $(".bot-color-preview");
  if (colorInput && colorPreview) {
    const updateColor = () => { colorPreview.style.backgroundColor = colorInput.value || "#3b82f6"; };
    updateColor();
    colorInput.addEventListener("input", updateColor);
    colorInput.addEventListener("change", updateColor);
  }
  $("#bot-modal-form").onsubmit = async (ev) => {
    ev.preventDefault();
    const payload = {
      name: $("#bm-name").value, role: $("#bm-role").value, emoji: $("#bm-emoji").value,
      color: $("#bm-color").value, default_model_id: $("#bm-model").value, system_prompt: $("#bm-prompt").value,
    };
    if (isEdit) {
      await api("/api/bots/" + bot.id, { method: "PUT", body: JSON.stringify(payload) });
      if (payload.default_model_id && payload.default_model_id !== bot.default_model_id &&
          bot.id === state.activeBotId && state.activeChatId) {
        const cid = state.activeChatId;
        await api("/api/chats/" + cid, { method: "PUT", body: JSON.stringify({ model_id: payload.default_model_id }) });
        rememberChatSelection(cid, payload.default_model_id);
      }
    } else {
      const created = await api("/api/bots", { method: "POST", body: JSON.stringify(payload) });
      if (created && created.bot) {
        state.activeBotId = created.bot.id;
        state.activeChatId = null;
        state.chats = [];
        state.chatSearchQuery = "";
        state.showArchivedChats = false;
        const search = $("#chat-search-input");
        if (search) search.value = "";
        switchTab("chat");
      }
    }
    closeModal(); toast(isEdit ? "Bot updated" : "Bot created");
    await loadBotsAndModels();
    renderBots();
    populateBotSelects();
    updateTopbar();
    if (!isEdit) {
      syncComposerStreamUi();
      const inp = $("#chat-input");
      if (inp) {
        inp.dispatchEvent(new Event("input", { bubbles: true }));
      }
    }
  if (typeof bindMicDeviceEvents === "function") bindMicDeviceEvents();
  if (typeof loadAgentSettings === "function") loadAgentSettings();
  };
  const delBtn = $("#bm-delete");
  if (delBtn) delBtn.onclick = async () => {
    if (!confirm("Delete bot " + bot.name + "?")) return;
    await api("/api/bots/" + bot.id, { method: "DELETE" });
    closeModal(); toast("Bot deleted"); await loadBotsAndModels();
  };
}

// ---------------- Tasks ----------------
async function loadTasks() {
  const botId = $("#tasks-filter-bot").value;
  const status = $("#tasks-filter-status").value;
  const q = new URLSearchParams();
  if (botId) q.set("bot_id", botId);
  if (status) q.set("status", status);
  const [res, openRes] = await Promise.all([api("/api/tasks?" + q.toString()), api("/api/tasks?status=open")]);
  state.tasks = res.tasks || [];
  $("#nav-tasks-badge").textContent = String((openRes.tasks || []).length);
  const el = $("#tasks-list");
  if (!state.tasks.length) { el.innerHTML = '<div class="card muted">No tasks match this filter.</div>'; return; }
  el.innerHTML = state.tasks.map((t) => {
    const b = getBot(t.bot_id);
    const done = t.status === "done";
    return '<div class="card task-row ' + (done ? "done" : "") + '">' +
      '<input type="checkbox" data-toggle-task="' + escHtml(t.id) + '" ' + (done ? "checked" : "") + ' />' +
      '<div style="flex:1"><div class="card-title">' + escHtml(t.title) + '</div>' +
      '<div class="card-meta">' + escHtml((b ? b.emoji + " " + b.name : t.bot_id)) + (t.priority === "high" ? ' · <span class="pill pill-high">High</span>' : "") + '</div></div>' +
      '<button class="btn btn-xs btn-secondary" data-work-task="' + escHtml(t.id) + '">Work on this</button>' +
      '<button class="btn btn-xs btn-ghost" data-del-task="' + escHtml(t.id) + '">✕</button></div>';
  }).join("");
}

// ---------------- Knowledge & Memory ----------------
async function loadKnowledgeAndMemories() {
  const botId = $("#bot-mem-select").value || state.activeBotId;
  const [kRes, sRes, bRes] = await Promise.all([
    api("/api/knowledge"),
    api("/api/memories?scope=shared"),
    api("/api/memories?scope=bot&bot_id=" + encodeURIComponent(botId)),
  ]);
  state.knowledge = kRes.items || [];
  state.sharedMemories = sRes.memories || [];
  state.botMemories = bRes.memories || [];
  $("#knowledge-list").innerHTML = state.knowledge.map((k) =>
    '<div class="card"><div class="card-top"><div><span class="pill">' + escHtml(k.category) + '</span> <span class="card-title">' + escHtml(k.title) + '</span></div>' +
    '<div class="panel-actions"><label class="toggle-wrap"><input type="checkbox" data-toggle-kb="' + escHtml(k.id) + '" ' + (k.enabled ? "checked" : "") + ' /><span>Active</span></label>' +
    '<button class="btn btn-xs btn-secondary" data-edit-kb="' + escHtml(k.id) + '">Edit</button>' +
    '<button class="btn btn-xs btn-ghost" data-del-kb="' + escHtml(k.id) + '">✕</button></div></div>' +
    '<div class="card-body">' + escHtml(normalizeKnowledgeText(k.content)) + "</div></div>"
  ).join("");
  $("#shared-mem-list").innerHTML = state.sharedMemories.length ? state.sharedMemories.map((m) =>
    '<div class="card task-row"><div style="flex:1">' + escHtml(m.content) + '</div><button class="btn btn-xs btn-ghost" data-del-mem="' + escHtml(m.id) + '">✕</button></div>'
  ).join("") : '<div class="card muted">No shared memories saved yet.</div>';
  $("#bot-mem-list").innerHTML = state.botMemories.length ? state.botMemories.map((m) =>
    '<div class="card task-row"><div style="flex:1">' + escHtml(m.content) + '</div><button class="btn btn-xs btn-ghost" data-del-mem="' + escHtml(m.id) + '">✕</button></div>'
  ).join("") : '<div class="card muted">No personal memories for this bot yet.</div>';
}

function normalizeKnowledgeText(value) {
  return String(value || "").replace(/([A-Za-z])\\+(['’])([A-Za-z])/g, "$1$2$3");
}

function openKnowledgeModal(item = null) {
  const isEdit = !!item;
  openModal(isEdit ? "Edit Knowledge Block" : "Add Knowledge Block",
    '<form id="kb-form">' +
    '<div class="form-group"><label>Category</label><input class="text-input" id="kb-cat" value="' + escHtml(item ? item.category : "General") + '" required /></div>' +
    '<div class="form-group"><label>Title</label><input class="text-input" id="kb-title" value="' + escHtml(item ? item.title : "") + '" required /></div>' +
    '<div class="form-group"><label>Content (no passwords or secrets)</label><textarea class="textarea-input" id="kb-content" rows="8" required>' + escHtml(item ? normalizeKnowledgeText(item.content) : "") + '</textarea></div>' +
    '<div class="card-footer"><span></span><button type="submit" class="btn btn-primary">Save</button></div></form>'
  );
  $("#kb-form").onsubmit = async (ev) => {
    ev.preventDefault();
    const payload = { category: $("#kb-cat").value, title: $("#kb-title").value, content: $("#kb-content").value };
    if (isEdit) await api("/api/knowledge/" + item.id, { method: "PUT", body: JSON.stringify(payload) });
    else await api("/api/knowledge", { method: "POST", body: JSON.stringify(payload) });
    closeModal(); toast("Knowledge saved"); loadKnowledgeAndMemories();
  };
}

// ---------------- Routines ----------------
async function loadRoutines() {
  const res = await api("/api/routines");
  state.routines = res.routines || [];
  const el = $("#routines-list");
  if (!state.routines.length) { el.innerHTML = '<div class="card muted">No routines yet. Click "+ New Routine" to create one.</div>'; return; }
  el.innerHTML = state.routines.map((r) => {
    const b = getBot(r.bot_id);
    const sched = r.schedule_type === "daily" ? ("Daily at " + r.daily_time) : ("Every " + r.interval_minutes + " min");
    return '<div class="card"><div class="card-top"><div><div class="card-title">' + escHtml(r.name) + '</div>' +
      '<div class="card-meta">' + escHtml((b ? b.emoji + " " + b.name : r.bot_id) + " · " + sched + (r.last_run_at ? " · Last run: " + fmtLocalTime(r.last_run_at) : "")) + '</div></div>' +
      '<span class="pill">' + (r.enabled ? "Active" : "Paused") + '</span></div>' +
      '<div class="card-body">' + escHtml(r.prompt) + '</div>' +
      '<div class="card-footer"><div class="panel-actions">' +
      '<button class="btn btn-xs btn-primary" data-run-routine="' + escHtml(r.id) + '">▶ Run Now</button>' +
      '<button class="btn btn-xs btn-secondary" data-toggle-routine="' + escHtml(r.id) + '">' + (r.enabled ? "Pause" : "Resume") + '</button>' +
      '<button class="btn btn-xs btn-secondary" data-runs-routine="' + escHtml(r.id) + '">History</button></div>' +
      '<button class="btn btn-xs btn-ghost" data-del-routine="' + escHtml(r.id) + '">Delete</button></div></div>';
  }).join("");
}

function openRoutineModal() {
  const botOpts = state.bots.map((b) => '<option value="' + escHtml(b.id) + '">' + escHtml(b.emoji + " " + b.name) + "</option>").join("");
  const modOpts = '<option value="">Use Bot Default</option>' + state.models.map((m) => '<option value="' + escHtml(m.id) + '">' + escHtml(m.name) + "</option>").join("");
  openModal("Create Scheduled Routine",
    '<form id="rtn-form">' +
    '<div class="form-group"><label>Routine Name</label><input class="text-input" id="rn-name" required placeholder="e.g., Daily SEO Brief" /></div>' +
    '<div class="form-inline"><div class="form-group" style="flex:1"><label>Bot</label><select class="select-input" id="rn-bot">' + botOpts + '</select></div>' +
    '<div class="form-group" style="flex:1"><label>Model</label><select class="select-input" id="rn-model">' + modOpts + '</select></div></div>' +
    '<div class="form-inline"><div class="form-group" style="flex:1"><label>Schedule</label><select class="select-input" id="rn-type"><option value="daily">Daily (Local Time)</option><option value="interval">Every N Minutes</option></select></div>' +
    '<div class="form-group" style="flex:1"><label>Daily Time (HH:MM) or Minutes</label><input class="text-input" id="rn-val" value="09:00" /></div></div>' +
    '<div class="form-group"><label>Prompt</label><textarea class="textarea-input" id="rn-prompt" rows="5" required placeholder="What should this bot do on each run?"></textarea></div>' +
    '<div class="card-footer"><span></span><button type="submit" class="btn btn-primary">Create Routine</button></div></form>'
  );
  $("#rtn-form").onsubmit = async (ev) => {
    ev.preventDefault();
    const stype = $("#rn-type").value;
    const val = $("#rn-val").value.trim();
    await api("/api/routines", {
      method: "POST",
      body: JSON.stringify({
        name: $("#rn-name").value, bot_id: $("#rn-bot").value, model_id: $("#rn-model").value || null,
        schedule_type: stype, daily_time: stype === "daily" ? val : "09:00",
        interval_minutes: stype === "interval" ? (parseInt(val, 10) || 60) : 60, prompt: $("#rn-prompt").value,
      }),
    });
    closeModal(); toast("Routine created"); loadRoutines();
  };
}

// ---------------- Models ----------------
function renderModels() {
  const el = $("#models-list");
  el.innerHTML = state.models.map((m) => {
    const pill = m.is_local ? '<span class="pill pill-local">Local</span>' : '<span class="pill pill-cloud">Cloud</span>';
    const keyInfo = m.is_local ? "No API key needed" : (m.has_key ? ("API Key: " + escHtml(m.key_hint)) : "API Key: Not set");
    return '<div class="card"><div class="card-top"><div class="card-title">' + escHtml(m.name) + '</div>' + pill + '</div>' +
      '<div class="card-meta">Endpoint: <code>' + escHtml(m.base_url) + '</code></div>' +
      '<div class="card-meta">Model ID: <code>' + escHtml(m.model_id) + '</code> · ' + keyInfo + '</div>' +
      '<div class="card-meta" id="test-res-' + escHtml(m.id) + '" style="margin-top:6px">' + escHtml(m.notes || "") + '</div>' +
      '<div class="card-footer"><button class="btn btn-xs btn-secondary" data-test-model="' + escHtml(m.id) + '">⚡ Test Connection</button>' +
      '<button class="btn btn-xs btn-primary" data-edit-model="' + escHtml(m.id) + '">Configure</button></div></div>';
  }).join("");
}

async function openModelModal(m = null) {
  const isEdit = !!m;
  let presets = state.modelPresets || [];
  if (!presets.length) {
    try { const r = await api("/api/models/presets"); presets = r.presets || []; state.modelPresets = presets; } catch (_) {}
  }
  const cloudPresets = presets.filter((p) => p.group === "cloud");
  const localPresets = presets.filter((p) => p.group === "local");
  const presetBlock = isEdit ? "" : (
    '<div class="preset-section-label">Quick-Pick Paid Cloud Models (BYOK)</div>' +
    '<div class="preset-chip-grid">' + cloudPresets.map((p) => '<button type="button" class="preset-chip cloud" data-preset-id="' + escHtml(p.id) + '">' + escHtml(p.name) + '</button>').join("") + '</div>' +
    '<div class="preset-section-label">Quick-Pick Local Engines</div>' +
    '<div class="preset-chip-grid">' + localPresets.map((p) => '<button type="button" class="preset-chip" data-preset-id="' + escHtml(p.id) + '">' + escHtml(p.name) + '</button>').join("") + '</div>'
  );
  openModal(isEdit ? ("Configure: " + m.name) : "Add Model (Local or Paid Cloud BYOK)",
    presetBlock +
    '<form id="mod-form">' +
    '<div class="form-group"><label>Display Name</label><input class="text-input" id="mm-name" required value="' + escHtml(m ? m.name : "") + '" /></div>' +
    '<div class="form-group"><label>Provider Type</label><select class="select-input" id="mm-prov"><option value="openai_compat"' + (!m || m.provider === "openai_compat" ? " selected" : "") + '>OpenAI-Compatible</option><option value="anthropic"' + (m && m.provider === "anthropic" ? " selected" : "") + '>Anthropic Messages API (/v1/messages)</option></select></div>' +
    '<div class="form-group"><label>Base URL</label><input class="text-input" id="mm-url" required value="' + escHtml(m ? m.base_url : "http://127.0.0.1:8080/v1") + '" /></div>' +
    '<div class="form-group"><label>Model ID</label><input class="text-input" id="mm-mid" required value="' + escHtml(m ? m.model_id : "local-model") + '" /><div class="model-example-chips" id="mm-examples"></div></div>' +
    '<div class="form-group"><label>API Key ' + (m && m.has_key ? "(saved: " + escHtml(m.key_hint) + ", leave blank to keep)" : "(stored locally in SQLite, masked)") + '</label><input type="password" class="text-input" id="mm-key" placeholder="API key (optional for local)" /></div>' +
    '<div class="form-group"><label class="toggle-wrap"><input type="checkbox" id="mm-local" ' + (!m || m.is_local ? "checked" : "") + ' /><span>Local / LAN model (free; counts toward $ Saved vs Cloud)</span></label></div>' +
    '<div class="card-footer">' + (isEdit && m.id !== "local-llama" ? '<button type="button" class="btn btn-danger btn-sm" id="mm-del">Delete</button>' : "<span></span>") +
    '<button type="submit" class="btn btn-primary">Save Model</button></div></form>'
  );
  document.querySelectorAll("[data-preset-id]").forEach((btn) => {
    btn.onclick = () => {
      const p = presets.find((x) => x.id === btn.dataset.presetId);
      if (!p) return;
      $("#mm-name").value = p.name;
      $("#mm-prov").value = p.provider;
      $("#mm-url").value = p.base_url;
      $("#mm-mid").value = p.default_model_id;
      $("#mm-local").checked = !!p.is_local;
      const exEl = $("#mm-examples");
      if (exEl) {
        exEl.innerHTML = (p.examples || []).map((ex) => '<button type="button" class="model-example-chip" data-ex-mid="' + escHtml(ex) + '">' + escHtml(ex) + '</button>').join("");
        exEl.querySelectorAll("[data-ex-mid]").forEach((cb) => { cb.onclick = () => { $("#mm-mid").value = cb.dataset.exMid; }; });
      }
      toast("Preset loaded: " + p.name);
    };
  });
  $("#mod-form").onsubmit = async (ev) => {
    ev.preventDefault();
    const payload = { name: $("#mm-name").value, provider: $("#mm-prov").value, base_url: $("#mm-url").value, model_id: $("#mm-mid").value, is_local: $("#mm-local").checked };
    if ($("#mm-key").value.trim()) payload.api_key = $("#mm-key").value.trim();
    if (isEdit) await api("/api/models/" + m.id, { method: "PUT", body: JSON.stringify(payload) });
    else await api("/api/models", { method: "POST", body: JSON.stringify(payload) });
    closeModal(); toast("Model saved"); await loadBotsAndModels(); renderModels();
  };
  const del = $("#mm-del");
  if (del) del.onclick = async () => {
    await api("/api/models/" + m.id, { method: "DELETE" });
    closeModal(); toast("Model removed"); await loadBotsAndModels(); renderModels();
  };
}

// ---------------- Event Delegation ----------------
document.addEventListener("click", async (e) => {
  const t = e.target;
  if (t.classList.contains("copy-code-btn")) {
    const code = decodeURIComponent(escape(atob(t.dataset.code)));
    const ok = await copyTextReliable(code);
    if (ok) { t.textContent = "Copied!"; setTimeout(() => { t.textContent = "Copy"; }, 1400); }
    else { toast("Could not copy code block"); }
    return;
  }
  const editBotBtn = t.closest("[data-edit-bot]");
  if (editBotBtn) { e.stopPropagation(); openBotModal(getBot(editBotBtn.dataset.editBot)); return; }
  const botItem = t.closest("[data-bot-id]");
  if (botItem) { state.activeBotId = botItem.dataset.botId; renderBots(); await loadChatsForBot(state.activeBotId); switchTab("chat"); return; }
  const renameBtn = t.closest("[data-rename-chat]");
  if (renameBtn) { e.stopPropagation(); state.renamingChatId = renameBtn.dataset.renameChat; renderChats(); return; }
  const archiveBtn = t.closest("[data-archive-chat]");
  if (archiveBtn) {
    e.stopPropagation();
    await api("/api/chats/" + archiveBtn.dataset.archiveChat + "/archive", { method: "POST", body: JSON.stringify({ archived: true }) });
    toast("Chat archived");
    await loadChatsForBot(state.activeBotId);
    return;
  }
  const unarchiveBtn = t.closest("[data-unarchive-chat]");
  if (unarchiveBtn) {
    e.stopPropagation();
    await api("/api/chats/" + unarchiveBtn.dataset.unarchiveChat + "/archive", { method: "POST", body: JSON.stringify({ archived: false }) });
    toast("Chat restored");
    await loadChatsForBot(state.activeBotId);
    return;
  }
  const chatItem = t.closest("[data-chat-id]");
  if (chatItem) { state.activeChatId = chatItem.dataset.chatId; renderChats(); await loadMessages(state.activeChatId); switchTab("chat"); return; }
  const handoffChip = t.closest(".handoff-chip");
  if (handoffChip) { $("#handoff-select").value = handoffChip.dataset.handoffBot; $("#chat-input").focus(); toast("Next message will go to teammate"); return; }
  const askTm = t.closest(".ask-teammate-msg");
  if (askTm) { $("#chat-input").value = "Following up on this:\n" + askTm.dataset.msgText + "\n\nYour take?"; $("#handoff-select").focus(); toast("Pick a teammate in Ask Teammate and press Send"); return; }
  const aprBtn = t.closest("[data-approve-id]");
  if (aprBtn) {
    const card = aprBtn.closest(".approval-card") || aprBtn.parentElement;
    const btns = card ? Array.from(card.querySelectorAll("button")) : [aprBtn];
    btns.forEach((b) => { b.disabled = true; });
    try {
      await api("/api/approvals/" + encodeURIComponent(aprBtn.dataset.approveId) + "/approve", { method: "POST" });
      toast("Approved & executed");
      await loadMessages(state.activeChatId);
    } catch (err) {
      btns.forEach((b) => { b.disabled = false; });
      toast("Approval failed: " + (err && err.message ? err.message : err));
    }
    return;
  }
  const denBtn = t.closest("[data-deny-id]");
  if (denBtn) {
    const card = denBtn.closest(".approval-card") || denBtn.parentElement;
    const btns = card ? Array.from(card.querySelectorAll("button")) : [denBtn];
    btns.forEach((b) => { b.disabled = true; });
    try {
      await api("/api/approvals/" + encodeURIComponent(denBtn.dataset.denyId) + "/deny", { method: "POST" });
      toast("Denied");
      await loadMessages(state.activeChatId);
    } catch (err) {
      btns.forEach((b) => { b.disabled = false; });
      toast("Deny failed: " + (err && err.message ? err.message : err));
    }
    return;
  }
  const workTask = t.closest("[data-work-task]");
  if (workTask) {
    const task = state.tasks.find((x) => x.id === workTask.dataset.workTask);
    if (task) { state.activeBotId = task.bot_id; renderBots(); await loadChatsForBot(task.bot_id); switchTab("chat"); $("#chat-input").value = "Let's work on this task: " + task.title; $("#chat-input").focus(); }
    return;
  }
  const delTask = t.closest("[data-del-task]");
  if (delTask) { await api("/api/tasks/" + delTask.dataset.delTask, { method: "DELETE" }); loadTasks(); return; }
  const editKb = t.closest("[data-edit-kb]");
  if (editKb) { openKnowledgeModal(state.knowledge.find((k) => k.id === editKb.dataset.editKb)); return; }
  const delKb = t.closest("[data-del-kb]");
  if (delKb) { if (confirm("Delete this knowledge block?")) { await api("/api/knowledge/" + delKb.dataset.delKb, { method: "DELETE" }); loadKnowledgeAndMemories(); } return; }
  const delMem = t.closest("[data-del-mem]");
  if (delMem) { await api("/api/memories/" + delMem.dataset.delMem, { method: "DELETE" }); loadKnowledgeAndMemories(); return; }
  const runRtn = t.closest("[data-run-routine]");
  if (runRtn) {
    const origLabel = runRtn.textContent;
    runRtn.disabled = true; runRtn.textContent = "Running...";
    try {
      const r = await api("/api/routines/" + encodeURIComponent(runRtn.dataset.runRoutine) + "/run", { method: "POST" });
      toast(r.ok ? "Routine completed" : "Routine finished with error");
      loadRoutines();
    } catch (err) {
      toast("Routine failed: " + (err && err.message ? err.message : err));
    } finally {
      runRtn.disabled = false;
      runRtn.textContent = origLabel;
    }
    return;
  }
  const togRtn = t.closest("[data-toggle-routine]");
  if (togRtn) { const r = state.routines.find((x) => x.id === togRtn.dataset.toggleRoutine); await api("/api/routines/" + r.id, { method: "PUT", body: JSON.stringify({ enabled: !r.enabled }) }); loadRoutines(); return; }
  const runsRtn = t.closest("[data-runs-routine]");
  if (runsRtn) {
    const res = await api("/api/routines/" + runsRtn.dataset.runsRoutine + "/runs");
    const body = (res.runs || []).length ? res.runs.map((x) => '<div class="card" style="margin-bottom:8px"><div class="card-meta">' + escHtml(fmtLocalTime(x.started_at) + " · " + x.status.toUpperCase()) + '</div><div class="card-body">' + escHtml(x.output) + "</div></div>").join("") : '<div class="muted">No runs recorded yet.</div>';
    openModal("Routine Run History", body); return;
  }
  const delRtn = t.closest("[data-del-routine]");
  if (delRtn) { await api("/api/routines/" + delRtn.dataset.delRoutine, { method: "DELETE" }); loadRoutines(); return; }
  const contBtn = t.closest(".continue-reply-btn");
  if (contBtn) {
    const inp = $("#chat-input");
    if (inp) {
      inp.value = "Continue seamlessly from where you left off so the code/answer is complete.";
      $("#chat-form").requestSubmit();
    }
    return;
  }
  const testMod = t.closest("[data-test-model]");
  if (testMod) {
    const mid = testMod.dataset.testModel;
    const mObj = getModel(mid);
    const out = document.getElementById("test-res-" + mid);
    if (mObj && !mObj.is_local && !mObj.has_key) {
      const msg = "Enter an API key first (click Configure) before testing this cloud model.";
      if (out) out.innerHTML = '<span style="color:var(--warn)">⚠️ ' + escHtml(msg) + "</span>";
      toast(msg);
      return;
    }
    testMod.disabled = true; testMod.textContent = "Testing...";
    try {
      const r = await api("/api/models/" + encodeURIComponent(mid) + "/test", { method: "POST" });
      if (out) out.innerHTML = r.ok ? ('<span style="color:var(--success)">✓ Connected (' + r.latency_ms + "ms)</span>") : ('<span style="color:var(--danger)">✕ ' + escHtml(r.error) + "</span>");
      if (!r.ok) toast("Connection test failed: " + (r.error || "unreachable"));
    } catch (err) {
      if (out) out.innerHTML = '<span style="color:var(--danger)">✕ ' + escHtml(err.message || err) + "</span>";
      toast("Connection test failed");
    } finally { testMod.disabled = false; testMod.textContent = "⚡ Test Connection"; }
    return;
  }
  const editMod = t.closest("[data-edit-model]");
  if (editMod) { openModelModal(getModel(editMod.dataset.editModel)); return; }
});

document.addEventListener("change", async (e) => {
  const t = e.target;
  if (t.dataset.toggleTask) { await api("/api/tasks/" + t.dataset.toggleTask, { method: "PUT", body: JSON.stringify({ status: t.checked ? "done" : "open" }) }); loadTasks(); }
  if (t.dataset.toggleKb) { await api("/api/knowledge/" + t.dataset.toggleKb, { method: "PUT", body: JSON.stringify({ enabled: t.checked }) }); toast("Updated knowledge rule"); }
});

// ---------------- Init ----------------
async function init() {
  try {
    const last = JSON.parse(safeStorageGet("cuddybots_last_chat", "null"));
    if (last && typeof last.bot_id === "string" && typeof last.chat_id === "string") {
      state.activeBotId = last.bot_id;
      state.activeChatId = last.chat_id;
    }
  } catch (_) {}
  initTheme();
  $("#btn-theme").onclick = toggleTheme;
  $("#btn-local_srv-toggle").onclick = toggleLocalSrvServer;
  $("#btn-new-bot").onclick = () => openBotModal(null);
  $("#btn-new-chat").onclick = async () => {
    if (state.showArchivedChats) state.showArchivedChats = false;
    state.chatSearchQuery = "";
    const search = $("#chat-search-input");
    if (search) search.value = "";
    const res = await api("/api/chats", { method: "POST", body: JSON.stringify({ bot_id: state.activeBotId }) });
    state.activeChatId = res.chat.id; await loadChatsForBot(state.activeBotId); switchTab("chat");
    syncComposerStreamUi();
    const input = $("#chat-input");
    if (input) { input.value = ""; input.focus(); }
    if (typeof window.__closeSlashPopover === "function") window.__closeSlashPopover();
  };
  const chatNew = $("#btn-chat-new");
  if (chatNew) {
    let creatingChat = false;
    chatNew.onclick = async () => {
      if (creatingChat) return;
      creatingChat = true;
      try { await $("#btn-new-chat").onclick(); }
      catch (err) { toast("Could not start a new chat: " + err.message); }
      finally { creatingChat = false; }
    };
  }
  // M5: Wire mobile drawer quick tools
  const mobFiles = $("#mob-tool-files");
  if (mobFiles) mobFiles.onclick = () => { $("#sidebar").classList.remove("open"); const b = $("#btn-files-toggle"); if (b) b.click(); };
  const mobAct = $("#mob-tool-activity");
  if (mobAct) mobAct.onclick = () => { $("#sidebar").classList.remove("open"); const b = $("#btn-activity-toggle"); if (b) b.click(); };
  const mobBench = $("#mob-tool-benchmark");
  if (mobBench) mobBench.onclick = () => { $("#sidebar").classList.remove("open"); openBenchmark(); };
  const mobTheme = $("#mob-tool-theme");
  if (mobTheme) mobTheme.onclick = () => { toggleTheme(); };
  const mobThink = $("#mob-thinking-select");
  if (mobThink) {
    mobThink.onchange = () => {
      const ht = $("#header-thinking-select");
      if (ht) { ht.value = mobThink.value; ht.dispatchEvent(new Event("change")); }
    };
  }
  $("#btn-mobile-menu").onclick = () => {
    if (window.innerWidth <= 820) {
      const opening = !$("#sidebar").classList.contains("open");
      $("#sidebar").classList.toggle("open", opening);
      if (opening) {
        $(".app-shell").classList.remove("sidebar-collapsed");
        if (typeof setActivityOpen === "function") setActivityOpen(false, false);
        if (typeof setFilesDrawerOpen === "function") setFilesDrawerOpen(false);
      }
    } else {
      const collapsed = $(".app-shell").classList.toggle("sidebar-collapsed");
      safeStorageSet("lbs_sidebar_collapsed", collapsed ? "1" : "0");
    }
  };
  const closeMobSidebar = $("#btn-mobile-sidebar-close");
  if (closeMobSidebar) {
    closeMobSidebar.onclick = () => { $("#sidebar").classList.remove("open"); };
  }
  document.addEventListener("click", (e) => {
    if (window.innerWidth > 820) return;
    const sb = $("#sidebar");
    if (!sb || !sb.classList.contains("open")) return;
    if (sb.contains(e.target) || e.target.closest("#btn-mobile-menu")) return;
    sb.classList.remove("open");
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      const sb = $("#sidebar");
      if (sb && sb.classList.contains("open")) sb.classList.remove("open");
      // m3 + M2: Escape closes any open modal dialog (and aborts running benchmark)
      if ($("#bench-backdrop") && !$("#bench-backdrop").classList.contains("hidden")) {
        closeBenchmark();
      }
      if ($("#modal-backdrop") && !$("#modal-backdrop").classList.contains("hidden")) {
        closeModal();
      }
      $$(".modal-backdrop:not(.hidden)").forEach((bd) => {
        if (bd.id !== "bench-backdrop" && bd.id !== "modal-backdrop") {
          bd.classList.add("hidden");
        }
      });
      const mp = $("#mention-popover");
      if (mp) mp.remove();
    }
  });
  if (safeStorageGet("lbs_sidebar_collapsed") === "1" && window.innerWidth > 820) {
    $(".app-shell").classList.add("sidebar-collapsed");
  }
  window.addEventListener("resize", () => {
    $(".app-shell").classList.toggle("sidebar-collapsed",
      window.innerWidth > 820 && safeStorageGet("lbs_sidebar_collapsed") === "1");
  });
  $("#modal-close").onclick = closeModal;
  $("#modal-backdrop").onclick = (e) => { if (e.target.id === "modal-backdrop") closeModal(); };
  $$(".nav-btn").forEach((b) => b.onclick = () => switchTab(b.dataset.tab));
  $$("#panel-knowledge .subtab-btn[data-subtab]").forEach((b) => b.onclick = () => {
    $$("#panel-knowledge .subtab-btn[data-subtab]").forEach((x) => x.classList.toggle("active", x === b));
    $$("#panel-knowledge .subtab-panel").forEach((p) => p.classList.toggle("active", p.id === "subpanel-" + b.dataset.subtab));
  });
  $("#chat-form").onsubmit = sendChatMessage;
  const stopBtnInit = $("#btn-stop");
  if (stopBtnInit) stopBtnInit.onclick = (e) => {
    e.preventDefault();
    const entry = state.streamingChats.get(state.activeChatId);
    if (entry && typeof entry.stopStream === "function") entry.stopStream();
  };
  const chatInputEl = $("#chat-input");
  function hideMentionPopover() {
    const old = $("#mention-popover");
    if (old) old.remove();
    chatInputEl.removeAttribute("aria-activedescendant");
    window.__mentionPopoverOpen = false;
  }
  function updateMentionPopover() {
    const val = chatInputEl.value || "";
    const pos = chatInputEl.selectionStart || val.length;
    const before = val.slice(0, pos);
    const m = before.match(/(?:^|\s)@([A-Za-z0-9_-]*)$/);
    if (!m || !state.bots.length) { hideMentionPopover(); return; }
    const q = (m[1] || "").toLowerCase();
    const matches = state.bots.filter((b) => !q || b.name.toLowerCase().includes(q));
    if (!matches.length) { hideMentionPopover(); return; }
    let pop = $("#mention-popover");
    if (!pop) {
      pop = document.createElement("div");
      pop.id = "mention-popover";
      pop.className = "mention-popover";
      pop.setAttribute("role", "listbox");
      $(".composer").appendChild(pop);
    }
    window.__mentionPopoverOpen = true;
    chatInputEl.setAttribute("aria-activedescendant", "mention-option-0");
    pop.innerHTML = matches.map((b, i) => {
      const handle = b.name.split(/\s+/)[0];
      return '<button type="button" role="option" id="mention-option-' + i + '" aria-selected="' + (i === 0 ? "true" : "false") + '" class="mention-item' + (i === 0 ? " active" : "") + '" data-mention-handle="' + escHtml(handle) + '">' +
        '<span>' + escHtml(b.emoji) + '</span><strong>@' + escHtml(handle) + '</strong><span class="muted">' + escHtml(b.name) + '</span></button>';
    }).join("");
    pop.querySelectorAll(".mention-item").forEach((btn) => {
      btn.onmousedown = (ev) => {
        ev.preventDefault();
        const handle = btn.dataset.mentionHandle;
        const replaced = before.replace(/@[A-Za-z0-9_-]*$/, "@" + handle + " ");
        chatInputEl.value = replaced + val.slice(pos);
        chatInputEl.focus();
        hideMentionPopover();
      };
    });
  }
  chatInputEl.addEventListener("input", updateMentionPopover);
  chatInputEl.addEventListener("blur", () => setTimeout(hideMentionPopover, 150));
  chatInputEl.addEventListener("keydown", (e) => {
    if (e.isComposing || e.keyCode === 229) return;
    const enter = e.key === "Enter" || e.keyCode === 13;
    const mention = $("#mention-popover");
    const mentionOpen = Boolean(window.__mentionPopoverOpen && mention && !mention.classList.contains("hidden") && mention.getClientRects().length);
    if (!mentionOpen) window.__mentionPopoverOpen = false;
    const slash = $("#slash-cmd-popover");
    const slashOpen = Boolean(window.__slashPopoverOpen && slash && !slash.classList.contains("hidden") && slash.children.length && slash.getClientRects().length);
    if (!slashOpen) window.__slashPopoverOpen = false;
    if (mentionOpen) {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        const items = Array.from(mention.querySelectorAll(".mention-item"));
        if (items.length) {
          e.preventDefault();
          e.stopPropagation();
          let index = items.findIndex((item) => item.classList.contains("active"));
          if (index < 0) index = e.key === "ArrowDown" ? 0 : items.length - 1;
          else index = (index + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
          items.forEach((item, i) => {
            item.classList.toggle("active", i === index);
            item.setAttribute("aria-selected", i === index ? "true" : "false");
          });
          chatInputEl.setAttribute("aria-activedescendant", items[index].id);
          items[index].scrollIntoView({ block: "nearest" });
        }
        return;
      }
      if (e.key === "Escape") { e.preventDefault(); hideMentionPopover(); return; }
      if ((enter && !e.shiftKey) || e.key === "Tab") {
        const first = $("#mention-popover .mention-item.active") || $("#mention-popover .mention-item");
        if (first) { e.preventDefault(); first.dispatchEvent(new MouseEvent("mousedown")); return; }
      }
    }
    if (slashOpen && e.key === "Enter" && e.shiftKey) {
      if (typeof window.__closeSlashPopover === "function") window.__closeSlashPopover();
      return;
    }
    if (slashOpen && (enter || ["Tab", "ArrowDown", "ArrowUp", "Escape"].includes(e.key))) {
      return;
    }
    if (enter && !e.shiftKey) {
      e.preventDefault();
      $("#chat-form").requestSubmit();
    }
  });
  async function rememberBotModel(mid) {
    if (!mid || !state.activeBotId) return;
    const bot = getBot(state.activeBotId);
    if (bot) bot.default_model_id = mid;
    try {
      await api("/api/bots/" + state.activeBotId, { method: "PUT", body: JSON.stringify({ default_model_id: mid }) });
    } catch (_) {}
  }
  window.__rememberBotModel = rememberBotModel;
  $("#chat-model-select").onchange = async () => {
    const picked = $("#chat-model-select").value;
    const liveMid = await maybeActivateModel(picked);
    if (liveMid && liveMid !== picked) $("#chat-model-select").value = liveMid;
    const mid = $("#chat-model-select").value;
    const selectedChatId = state.activeChatId;
    rememberChatSelection(selectedChatId, mid);
    await rememberBotModel(mid);
    if (selectedChatId) {
      await api("/api/chats/" + selectedChatId, { method: "PUT", body: JSON.stringify({ model_id: mid }) });
    }
    if (state.activeChatId !== selectedChatId) return;
    const m = getModel(mid); $("#composer-hint").textContent = "Model: " + (m ? modelOptionLabel(m) : mid); updateChatModelBadge(mid);
    syncHeaderModelSelect(mid);
  };
  $("#chat-tools-toggle").onchange = async () => {
    if (!state.activeChatId) return;
    const enabled = $("#chat-tools-toggle").checked;
    const curChat = state.chats.find((c) => c.id === state.activeChatId);
    if (curChat) curChat.tools_enabled = enabled ? 1 : 0;
    await api("/api/chats/" + state.activeChatId, { method: "PUT", body: JSON.stringify({ tools_enabled: enabled }) });
  };
  $("#task-create-form").onsubmit = async (e) => {
    e.preventDefault();
    await api("/api/tasks", { method: "POST", body: JSON.stringify({ title: $("#task-title").value, bot_id: $("#task-bot").value, priority: $("#task-priority").value }) });
    $("#task-title").value = ""; toast("Task added"); loadTasks();
  };
  $("#tasks-filter-bot").onchange = loadTasks;
  $("#tasks-filter-status").onchange = loadTasks;
  $("#btn-add-knowledge").onclick = () => openKnowledgeModal(null);
  $("#shared-mem-form").onsubmit = async (e) => {
    e.preventDefault();
    await api("/api/memories", { method: "POST", body: JSON.stringify({ scope: "shared", content: $("#shared-mem-input").value }) });
    $("#shared-mem-input").value = ""; toast("Shared memory saved"); loadKnowledgeAndMemories();
  };
  $("#bot-mem-form").onsubmit = async (e) => {
    e.preventDefault();
    await api("/api/memories", { method: "POST", body: JSON.stringify({ scope: "bot", bot_id: $("#bot-mem-select").value, content: $("#bot-mem-input").value }) });
    $("#bot-mem-input").value = ""; toast("Bot memory saved"); loadKnowledgeAndMemories();
  };
  $("#bot-mem-select").onchange = loadKnowledgeAndMemories;
  $("#btn-new-routine").onclick = openRoutineModal;
  $("#btn-new-model").onclick = () => openModelModal(null);

  await loadBotsAndModels();
  await loadTasks();
  await refreshLocalSrvStatus();
  setInterval(refreshLocalSrvStatus, 12000);
}

init().catch((e) => toast("Init error: " + e.message));


// ---------------- v1.1 GPU Monitor & Auto-Safety ----------------
let hardwarePollInFlight = false;
let hardwarePollLast = 0;
async function refreshGpuStatus() {
  const pill = $("#gpu-pill");
  if (!pill || hardwarePollInFlight) return;
  hardwarePollInFlight = true;
  try {
    await refreshGpuStatusNow();
  } finally {
    hardwarePollInFlight = false;
    hardwarePollLast = Date.now();
  }
}

async function refreshGpuStatusNow() {
  const pill = $("#gpu-pill");
  if (!pill) return;
  try {
    const h = await api("/api/hardware");
    if (h.refreshing) return;
    const g = h.gpu || {};
    const c = h.cpu || {};
    const na = (v, suffix) => (v === null || v === undefined ? "N/A" : v + suffix);
    const parts = [];
    if (g.available) {
      let gpuTxt = (g.short_name || "GPU") + " " + na(g.temp_c, "°C");
      if (g.vram_total_gb !== null && g.vram_total_gb !== undefined) {
        gpuTxt += " · " + na(g.vram_used_gb, "") + "/" + g.vram_total_gb + " GB";
      }
      if (g.util_pct !== null && g.util_pct !== undefined) gpuTxt += " · " + g.util_pct + "%";
      parts.push(gpuTxt);
    } else {
      parts.push("GPU N/A");
    }
    let cpuTxt = "CPU " + (c.temp_c !== null && c.temp_c !== undefined ? na(c.temp_c, "°C") : (c.short_name || c.name || "N/A"));
    if (c.load_pct !== null && c.load_pct !== undefined) cpuTxt += " · " + Math.round(c.load_pct) + "%";
    parts.push(cpuTxt);
    pill.classList.remove("hidden", "warm", "hot");
    if (h.thermal === "hot") pill.classList.add("hot");
    else if (h.thermal === "warm") pill.classList.add("warm");
    const lvl = (t) => (t === "warm" || t === "hot" ? t : (t === "ok" ? "ok" : "na"));
    const tempHtml = (v, level) => '<span class="sensor-temp ' + (v === null || v === undefined ? "na" : lvl(level)) + '">' + escHtml(na(v, "°C")) + "</span>";
    const blocks = [];
    if (g.available) {
      let meta = "";
      if (g.vram_total_gb !== null && g.vram_total_gb !== undefined) meta += " · " + na(g.vram_used_gb, "") + "/" + g.vram_total_gb + " GB";
      if (g.util_pct !== null && g.util_pct !== undefined) meta += " · " + g.util_pct + "%";
      blocks.push('<span class="sensor-block"><span class="sensor-name">' + escHtml(g.short_name || "GPU") + "</span>" + tempHtml(g.temp_c, g.thermal) + (meta ? '<span class="sensor-meta">' + escHtml(meta) + "</span>" : "") + "</span>");
    } else {
      blocks.push('<span class="sensor-block"><span class="sensor-name">GPU</span><span class="sensor-temp na">N/A</span></span>');
    }
    let cpuMeta = "";
    if (c.load_pct !== null && c.load_pct !== undefined) cpuMeta = " · " + Math.round(c.load_pct) + "%";
    const cpuDisplay = (c.temp_c === null || c.temp_c === undefined) && (c.short_name || c.name)
      ? '<span class="sensor-temp sensor-cpu-name">' + escHtml(c.short_name || c.name) + '</span>'
      : tempHtml(c.temp_c, c.thermal);
    blocks.push('<span class="sensor-block"><span class="sensor-name">CPU</span>' + cpuDisplay + (cpuMeta ? '<span class="sensor-meta">' + escHtml(cpuMeta) + "</span>" : "") + "</span>");
    $("#gpu-label").innerHTML = blocks.join('<span class="sensor-sep" aria-hidden="true"></span>');
    const tip = [];
    tip.push(g.available ? ("GPU: " + (g.name || "") + ", " + na(g.temp_c, " C") + ", VRAM " + na(g.vram_used_gb, "") + "/" + na(g.vram_total_gb, "") + " GB, load " + na(g.util_pct, "%")) : "GPU: no readable NVIDIA or AMD sensor");
    tip.push("CPU: " + (c.name ? c.name + ", " : "") + (c.temp_c !== null && c.temp_c !== undefined ? na(c.temp_c, " C") : "temperature unavailable") + ", load " + na(c.load_pct, "%"));
    if (h.ram && h.ram.ram_total_gb) tip.push("RAM: " + h.ram.ram_used_gb + "/" + h.ram.ram_total_gb + " GB");
    tip.push("Thermal: " + (h.thermal === "unknown" ? "N/A" : h.thermal));
    pill.title = tip.join(" | ");
    if (typeof updateVramPill === "function") updateVramPill(h);
    if (h.warning) {
      $("#thermal-banner-text").textContent = h.warning;
      $("#thermal-banner").classList.remove("hidden");
      refreshLocalSrvStatus();
    } else if (h.thermal !== "hot") {
      // Temperatures are back in the safe range: clear the warning banner.
      $("#thermal-banner").classList.add("hidden");
    }
  } catch (_) {
    if (state.streamingChats.size && $("#gpu-label") && $("#gpu-label").children.length) return;
    pill.classList.remove("hidden");
    $("#gpu-label").innerHTML = '<span class="sensor-block"><span class="sensor-name">GPU</span><span class="sensor-temp na">N/A</span></span><span class="sensor-sep" aria-hidden="true"></span><span class="sensor-block"><span class="sensor-name">CPU</span><span class="sensor-temp na">N/A</span></span>';
  }
}

// ---------------- v1.1 Voice Dictation (Web Speech API) + Read Aloud ----------------
let recognition = null;
let micActive = false;
let micStarting = false;
let micBaseText = "";
let micAutoSendTimer = null;
let micProblem = false;
let micStatusTimer = null;
let micStartToken = 0;
let micContextToken = 0;
let micControlsReset = false;

const MIC_BROWSER_FALLBACK =
  "Your browser blocked or does not support Web Speech dictation. Open http://localhost:8765 in Chrome or Edge, " +
  "or click in the chat box and press Win + H to use Windows Voice Typing.";

function micToast(msg) {
  // Mic problems need longer than the normal 3.5 s toast so the fix can be read.
  const wrap = $("#toast-wrap");
  if (!wrap) return;
  const el = document.createElement("div");
  el.className = "toast";
  el.dataset.micToast = "1";
  el.textContent = msg;
  wrap.appendChild(el);
  setTimeout(() => el.remove(), 10000);
}

function setMicStatus(text, isProblem) {
  const st = $("#mic-status");
  if (!st) return;
  if (micStatusTimer) { clearTimeout(micStatusTimer); micStatusTimer = null; }
  if (!text) { st.classList.add("hidden"); return; }
  st.textContent = text;
  st.classList.remove("hidden");
  if (isProblem) {
    // Leave the problem visible for a while so it is not missed.
    micStatusTimer = setTimeout(() => { if (!micActive) st.classList.add("hidden"); }, 15000);
  }
}

function micProblemMessage(text, statusText) {
  micProblem = true;
  setMicStatus(statusText || "● Mic problem", true);
  micToast(text);
}

// v2.1.2 Local-first speech-to-text (faster-whisper) with mic picker, live input level meter,
// devicechange auto-reacquire, 8-second silence hint, and browser SpeechRecognition fallback.
let micSelectedDeviceId = safeStorageGet("cuddy_mic_device_id") || "default";
let micActiveLabel = "your microphone";
let micSilenceTimer = null;
let micMediaStream = null;
let micAudioCtx = null;
let micAnalyser = null;
let micProcessor = null;
let micSilentGain = null;
let micMediaRecorder = null;
let micRecorderChunks = [];
let micRecorderMime = "";
let micPcmChunks = [];
let micSampleRate = 16000;
let micPeakLevel = 0;
let micMeterRaf = null;
let micMode = "local"; // "local" | "browser"
let micLocalRecording = false;
let micHeardAnySpeech = false;
let micBrowserGotResult = false;
let micDeviceChangeBound = false;
let micSpeechStatusCache = null;

function shortMicName(label) {
  return String(label || "microphone").trim();
}

function setMicMeterVisible(show, levelPct) {
  const wrap = $("#mic-level-wrap");
  const bar = $("#mic-level-bar");
  if (!wrap || !bar) return;
  if (!show) {
    wrap.classList.add("hidden");
    bar.style.width = "4%";
    return;
  }
  wrap.classList.remove("hidden");
  const pct = Math.max(4, Math.min(100, Math.round(levelPct || 0)));
  bar.style.width = pct + "%";
}

function clearMicSilenceTimer() {
  if (micSilenceTimer) { clearTimeout(micSilenceTimer); micSilenceTimer = null; }
}

async function fetchLocalSpeechStatus(force) {
  if (!force && micSpeechStatusCache) return micSpeechStatusCache;
  try {
    const res = await fetch("/api/speech/status");
    if (res.ok) {
      micSpeechStatusCache = await res.json();
      return micSpeechStatusCache;
    }
  } catch (_) {}
  return { available: false, state: "unavailable" };
}

async function refreshMicDevices() {
  const sel = $("#mic-device-select");
  if (!sel || !navigator.mediaDevices || typeof navigator.mediaDevices.enumerateDevices !== "function") return [];
  try {
    const devs = await navigator.mediaDevices.enumerateDevices();
    const mics = devs.filter((d) => d.kind === "audioinput");
    const labeled = mics.filter((d) => (d.label && d.label.trim()) || d.deviceId);
    if (!labeled.length) {
      sel.innerHTML = "";
      sel.classList.add("hidden");
      return [];
    }
    const prev = micSelectedDeviceId || "default";
    sel.innerHTML = mics.map((d, idx) => {
      const id = d.deviceId || ("mic-" + idx);
      const lbl = (d.label && d.label.trim()) ? d.label.trim() : (id === "default" ? "Default Microphone" : ("Microphone " + (idx + 1)));
      return '<option value="' + escHtml(id) + '" title="' + escHtml(lbl) + '">' + escHtml(lbl) + "</option>";
    }).join("");
    const hasPrev = mics.some((d) => d.deviceId === prev);
    if (hasPrev) {
      sel.value = prev;
    } else {
      micSelectedDeviceId = mics[0].deviceId || "default";
      sel.value = micSelectedDeviceId;
      safeStorageSet("cuddy_mic_device_id", micSelectedDeviceId);
    }
    const chosen = mics.find((d) => d.deviceId === sel.value) || mics[0];
    if (chosen && chosen.label) micActiveLabel = chosen.label;
    sel.classList.toggle("hidden", micControlsReset);
    return mics;
  } catch (_) {
    return [];
  }
}

function bindMicDeviceEvents() {
  if (micDeviceChangeBound) return;
  micDeviceChangeBound = true;
  const sel = $("#mic-device-select");
  if (sel) {
    sel.onchange = async () => {
      micSelectedDeviceId = sel.value || "default";
      safeStorageSet("cuddy_mic_device_id", micSelectedDeviceId);
      const opt = sel.options[sel.selectedIndex];
      if (opt && opt.textContent) micActiveLabel = opt.textContent;
      if (micActive || micLocalRecording) {
        stopMic(true);
        setMicStatus("● Switching mic…");
        const context = micContextToken;
        setTimeout(() => { if (context === micContextToken) toggleMic(); }, 150);
      }
    };
  }
  if (navigator.mediaDevices && typeof navigator.mediaDevices.addEventListener === "function") {
    navigator.mediaDevices.addEventListener("devicechange", async () => {
      const context = micContextToken;
      await refreshMicDevices();
      if (context === micContextToken && (micActive || micLocalRecording)) {
        stopMic(true);
        setMicStatus("● Mic changed, reconnecting…");
        setTimeout(() => { if (context === micContextToken) toggleMic(); }, 250);
      }
    });
  }
  refreshMicDevices();
}

function cleanupLocalAudioNodes() {
  if (micMeterRaf) { cancelAnimationFrame(micMeterRaf); micMeterRaf = null; }
  setMicMeterVisible(false, 0);
  if (micMediaRecorder) {
    try { if (micMediaRecorder.state !== "inactive") micMediaRecorder.stop(); } catch (_) {}
    micMediaRecorder = null;
  }
  if (micProcessor) {
    try { micProcessor.onaudioprocess = null; micProcessor.disconnect(); } catch (_) {}
    micProcessor = null;
  }
  if (micSilentGain) {
    try { micSilentGain.disconnect(); } catch (_) {}
    micSilentGain = null;
  }
  if (micAnalyser) {
    try { micAnalyser.disconnect(); } catch (_) {}
    micAnalyser = null;
  }
  if (micAudioCtx) {
    try { micAudioCtx.close(); } catch (_) {}
    micAudioCtx = null;
  }
  if (micMediaStream) {
    micMediaStream.getTracks().forEach((t) => { try { t.stop(); } catch (_) {} });
    micMediaStream = null;
  }
}

function encodePcmToWavBlob(chunks, inputSampleRate) {
  let totalLen = 0;
  for (const c of chunks) totalLen += c.length;
  const merged = new Float32Array(totalLen);
  let offset = 0;
  for (const c of chunks) { merged.set(c, offset); offset += c.length; }
  // Downsample to 16kHz mono for fast, tiny WAV upload
  const targetRate = 16000;
  let samples = merged;
  if (inputSampleRate && inputSampleRate !== targetRate && merged.length > 1) {
    const ratio = inputSampleRate / targetRate;
    const outLen = Math.max(1, Math.round(merged.length / ratio));
    samples = new Float32Array(outLen);
    if (ratio > 1) {
      for (let i = 0; i < outLen; i++) {
        const start = Math.floor(i * ratio);
        const end = Math.min(merged.length, Math.max(start + 1, Math.floor((i + 1) * ratio)));
        let acc = 0;
        for (let j = start; j < end; j++) acc += merged[j];
        samples[i] = acc / (end - start);
      }
    } else {
      for (let i = 0; i < outLen; i++) {
        const pos = i * ratio;
        const idx = Math.min(merged.length - 1, Math.floor(pos));
        const nxt = Math.min(merged.length - 1, idx + 1);
        const frac = pos - idx;
        samples[i] = merged[idx] * (1 - frac) + merged[nxt] * frac;
      }
    }
  }
  const buffer = new ArrayBuffer(44 + samples.length * 2);
  const view = new DataView(buffer);
  const writeStr = (off, s) => { for (let i = 0; i < s.length; i++) view.setUint8(off + i, s.charCodeAt(i)); };
  writeStr(0, "RIFF");
  view.setUint32(4, 36 + samples.length * 2, true);
  writeStr(8, "WAVE");
  writeStr(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true); // PCM
  view.setUint16(22, 1, true); // mono
  view.setUint32(24, targetRate, true);
  view.setUint32(28, targetRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  writeStr(36, "data");
  view.setUint32(40, samples.length * 2, true);
  let pos = 44;
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]));
    view.setInt16(pos, s < 0 ? s * 0x8000 : s * 0x7fff, true);
    pos += 2;
  }
  return new Blob([buffer], { type: "audio/wav" });
}

function sanitizeDictationText(value) {
  if (typeof value !== "string") return "";
  let t = value.trim();
  if (!t) return "";
  if (t.startsWith("{") || t.startsWith("[")) {
    try {
      const obj = JSON.parse(t);
      t = obj && typeof obj === "object" && !Array.isArray(obj) ? (obj.text || obj.transcript || "") : "";
      if (typeof t !== "string") return "";
    } catch (_) {
      return "";
    }
  }
  t = t.replace(/<\|[^>]*\|>/g, "");
  if (/[}\]]\s*[,}\]"]/.test(t) || /^\s*"?(?:text|transcript|segments)"\s*:/.test(t)) return "";
  t = t.replace(/[{}\[\]\\]/g, " ").replace(/\s+/g, " ").trim();
  while (t && "\"',:".includes(t[0])) t = t.slice(1).trim();
  while (t && "\"',:".includes(t[t.length - 1])) t = t.slice(0, -1).trim();
  return /[\p{L}\p{N}]/u.test(t) ? t : "";
}

async function decodeRecordedSpeech(blob) {
  const Ctx = window.OfflineAudioContext || window.webkitOfflineAudioContext;
  if (!Ctx) return null;
  try {
    const ctx = new Ctx(1, 16000, 16000);
    const bytes = await blob.arrayBuffer();
    const decoded = await new Promise((resolve, reject) => {
      const result = ctx.decodeAudioData(bytes, resolve, reject);
      if (result && typeof result.then === "function") result.then(resolve, reject);
    });
    const mono = new Float32Array(decoded.length);
    for (let c = 0; c < decoded.numberOfChannels; c++) {
      const data = decoded.getChannelData(c);
      for (let i = 0; i < data.length; i++) mono[i] += data[i] / decoded.numberOfChannels;
    }
    return { samples: mono, rate: decoded.sampleRate };
  } catch (_) {
    return null;
  }
}

async function finishLocalMicAndTranscribe() {
  const context = micContextToken;
  const rec = micMediaRecorder;
  micLocalRecording = false;
  micActive = false;
  micStarting = false;
  clearMicSilenceTimer();

  // Flush MediaRecorder gracefully so backup chunks are complete if needed
  if (rec && rec.state !== "inactive") {
    await new Promise((resolve) => {
      let done = false;
      const finish = () => { if (!done) { done = true; resolve(); } };
      const prevStop = rec.onstop;
      rec.onstop = () => { try { if (prevStop) prevStop(); } catch (_) {} finish(); };
      try { if (typeof rec.requestData === "function") rec.requestData(); } catch (_) {}
      try { rec.stop(); } catch (_) { finish(); }
      setTimeout(finish, 600);
    });
  }

  if (context !== micContextToken) return;
  const chunks = micPcmChunks.slice();
  const recChunks = micRecorderChunks.slice();
  const recMime = micRecorderMime || "audio/webm";
  const srate = micSampleRate || 16000;
  const label = micActiveLabel || "your microphone";
  micPcmChunks = [];
  micRecorderChunks = [];
  micRecorderMime = "";
  cleanupLocalAudioNodes();
  const btn = $("#btn-mic");
  if (btn) { btn.classList.remove("recording"); btn.disabled = true; btn.textContent = "⏳ Transcribing..."; }
  const restoreMicBtn = () => {
    if (btn) { btn.disabled = false; btn.classList.remove("recording"); btn.textContent = "🎤 Dictate"; }
  };

  // Check if PCM chunks contain any non-zero samples; if AudioContext stalled, fall back to MediaRecorder blob.
  let pcmHasEnergy = false;
  for (let i = 0; i < chunks.length && !pcmHasEnergy; i++) {
    const c = chunks[i];
    for (let j = 0; j < c.length; j += 16) {
      if (Math.abs(c[j]) > 1e-5) { pcmHasEnergy = true; break; }
    }
  }

  let uploadBlob = null;
  let uploadContentType = "audio/wav";
  let uploadFilename = "dictation.wav";

  // MediaRecorder starts as soon as the microphone opens and flushes its final
  // samples on Stop. ScriptProcessor PCM can lose both the beginning and the end.
  let fullRecording = null;
  const recordedBlob = recChunks.length ? new Blob(recChunks, { type: recMime }) : null;
  if (recordedBlob && recordedBlob.size > 0) fullRecording = await decodeRecordedSpeech(recordedBlob);
  if (context !== micContextToken) return;
  let fullHasEnergy = false;
  if (fullRecording) {
    for (let i = 0; i < fullRecording.samples.length; i += 4) {
      if (Math.abs(fullRecording.samples[i]) > 0.0001) { fullHasEnergy = true; break; }
    }
  }
  const pcmDuration = chunks.reduce((n, c) => n + c.length, 0) / srate;
  // Duration alone does not show whether the recorder captured the speech.
  // Use the parallel PCM capture if it contains substantially more audible audio.
  const audibleSeconds = (parts, rate) => {
    let audible = 0;
    for (const part of parts) {
      const size = Math.max(1, Math.floor(rate * 0.02));
      for (let i = 0; i < part.length; i += size) {
        const end = Math.min(part.length, i + size);
        let sum = 0;
        for (let j = i; j < end; j++) sum += part[j] * part[j];
        if (Math.sqrt(sum / Math.max(1, end - i)) >= 0.008) audible += (end - i) / rate;
      }
    }
    return audible;
  };
  const recordedAudible = fullRecording ? audibleSeconds([fullRecording.samples], fullRecording.rate) : 0;
  const pcmAudible = chunks.length ? audibleSeconds(chunks, srate) : 0;
  // Prefer the capture containing more audible speech, even when the other
  // capture has a similar total duration because of silence.
  const pcmMoreComplete = pcmAudible >= 0.6 && (
    pcmAudible > recordedAudible * 1.5 + 0.2 || pcmAudible > recordedAudible + 0.6
  );
  if (!pcmMoreComplete && fullRecording && fullHasEnergy && (
      fullRecording.samples.length / fullRecording.rate + 0.15 >= pcmDuration ||
      recordedAudible > pcmAudible + 0.3)) {
    uploadBlob = encodePcmToWavBlob([fullRecording.samples], fullRecording.rate);
  } else if (chunks.length && (pcmHasEnergy || !recChunks.length)) {
    uploadBlob = encodePcmToWavBlob(chunks, srate);
  } else if (recordedBlob && fullRecording && !fullHasEnergy && !pcmHasEnergy) {
    uploadBlob = encodePcmToWavBlob([fullRecording.samples], fullRecording.rate);
  } else if (recordedBlob) {
    uploadBlob = recordedBlob;
    uploadContentType = recMime.split(";")[0].trim() || "audio/webm";
    uploadFilename = uploadContentType.includes("ogg") ? "dictation.ogg" : "dictation.webm";
  } else {
    restoreMicBtn();
    micProblemMessage("No audio was recorded from " + label + ". Pick another mic or try again.", "● No audio recorded");
    return;
  }

  // Never block transcription on the level meter: always send captured audio to /api/speech/transcribe.
  const st = await fetchLocalSpeechStatus(true);
  if (context !== micContextToken) return;
  if (st && st.available && !st.cached && st.state !== "ready") {
    setMicStatus("● Downloading local speech model (first use only)…");
  } else {
    setMicStatus("● Transcribing locally…");
  }
  try {
    const res = await fetch("/api/speech/transcribe", {
      method: "POST",
      headers: { "Content-Type": uploadContentType, "X-Filename": uploadFilename },
      body: uploadBlob,
    });
    const data = await res.json().catch(() => ({ ok: false, error: "HTTP " + res.status }));
    if (context !== micContextToken) return;
    if (!res.ok || !data.ok) {
      micProblemMessage(data.error || "Local speech transcription failed.", "● Transcription error");
      return;
    }
    const text = data.silent ? "" : sanitizeDictationText(data.text);
    if (!text) {
      micProblemMessage(
        "No speech detected. Check your mic picker or mute switch, then try speaking again.",
        "● No speech detected"
      );
      return;
    }
    const inp = $("#chat-input");
    if (inp) {
      inp.value = (micBaseText + text).trimStart();
      inp.focus();
    }
    setMicStatus("");
    if ($("#mic-autosend-toggle") && $("#mic-autosend-toggle").checked && inp && inp.value.trim() && !state.streaming) {
      $("#chat-form").requestSubmit();
    }
  } catch (e) {
    if (context === micContextToken) micProblemMessage("Could not transcribe locally: " + e.message, "● Transcription error");
  } finally {
    if (context === micContextToken) restoreMicBtn();
  }
}

function stopMic(keepStatus) {
  micStartToken++;
  clearMicSilenceTimer();
  if (micAutoSendTimer) { clearTimeout(micAutoSendTimer); micAutoSendTimer = null; }
  if (micMode === "local" && micLocalRecording) {
    if (keepStatus) {
      micLocalRecording = false;
      micActive = false;
      micStarting = false;
      micPcmChunks = [];
      cleanupLocalAudioNodes();
      const b = $("#btn-mic");
      if (b) { b.classList.remove("recording"); b.textContent = "🎤 Dictate"; }
      return;
    }
    finishLocalMicAndTranscribe();
    return;
  }
  if (recognition && (micActive || micStarting)) {
    try { recognition.stop(); } catch (_) {}
  }
  cleanupLocalAudioNodes();
  micActive = false;
  micStarting = false;
  const btn = $("#btn-mic");
  if (btn) { btn.classList.remove("recording"); btn.textContent = "🎤 Dictate"; }
  if (!keepStatus) setMicStatus("");
}

function resetDictationForBotSwitch() {
  const visible = ["#mic-device-select", "#mic-level-wrap", "#mic-status"].some((sel) => {
    const el = $(sel);
    return el && !el.classList.contains("hidden");
  });
  const btn = $("#btn-mic");
  const dictationToasts = $$('#toast-wrap [data-mic-toast="1"]');
  if (!visible && !micActive && !micStarting && !micLocalRecording && !(btn && btn.disabled) && !dictationToasts.length) {
    // Invalidate any pending start or automatic restart even if its controls are hidden.
    micContextToken++;
    return;
  }
  micContextToken++;
  micStartToken++;
  clearMicSilenceTimer();
  if (micAutoSendTimer) { clearTimeout(micAutoSendTimer); micAutoSendTimer = null; }
  if (recognition) {
    const old = recognition;
    recognition = null;
    old.onresult = old.onerror = old.onend = old.onstart = null;
    old.onaudiostart = old.onspeechstart = old.onsoundstart = old.onspeechend = null;
    try { old.abort(); } catch (_) {}
  }
  if (micMediaRecorder) {
    try { micMediaRecorder.ondataavailable = null; } catch (_) {}
  }
  try { cleanupLocalAudioNodes(); } catch (_) {}
  micActive = false;
  micStarting = false;
  micLocalRecording = false;
  micProblem = false;
  micHeardAnySpeech = false;
  micBrowserGotResult = false;
  micPcmChunks = [];
  micRecorderChunks = [];
  micRecorderMime = "";
  micBaseText = "";
  micControlsReset = true;
  setMicStatus("");
  const status = $("#mic-status");
  if (status) { status.textContent = ""; status.classList.add("hidden"); }
  $("#mic-device-select")?.classList.add("hidden");
  setMicMeterVisible(false);
  if (btn) {
    btn.disabled = false;
    btn.classList.remove("recording");
    btn.textContent = "🎤 Dictate";
  }
  dictationToasts.forEach((el) => el.remove());
}

{
  let currentBot = state.activeBotId;
  Object.defineProperty(state, "activeBotId", {
    enumerable: true,
    configurable: true,
    get() { return currentBot; },
    set(value) {
      const previous = currentBot;
      currentBot = value;
      if (previous !== value) resetDictationForBotSwitch();
    }
  });
}

function micErrorMessage(code) {
  switch (code) {
    case "not-allowed":
      return ["Microphone permission was blocked. Click the lock/mic icon in the address bar, allow the microphone for localhost, then click Dictate again. Also check Windows Settings > Privacy & security > Microphone.", "● Mic blocked"];
    case "service-not-allowed":
      return ["The browser's speech service is not allowed. " + MIC_BROWSER_FALLBACK, "● Speech blocked by browser"];
    case "audio-capture":
      return ["No microphone could be opened. Check that your mic is plugged in and selected in the mic picker or Windows Settings > System > Sound > Input.", "● No microphone"];
    case "no-speech":
      return ["No speech detected. Check your mic picker or mute switch, then try speaking again.", "● No speech detected"];
    case "network":
      return ["The browser's online speech service could not be reached (you may be offline or blocked by a firewall). Install faster-whisper (run install.bat) for 100% offline dictation, or press Win + H.", "● Speech network error"];
    case "language-not-supported":
      return ["This browser does not support English (en-US) dictation. " + MIC_BROWSER_FALLBACK, "● Language not supported"];
    case "bad-grammar":
      return ["The browser rejected the dictation settings. Click Speak to try again, or press Win + H in the chat box.", "● Mic error"];
    default:
      return ["Mic error: " + code + ". Click Speak to try again. If it keeps failing, " + MIC_BROWSER_FALLBACK, "● Mic error"];
  }
}

function getUserMediaErrorMessage(err) {
  const name = (err && err.name) || "";
  if (name === "NotAllowedError" || name === "PermissionDeniedError" || name === "SecurityError") {
    return ["Microphone permission was blocked. Click the lock/mic icon in the address bar, allow the microphone for localhost, then click Dictate again. Also check Windows Settings > Privacy & security > Microphone.", "● Mic blocked"];
  }
  if (name === "NotFoundError" || name === "DevicesNotFoundError") {
    return ["No microphone was found. Plug in or enable your mic, then choose it in the mic picker or Windows Settings > System > Sound > Input.", "● No microphone"];
  }
  if (name === "NotReadableError" || name === "TrackStartError" || name === "AbortError") {
    return ["The microphone could not be opened. It may be in use by another app (for example OBS, Discord, or a call). Close that app or pick another mic, then try again.", "● Mic unavailable"];
  }
  if (name === "OverconstrainedError") {
    return ["The selected microphone cannot be used. Pick a different mic from the dropdown, then try again.", "● Mic unavailable"];
  }
  return ["Could not access the microphone" + (name ? " (" + name + ")" : "") + ". " + MIC_BROWSER_FALLBACK, "● Mic unavailable"];
}

async function toggleMic() {
  bindMicDeviceEvents();
  if (micActive || micStarting || micLocalRecording) { stopMic(); return; }
  micControlsReset = false;
  micProblem = false;
  micHeardAnySpeech = false;
  micBrowserGotResult = false;
  const micHost = location.hostname;
  if (!window.isSecureContext && micHost !== "localhost" && micHost !== "127.0.0.1") {
    micProblemMessage(
      "Your browser blocks the Speak button over plain HTTP Wi-Fi. Tap inside the chat box and use your phone keyboard's microphone button instead (or use localhost / HTTPS).",
      "● Use keyboard mic on HTTP"
    );
    return;
  }

  micStarting = true;
  const token = ++micStartToken;
  const btn = $("#btn-mic");
  if (btn) btn.textContent = "⏹ Stop Mic";
  setMicStatus("● Starting mic…");

  // Create and resume AudioContext synchronously inside the click gesture so Chrome
  // never leaves it suspended after async status/permission awaits.
  const AudioCtx = window.AudioContext || window.webkitAudioContext;
  let preCtx = null;
  if (AudioCtx) {
    try {
      preCtx = new AudioCtx();
      if (preCtx.state === "suspended") preCtx.resume().catch(() => {});
    } catch (_) {
      preCtx = null;
    }
  }
  const closePreCtx = () => {
    if (preCtx) { try { preCtx.close(); } catch (_) {} preCtx = null; }
  };

  const useSpecificId = micSelectedDeviceId && micSelectedDeviceId !== "default" && micSelectedDeviceId !== "communications";
  const audioConstraint = useSpecificId
    ? { deviceId: { ideal: micSelectedDeviceId }, echoCancellation: false, noiseSuppression: false, autoGainControl: false }
    : { echoCancellation: false, noiseSuppression: false, autoGainControl: false };

  // Request the microphone while checking local speech availability so the
  // beginning of the user's speech is not lost waiting for that check.
  let earlyStream = null;
  if (navigator.mediaDevices && typeof navigator.mediaDevices.getUserMedia === "function" &&
      (!micSpeechStatusCache || micSpeechStatusCache.available)) {
    earlyStream = navigator.mediaDevices.getUserMedia({ audio: audioConstraint });
    earlyStream.catch(() => {});
  }
  const releaseEarlyStream = () => {
    if (earlyStream) {
      earlyStream.then((s) => s.getTracks().forEach((t) => { try { t.stop(); } catch (_) {} })).catch(() => {});
      earlyStream = null;
    }
  };
  const sttStatus = await fetchLocalSpeechStatus(true);
  if (token !== micStartToken || !micStarting) { releaseEarlyStream(); closePreCtx(); return; }

  if (sttStatus && sttStatus.available && earlyStream) {
    // The local recording path below takes ownership of this stream.
  } else {
    releaseEarlyStream();
  }

  // Local-first path: record with getUserMedia + Web Audio PCM WAV + MediaRecorder backup + live level meter,
  // then transcribe locally on the server with faster-whisper.
  if (sttStatus && sttStatus.available && navigator.mediaDevices && typeof navigator.mediaDevices.getUserMedia === "function") {
    let stream = null;
    try {
      const pendingStream = earlyStream;
      earlyStream = null;
      stream = await (pendingStream || navigator.mediaDevices.getUserMedia({ audio: audioConstraint }));
    } catch (err) {
      if (err && (err.name === "OverconstrainedError" || err.name === "ConstraintNotSatisfiedError")) {
        try {
          stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        } catch (err2) {
          err = err2;
        }
      }
      if (!stream) {
        closePreCtx();
        if (token !== micStartToken) return;
        micStarting = false;
        if (btn) { btn.classList.remove("recording"); btn.textContent = "🎤 Dictate"; }
        const [msg, st] = getUserMediaErrorMessage(err);
        micProblemMessage(msg, st);
        return;
      }
    }
    if (token !== micStartToken || !micStarting) {
      closePreCtx();
      stream.getTracks().forEach((t) => { try { t.stop(); } catch (_) {} });
      return;
    }
    const track = stream.getAudioTracks()[0];
    if (track && track.label) micActiveLabel = track.label;
    refreshMicDevices();

    // Pre-warm/download the local Whisper model in the background on first use.
    if (sttStatus.state !== "ready") {
      fetch("/api/speech/prepare", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }).catch(() => {});
    }

    if (!AudioCtx && typeof MediaRecorder === "undefined") {
      closePreCtx();
      stream.getTracks().forEach((t) => { try { t.stop(); } catch (_) {} });
      micStarting = false;
      micProblemMessage("Web Audio is not available in this browser.", "● Mic error");
      return;
    }

    micMode = "local";
    micMediaStream = stream;
    micPcmChunks = [];
    micRecorderChunks = [];
    micRecorderMime = "";
    micPeakLevel = 0;
    micBaseText = $("#chat-input").value.trim();
    if (micBaseText) micBaseText += " ";

    // Parallel MediaRecorder backup so recording succeeds even if Web Audio ever stalls
    if (typeof MediaRecorder !== "undefined") {
      try {
        const mimeCandidates = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus"];
        const chosenMime = mimeCandidates.find((m) => MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(m)) || "";
        micRecorderMime = chosenMime || "audio/webm";
        micMediaRecorder = chosenMime ? new MediaRecorder(stream, { mimeType: chosenMime }) : new MediaRecorder(stream);
        micMediaRecorder.ondataavailable = (ev) => {
          if (ev.data && ev.data.size > 0) micRecorderChunks.push(ev.data);
        };
        micMediaRecorder.start(250);
      } catch (_) {
        micMediaRecorder = null;
      }
    }

    if (AudioCtx) {
      micAudioCtx = preCtx || new AudioCtx();
      preCtx = null;
      if (micAudioCtx.state === "suspended") {
        try { await micAudioCtx.resume(); } catch (_) {}
      }
      if (token !== micStartToken || !micStarting) {
        stream.getTracks().forEach((t) => { try { t.stop(); } catch (_) {} });
        return;
      }
      micSampleRate = micAudioCtx.sampleRate || 16000;
      const source = micAudioCtx.createMediaStreamSource(stream);
      micAnalyser = micAudioCtx.createAnalyser();
      micAnalyser.fftSize = 1024;
      source.connect(micAnalyser);

      micProcessor = micAudioCtx.createScriptProcessor(4096, 1, 1);
      micSilentGain = micAudioCtx.createGain();
      micSilentGain.gain.value = 0;
      let lastLoudAt = Date.now();
      micProcessor.onaudioprocess = (ev) => {
        if (!micLocalRecording) return;
        const ch = ev.inputBuffer.getChannelData(0);
        const copy = new Float32Array(ch);
        micPcmChunks.push(copy);
        let sum = 0;
        for (let i = 0; i < copy.length; i += 4) sum += copy[i] * copy[i];
        const rms = Math.sqrt(sum / Math.max(1, Math.ceil(copy.length / 4)));
        if (rms > micPeakLevel) micPeakLevel = rms;
        if (rms > 0.006) {
          micHeardAnySpeech = true;
          lastLoudAt = Date.now();
          clearMicSilenceTimer();
        }
      };
      source.connect(micProcessor);
      micProcessor.connect(micSilentGain);
      micSilentGain.connect(micAudioCtx.destination);

      micLocalRecording = true;
      micActive = true;
      micStarting = false;
      if (btn) { btn.classList.add("recording"); btn.textContent = "⏹ Stop Mic"; }
      setMicStatus("● Recording (" + shortMicName(micActiveLabel) + ") - click Stop");
      setMicMeterVisible(true, 6);

      const floatArr = typeof micAnalyser.getFloatTimeDomainData === "function" ? new Float32Array(micAnalyser.fftSize) : null;
      const byteArr = new Uint8Array(micAnalyser.fftSize);
      const tickMeter = () => {
        if (!micLocalRecording || !micAnalyser) return;
        if (micAudioCtx && micAudioCtx.state === "suspended") {
          micAudioCtx.resume().catch(() => {});
        }
        let sum = 0;
        if (floatArr) {
          micAnalyser.getFloatTimeDomainData(floatArr);
          for (let i = 0; i < floatArr.length; i++) sum += floatArr[i] * floatArr[i];
        } else {
          micAnalyser.getByteTimeDomainData(byteArr);
          for (let i = 0; i < byteArr.length; i++) {
            const v = (byteArr[i] - 128) / 128;
            sum += v * v;
          }
        }
        const rms = Math.sqrt(sum / micAnalyser.fftSize);
        if (rms > micPeakLevel) micPeakLevel = rms;
        if (rms > 0.006) {
          micHeardAnySpeech = true;
          lastLoudAt = Date.now();
          clearMicSilenceTimer();
        }
        setMicMeterVisible(true, Math.min(100, rms * 450));
        // Auto-send after 2.2s pause if user spoke and toggle is on
        if ($("#mic-autosend-toggle") && $("#mic-autosend-toggle").checked && micHeardAnySpeech && (Date.now() - lastLoudAt > 2200)) {
          stopMic();
          return;
        }
        micMeterRaf = requestAnimationFrame(tickMeter);
      };
      micMeterRaf = requestAnimationFrame(tickMeter);
    } else {
      closePreCtx();
      micLocalRecording = true;
      micActive = true;
      micStarting = false;
      if (btn) { btn.classList.add("recording"); btn.textContent = "⏹ Stop Mic"; }
      setMicStatus("● Recording (" + shortMicName(micActiveLabel) + ") - click Stop");
    }

    // 8-second silence watchdog: advise user without ever stopping or blocking transcription
    clearMicSilenceTimer();
    micSilenceTimer = setTimeout(() => {
      if (!micLocalRecording || micHeardAnySpeech) return;
      if (micAudioCtx && micAudioCtx.state === "suspended") {
        micAudioCtx.resume().catch(() => {});
        return;
      }
      const hint = "No sound detected yet from " + micActiveLabel + ". Click Stop to transcribe anyway, or pick another mic.";
      setMicStatus("● Low/no level on " + shortMicName(micActiveLabel), true);
      micToast(hint);
    }, 8000);
    return;
  }
  closePreCtx();

  // Fallback path: browser SpeechRecognition (only if local faster-whisper is not installed)
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) {
    micStarting = false;
    if (btn) { btn.classList.remove("recording"); btn.textContent = "🎤 Dictate"; }
    micProblemMessage("Local speech engine is not installed and this browser does not support Web Speech. Run install.bat to enable offline dictation.", "● Speech unavailable");
    return;
  }
  if (navigator.mediaDevices && typeof navigator.mediaDevices.getUserMedia === "function") {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: audioConstraint });
      const track = stream.getAudioTracks()[0];
      if (track && track.label) micActiveLabel = track.label;
      stream.getTracks().forEach((t) => { try { t.stop(); } catch (_) {} });
      refreshMicDevices();
    } catch (err) {
      if (token !== micStartToken) return;
      micStarting = false;
      if (btn) { btn.classList.remove("recording"); btn.textContent = "🎤 Dictate"; }
      const [msg, st] = getUserMediaErrorMessage(err);
      micProblemMessage(msg, st);
      return;
    }
  }
  if (token !== micStartToken || !micStarting) return;

  micMode = "browser";
  recognition = new SR();
  recognition.lang = "en-US";
  recognition.continuous = true;
  recognition.interimResults = true;
  micBaseText = $("#chat-input").value.trim();
  if (micBaseText) micBaseText += " ";

  recognition.onstart = () => {
    micActive = true;
    micStarting = false;
    $("#btn-mic").classList.add("recording");
    $("#btn-mic").textContent = "⏹ Stop Mic";
    setMicStatus("● Listening (" + shortMicName(micActiveLabel) + ")…");
  };
  recognition.onaudiostart = () => {
    if (micActive || micStarting) setMicStatus("● Mic on (" + shortMicName(micActiveLabel) + ")…");
    clearMicSilenceTimer();
    micSilenceTimer = setTimeout(() => {
      if (micActive && !micHeardAnySpeech && !micBrowserGotResult) {
        const hint = "No sound from " + micActiveLabel + ". Pick another mic, or reload the page/restart the browser if you just plugged one in.";
        setMicStatus("● No sound from " + shortMicName(micActiveLabel), true);
        micToast(hint);
      }
    }, 8000);
  };
  recognition.onspeechstart = () => {
    micHeardAnySpeech = true;
    clearMicSilenceTimer();
    if (micActive) setMicStatus("● Hearing you…");
  };
  recognition.onsoundstart = () => {
    micHeardAnySpeech = true;
    clearMicSilenceTimer();
    if (micActive) setMicStatus("● Hearing sound…");
  };
  recognition.onspeechend = () => {
    if (micActive) setMicStatus("● Listening…");
  };
  recognition.onresult = (event) => {
    micBrowserGotResult = true;
    micHeardAnySpeech = true;
    clearMicSilenceTimer();
    let finalPart = "";
    let interimPart = "";
    for (let i = 0; i < event.results.length; i++) {
      const tr = sanitizeDictationText(event.results[i][0].transcript);
      if (event.results[i].isFinal) finalPart += tr;
      else interimPart += tr;
    }
    if (micActive) setMicStatus(interimPart.trim() ? "● Hearing you…" : "● Listening…");
    $("#chat-input").value = (micBaseText + finalPart + interimPart).trimStart();
    if (micAutoSendTimer) clearTimeout(micAutoSendTimer);
    if ($("#mic-autosend-toggle").checked && finalPart.trim() && !interimPart.trim()) {
      micAutoSendTimer = setTimeout(() => {
        stopMic();
        if ($("#chat-input").value.trim() && !state.streaming) {
          $("#chat-form").requestSubmit();
        }
      }, 1600);
    }
  };
  recognition.onerror = (ev) => {
    clearMicSilenceTimer();
    const code = (ev && ev.error) || "unknown";
    if (code === "aborted") { stopMic(); return; }
    const [msg, st] = micErrorMessage(code);
    micProblem = true;
    stopMic(true);
    micProblemMessage(msg, st);
  };
  recognition.onend = () => {
    clearMicSilenceTimer();
    if (micProblem) {
      micActive = false;
      micStarting = false;
      const b = $("#btn-mic");
      if (b) { b.classList.remove("recording"); b.textContent = "🎤 Dictate"; }
      return;
    }
    const endedSilently = micActive && !micBrowserGotResult;
    stopMic(endedSilently);
    if (endedSilently) {
      micProblemMessage(
        "No speech detected. Check your mic picker or mute switch, then try speaking again.",
        "● No speech detected"
      );
    }
  };
  try {
    recognition.start();
  } catch (e) {
    micStarting = false;
    if (btn) { btn.classList.remove("recording"); btn.textContent = "🎤 Dictate"; }
    micProblemMessage("Could not start the mic: " + e.message + ". " + MIC_BROWSER_FALLBACK, "● Mic error");
  }
}

async function loadAgentSettings() {
  const sel = $("#settings-max-tool-steps");
  if (!sel) return;
  try {
    const res = await fetch("/api/settings");
    if (res.ok) {
      const data = await res.json();
      if (data && data.max_tool_steps) {
        const val = String(data.max_tool_steps);
        if ([...sel.options].some((o) => o.value === val)) sel.value = val;
      }
    }
  } catch (_) {}
  if (!sel.dataset.bound) {
    sel.dataset.bound = "1";
    sel.onchange = async () => {
      try {
        const r = await fetch("/api/settings", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ max_tool_steps: Number(sel.value) }),
        });
        if (r.ok) toast("Research budget saved (" + sel.value + " steps)");
      } catch (e) {
        toast("Could not save setting: " + e.message);
      }
    };
  }
}

function _resetSpeakButtons() {
  document.querySelectorAll(".speak-msg-btn").forEach((b) => {
    b.classList.remove("speaking");
    b.textContent = "🔊 Read Aloud";
  });
}

function speakText(raw, msgId = null) {
  if (!("speechSynthesis" in window)) {
    toast("Read Aloud is not supported in this browser.");
    return;
  }
  if (msgId && state.speakingMsgId === msgId) {
    window.speechSynthesis.cancel();
    state.speakingMsgId = null;
    _resetSpeakButtons();
    return;
  }
  window.speechSynthesis.cancel();
  _resetSpeakButtons();
  const voices = typeof window.speechSynthesis.getVoices === "function" ? window.speechSynthesis.getVoices() : [];
  const clean = String(raw || "").replace(/```[\s\S]*?```/g, " code block omitted ").replace(/[#*`_>]/g, " ").replace(/\s+/g, " ").trim();
  if (!clean) return;
  const u = new SpeechSynthesisUtterance(clean.slice(0, 4000));
  u.rate = 1.03;
  state.speakingMsgId = msgId || ("tts-" + Date.now());
  const btn = msgId ? document.querySelector('.speak-msg-btn[data-speak-msg="' + msgId + '"]') : null;
  if (btn) {
    btn.classList.add("speaking");
    btn.textContent = "⏹ Stop";
  }
  const done = () => {
    state.speakingMsgId = null;
    _resetSpeakButtons();
  };
  u.onend = done;
  u.onerror = (event) => {
    done();
    if (event && (event.error === "canceled" || event.error === "interrupted")) return;
    if (!voices || voices.length === 0) return; // The missing-voices notice was already shown.
    toast("Read Aloud could not play audio in this browser.");
  };
  if (!voices || voices.length === 0) {
    toast("No text-to-speech voices were detected in this browser. Read Aloud may be silent.");
  }
  try {
    window.speechSynthesis.speak(u);
  } catch (e) {
    done();
    if (voices && voices.length) toast("Read Aloud failed: " + (e.message || e));
  }
}

// ---------------- v1.1 Quick Actions & Export Chat ----------------
const QUICK_PROMPTS = {
  seo: "Run a quick SEO & AEO audit on the page/topic below. Give me: (1) top 3 fixes, (2) target keywords & H2 outline, and (3) any indexing/AdSense risks to watch.\n\nSite / Page: ",
  copy: "Write natural, human-sounding copy for the topic below. Follow all standing rules: zero em dashes, zero banned AI phrases, crisp varied sentences, never invent facts.\n\nSite & Topic: ",
  code: "Fix or build the clean responsive HTML/CSS/Schema below (staging-only, mobile + desktop verified).\n\nDetails: ",
  qa: "Review the data/draft below for factual accuracy, missing fields, and rule compliance. Flag anything that looks invented or risky.\n\nData / Draft: ",
};

function exportChatMarkdown() {
  const bot = getBot(state.activeBotId);
  const chat = state.chats.find((c) => c.id === state.activeChatId);
  const title = (chat ? chat.title : "Cuddybots Chat");
  const lines = ["# " + title, "", "Exported from Cuddybots on " + new Date().toLocaleString(), ""];
  for (const m of state.currentMessages) {
    const who = m.role === "user" ? "You" : (m.sender_name || (bot ? bot.name : "Bot"));
    lines.push("## " + who);
    lines.push(m.content || "");
    lines.push("");
  }
  const blob = new Blob([lines.join("\n")], { type: "text/markdown;charset=utf-8" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = title.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") + ".md";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  toast("Exported chat as Markdown (.md)");
}

// Extra v1.1 click handlers
document.addEventListener("click", async (e) => {
  const t = e.target;
  const qa = t.closest(".qa-chip");
  if (qa) {
    const p = QUICK_PROMPTS[qa.dataset.qa] || "";
    $("#chat-input").value = p;
    $("#chat-input").focus();
    return;
  }
  const chkBtn = t.closest(".check-writing-btn");
  if (chkBtn) {
    const mid = chkBtn.dataset.checkMsg;
    const msg = state.currentMessages.find((m) => m.id === mid);
    if (!msg) return;
    chkBtn.disabled = true;
    try {
      const r = await api("/api/check-writing", { method: "POST", body: JSON.stringify({ text: msg.content || "" }) });
      const slot = document.getElementById("wc-" + mid);
      if (slot) {
        const isPass = r.verdict === "PASS";
        const issuesHtml = (r.issues || []).length
          ? '<ul class="wc-issues">' + r.issues.map((i) => "<li>" + escHtml(i) + "</li>").join("") + "</ul>"
          : '<div class="muted" style="margin-top:4px">Clean natural prose. Zero rule violations found.</div>';
        const fixBtn = isPass ? "" : '<button type="button" class="btn btn-xs btn-primary autofix-writing-btn" data-fix-msg="' + escHtml(mid) + '">✨ Auto-Fix Draft</button>';
        slot.innerHTML = '<div class="writing-check-box ' + (isPass ? "pass" : "rewrite") + '"><div class="wc-header"><span><span class="wc-badge ' + (isPass ? "pass" : "rewrite") + '">' + escHtml(r.verdict) + '</span> ' + r.stats.words + ' words · ' + r.stats.sentences + ' sentences</span>' + fixBtn + '</div>' + issuesHtml + '</div>';
        slot.dataset.issues = JSON.stringify(r.issues || []);
      }
    } finally { chkBtn.disabled = false; }
    return;
  }
  const fixBtn = t.closest(".autofix-writing-btn");
  if (fixBtn) {
    const mid = fixBtn.dataset.fixMsg;
    const slot = document.getElementById("wc-" + mid);
    let issues = [];
    try { issues = JSON.parse((slot && slot.dataset.issues) || "[]"); } catch (_) {}
    const prompt = "Rewrite your previous draft to fix ONLY these writing issues while keeping every single fact, number, and URL intact:\n" + issues.map((x) => "- " + x).join("\n");
    $("#chat-input").value = prompt;
    $("#chat-form").requestSubmit();
    return;
  }
  const spkBtn = t.closest(".speak-msg-btn");
  if (spkBtn) {
    const mid = spkBtn.dataset.speakMsg;
    const msg = state.currentMessages.find((m) => m.id === mid);
    if (msg) speakText(msg.content || "", mid);
    return;
  }
});

// Wire v1.1 controls after DOM ready
window.addEventListener("DOMContentLoaded", () => {
  const micBtn = $("#btn-mic");
  if (micBtn) micBtn.onclick = toggleMic;
  const expMd = $("#btn-export-md");
  if (expMd) expMd.onclick = exportChatMarkdown;
  const expPr = $("#btn-export-print");
  if (expPr) expPr.onclick = () => window.print();
  const disTh = $("#btn-dismiss-thermal");
  if (disTh) disTh.onclick = () => $("#thermal-banner").classList.add("hidden");
  refreshGpuStatus();
  setInterval(() => {
    if (document.hidden) return;
    if (state.streamingChats.size && Date.now() - hardwarePollLast < 10000) return;
    refreshGpuStatus();
  }, 5000);
});

// ---------------- v1.2 Live Activity Panel + tool status ----------------
const activityState = { bots: [], serverNow: null, receivedAt: 0, open: null };

function parseUtc(s) {
  if (!s) return null;
  const t = Date.parse(s);
  return isNaN(t) ? null : t;
}

function fmtElapsed(sec) {
  sec = Math.max(0, Math.floor(sec));
  if (sec < 60) return sec + "s";
  const m = Math.floor(sec / 60);
  if (m < 60) return m + "m " + (sec % 60) + "s";
  return Math.floor(m / 60) + "h " + (m % 60) + "m";
}

function fmtAgo(iso) {
  const t = parseUtc(iso);
  if (!t) return "";
  const drift = activityState.serverNow ? (activityState.receivedAt - activityState.serverNow) : 0;
  const sec = (Date.now() - drift - t) / 1000;
  if (sec < 45) return "just now";
  if (sec < 3600) return Math.round(sec / 60) + "m ago";
  if (sec < 86400) return Math.round(sec / 3600) + "h ago";
  return Math.round(sec / 86400) + "d ago";
}

function activityOpenPref() {
  const saved = safeStorageGet("lbs_activity_open");
  if (saved === "1") return true;
  if (saved === "0") return false;
  return window.innerWidth >= 1200;
}

function setActivityOpen(open, remember) {
  activityState.open = open;
  if (open && window.innerWidth <= 600) {
    const filesDrawer = $("#files-drawer");
    if (filesDrawer && !filesDrawer.classList.contains("hidden")) {
      filesDrawer.classList.add("hidden");
      const filesButton = $("#btn-files-toggle");
      if (filesButton) filesButton.setAttribute("aria-pressed", "false");
    }
  }
  const panel = $("#activity-panel");
  if (panel) panel.classList.toggle("open", open);
  const btn = $("#btn-activity-toggle");
  if (btn) btn.setAttribute("aria-pressed", open ? "true" : "false");
  if (remember) safeStorageSet("lbs_activity_open", open ? "1" : "0");
}

function statusLabel(b, elapsed) {
  const d = b.detail || "";
  if (b.status === "thinking") return "Thinking… " + elapsed;
  if (b.status === "tool") {
    if (/^Fetching/i.test(d)) return "Fetching URL… " + elapsed;
    if (/^Searching/i.test(d)) return "Searching… " + elapsed;
    return "Using tool… " + elapsed;
  }
  if (b.status === "waiting_approval") return "Waiting Approval";
  if (b.status === "error") return "Error";
  return "Idle";
}

function renderActivity() {
  const list = $("#activity-list");
  if (!list) return;
  const bots = activityState.bots || [];
  if (!bots.length) { list.innerHTML = '<div class="muted">No bots yet.</div>'; return; }
  const drift = activityState.serverNow ? (activityState.receivedAt - activityState.serverNow) : 0;
  let activeCount = 0;
  list.innerHTML = bots.map((b) => {
    const active = b.status === "thinking" || b.status === "tool";
    const waiting = b.status === "waiting_approval";
    const err = b.status === "error";
    if (active || waiting) activeCount++;
    let elapsed = "";
    const st = parseUtc(b.started_at);
    if ((active || waiting) && st) elapsed = fmtElapsed((Date.now() - drift - st) / 1000);
    const dot = err ? "red" : waiting ? "amber" : active ? "green" : "";
    const cls = err ? " is-error" : waiting ? " is-waiting" : active ? " is-active" : "";
    const mine = b.bot_id === state.activeBotId ? " active-bot" : "";
    const detail = (active || waiting || err) ? (b.detail || "") : "Idle";
    const plainActivity = value => {
      let v = String(value || "")
        .replace(/\[([^\[\]\n]*)\]\((https?:\/\/[^\s\)]+)\)/g, "$1")
        .replace(/\*\*/g, "")
        .replace(/^\s*#{1,6}\s+/gm, "");
      if (/\|\s*[-:]{3,}/.test(v) || (v.match(/\|/g) || []).length >= 3) {
        v = v.split("|").map(x => x.trim()).filter(x => x && !/^:?-{3,}:?$/.test(x)).join(" / ");
      }
      return v;
    };
    const last = b.last_action ? ("Last: " + plainActivity(b.last_action) + (b.last_updated_at ? " · " + fmtAgo(b.last_updated_at) : "")) : "No activity yet";
    return '<button type="button" class="activity-card' + cls + mine + '" data-activity-bot="' + escHtml(b.bot_id) + '" data-activity-chat="' + escHtml(b.chat_id || "") + '">' +
      '<div class="activity-top"><span class="act-dot ' + dot + '"></span><span class="activity-name">' + escHtml((b.emoji || "") + " " + b.name) + '</span>' +
      '<span class="activity-state">' + escHtml(statusLabel(b, elapsed)) + "</span></div>" +
      (detail && detail.trim().toLowerCase() !== String(statusLabel(b, elapsed)).trim().toLowerCase() ? '<div class="activity-detail">' + escHtml(detail) + "</div>" : "") +
      '<div class="activity-last">' + escHtml(last) + "</div></button>";
  }).join("");
  const sub = $("#activity-sub");
  if (sub) sub.textContent = activeCount ? (activeCount + " bot" + (activeCount === 1 ? "" : "s") + " working now") : "All bots idle";
}

async function refreshActivity() {
  try {
    const res = await api("/api/activity");
    activityState.bots = res.bots || [];
    activityState.serverNow = parseUtc(res.now);
    activityState.receivedAt = Date.now();
    renderActivity();
  } catch (_) {}
}

function hideToolMarkup(text) {
  let t = String(text || "");
  t = t.replace(/\[TOOL:\s*[a-z_]+\s*\][\s\S]*?\[\/TOOL\]/gi, "");
  t = t.replace(/\[TOOL:[\s\S]*$/i, "");
  t = t.replace(/<tool_call>[\s\S]*?(?:<\/tool_call>|$)/gi, "");
  t = t.replace(/(?:<\|start\|>\s*assistant\s*)?(?:<\|channel\|>\s*[a-zA-Z0-9_.-]+\s*)?\bto=(?:functions\.|tools\.)?[a-zA-Z0-9_-]+(?:\s*<\|constrain\|>[^\s<]+)?\s*<\|message\|>[\s\S]*?(?:<\|(?:call|end|return|start)\|>|$)/gi, "");
  if (t.includes("<|channel|>final<|message|>")) {
    t = t.split("<|channel|>final<|message|>").pop();
  } else {
    t = t.replace(/<\|channel\|>\s*(?:analysis|commentary)\s*<\|message\|>[\s\S]*?(?:<\|(?:end|start|return)\|>|$)/gi, "");
  }
  t = t.replace(/<\|(?:start|end|channel|message|call|return|constrain)\|>/gi, "");
  const fence = String.fromCharCode(96, 96, 96);
  const re = new RegExp(fence + "(?:tool|json)?\\s*(\\{[\\s\\S]*?\\})\\s*" + fence, "g");
  t = t.replace(/\[TOOL:\s*mcp__[a-zA-Z0-9_-]+\s*\][\s\S]*?(?:\[\/TOOL\]|$)/gi, "");
  t = t.replace(re, (m, body) => /"(tool|name)"\s*:\s*"(mcp__[a-zA-Z0-9_-]+|read_file|list_dir|web_fetch|web_search|export_store_catalog|browser_open|audit_url|write_staging_file|package_staging_zip|list_workspace_files|read_workspace_file|write_workspace_file|append_workspace_file|create_csv|create_zip|copy_to_desktop|csv_summary|hostinger_list_staging|hostinger_upload_staging|write_file|run_command)"/.test(body) ? "" : m);
  return t;
}

function toolPillIcon(tool) {
  if (tool && tool.startsWith("mcp__")) return "🔌";
  if (tool === "web_fetch") return "🌐";
  if (tool === "web_search") return "🔎";
  if (tool === "export_store_catalog") return "🛒";
  if (tool === "browser_open") return "🧭";
  if (tool === "audit_url") return "🔍";
  if (tool === "write_staging_file") return "📝";
  if (tool === "package_staging_zip" || tool === "create_zip") return "📦";
  if (tool === "hostinger_list_staging" || tool === "hostinger_upload_staging") return "🚀";
  if (tool === "csv_summary" || tool === "create_csv") return "📊";
  if (tool === "copy_to_desktop") return "🖥️";
  if (tool === "list_workspace_files" || tool === "read_workspace_file" || tool === "write_workspace_file" || tool === "append_workspace_file") return "📁";
  return "🛠️";
}

function updateToolPill(streamId, payload) {
  const rowEl = document.getElementById(streamId);
  if (!rowEl) return;
  let stack = rowEl.querySelector(".tool-status-stack");
  if (!stack) {
    stack = document.createElement("div");
    stack.className = "tool-status-stack";
    const bubble = rowEl.querySelector(".stream-bubble");
    rowEl.insertBefore(stack, bubble);
  }
  const key = (payload.tool || "") + "|" + (payload.step || "") + "|" + (payload.detail || "");
  let pill = Array.from(stack.querySelectorAll(".tool-pill")).find((p) => p.dataset.key === key || (p.dataset.detail === (payload.detail || "") && p.dataset.tool === (payload.tool || "") && p.classList.contains("running")));
  if (!pill) {
    pill = document.createElement("div");
    stack.appendChild(pill);
  }
  pill.className = "tool-pill " + (payload.status || "running");
  pill.dataset.key = key;
  pill.dataset.tool = payload.tool || "";
  pill.dataset.detail = payload.detail || "";
  const prefix = payload.status === "done" ? "✓ " : payload.status === "error" ? "✕ " : "";
  pill.textContent = prefix + toolPillIcon(payload.tool) + " " + (payload.detail || payload.tool || "Working");
  scrollChatBottom();
}

function initActivityPanel() {
  setActivityOpen(activityOpenPref(), false);
  const toggle = $("#btn-activity-toggle");
  if (toggle) toggle.onclick = () => setActivityOpen(!activityState.open, true);
  const close = $("#btn-activity-close");
  if (close) close.onclick = () => setActivityOpen(false, true);
  const list = $("#activity-list");
  if (list) list.addEventListener("click", async (e) => {
    const card = e.target.closest("[data-activity-bot]");
    if (!card) return;
    const botId = card.dataset.activityBot;
    const chatId = card.dataset.activityChat;
    state.activeBotId = botId;
    if (chatId) state.activeChatId = chatId;
    renderBots();
    await loadChatsForBot(botId);
    if (chatId && state.chats.find((c) => c.id === chatId) && state.activeChatId !== chatId) {
      state.activeChatId = chatId;
      renderChats();
      await loadMessages(chatId);
    }
    switchTab("chat");
    renderActivity();
  });
  refreshActivity();
  setInterval(refreshActivity, 2000);
  setInterval(() => { if (activityState.open) renderActivity(); }, 1000);
}

window.addEventListener("DOMContentLoaded", initActivityPanel);


// ---------------- v1.3 Staging & Integrations Panel ----------------

async function loadIntegrations() {
  try {
    const data = await api("/api/integrations/status");
    const h = data.hostinger || {};
    const badge = $("#hostinger-status-badge");
    const meta = $("#hostinger-meta");
    if (badge) {
      const st = h.status || "not_configured";
      badge.className = "status-badge " + (st === "connected" ? "connected" : st === "ready" ? "ready" : "offline");
      badge.textContent = st === "connected" ? "Connected" : st === "ready" ? "Ready" : "Not Configured";
    }
    if (meta) {
      const pats = (h.allowlist_patterns || []).join(", ");
      meta.innerHTML =
        '<div><strong>Wrapper:</strong> <code>' + escHtml(h.wrapper_path || "") + '</code> ' + (h.wrapper_exists ? "✅" : "⚠️ missing") + '</div>' +
        '<div><strong>Node &amp; Token:</strong> ' + (h.node_found ? "Node ✅" : "Node ⚠️") + ' • ' + (h.token_configured ? "Token file ✅ (masked)" : "Token ⚠️") + '</div>' +
        '<div><strong>Allowlist:</strong> <code>' + escHtml(pats) + '</code></div>' +
        (h.last_test_summary ? '<div class="muted" style="margin-top:4px">Last check: ' + escHtml(h.last_test_summary) + '</div>' : '');
    }

    const wp = data.wpstaging || {};
    const wpBadge = $("#wpstaging-status-badge");
    if (wpBadge) {
      wpBadge.className = "status-badge " + (wp.configured ? "ready" : "offline");
      wpBadge.textContent = wp.configured ? "Configured (Staging)" : "Not Configured";
    }
    if ($("#wpstaging-url") && !$("#wpstaging-url").matches(":focus")) $("#wpstaging-url").value = wp.staging_url || "";
    if ($("#wpstaging-user") && !$("#wpstaging-user").matches(":focus")) $("#wpstaging-user").value = wp.username || "";
    if ($("#wpstaging-pwd-hint")) $("#wpstaging-pwd-hint").textContent = wp.has_password ? "(saved: " + wp.password_hint + ")" : "(not set)";

    const projs = data.projects || [];
    const cnt = $("#staging-projects-count");
    if (cnt) cnt.textContent = projs.length + (projs.length === 1 ? " project" : " projects");
    const plist = $("#staging-projects-list");
    if (plist) {
      if (!projs.length) {
        plist.innerHTML = '<div class="muted">No staging projects yet. Ask a bot to build a page with <code>write_staging_file</code>.</div>';
      } else {
        plist.innerHTML = projs.map((p) =>
          '<div class="staging-project-row">' +
            '<div><strong>' + escHtml(p.project) + '</strong> <span class="muted">(' + p.file_count + ' files' + (p.has_zip ? ', ZIP ready' : '') + ')</span></div>' +
            '<a class="btn btn-xs btn-secondary" href="' + escHtml(previewViewPath(p.preview_url)) + '" target="_blank" rel="noopener">Open Preview ↗</a>' +
          '</div>'
        ).join("");
      }
    }
  } catch (e) {
    console.error("loadIntegrations failed", e);
  }
}

function initIntegrationsPanel() {
  const refBtn = $("#btn-refresh-integrations");
  if (refBtn) refBtn.onclick = loadIntegrations;

  const hBtn = $("#btn-test-hostinger");
  if (hBtn) {
    hBtn.onclick = async () => {
      const out = $("#hostinger-test-output");
      hBtn.disabled = true;
      if (out) out.textContent = "Testing staging-only Hostinger MCP wrapper…";
      try {
        const res = await api("/api/integrations/hostinger/test", { method: "POST", body: "{}" });
        if (!res.ok) {
          const msg = res.error || "Hostinger Staging MCP is not configured yet.";
          if (out) out.textContent = "⚠️ " + msg;
          toast("Hostinger staging is not configured yet");
          return;
        }
        const r = res.result || {};
        const stCount = Array.isArray(r.staging_sites) ? r.staging_sites.length : 0;
        const lvCount = r.live_sites_locked_count || 0;
        if (out) out.textContent = "✅ Connected: " + stCount + " staging site(s) ready, " + lvCount + " live site(s) hard-blocked.";
        toast("Hostinger Staging MCP connected");
        loadIntegrations();
      } catch (err) {
        if (out) out.textContent = "⚠️ " + (err.message || err);
        toast("Hostinger test failed");
      } finally {
        hBtn.disabled = false;
      }
    };
  }

  const wpForm = $("#wpstaging-form");
  if (wpForm) {
    wpForm.onsubmit = async (e) => {
      e.preventDefault();
      const out = $("#wpstaging-test-output");
      try {
        await api("/api/integrations/wpstaging", {
          method: "POST",
          body: JSON.stringify({
            staging_url: ($("#wpstaging-url").value || "").trim(),
            username: ($("#wpstaging-user").value || "").trim(),
            app_password: ($("#wpstaging-pwd").value || "").trim(),
          }),
        });
        $("#wpstaging-pwd").value = "";
        if (out) out.textContent = "✅ WordPress staging config saved locally (password masked).";
        toast("WordPress staging config saved");
        loadIntegrations();
      } catch (err) {
        if (out) out.textContent = "🚫 " + (err.message || err);
        toast(err.message || "Save blocked");
      }
    };
  }

  const wpTest = $("#btn-test-wpstaging");
  if (wpTest) {
    wpTest.onclick = async () => {
      const out = $("#wpstaging-test-output");
      const urlVal = ($("#wpstaging-url") && $("#wpstaging-url").value || "").trim();
      if (!urlVal) {
        const msg = "Enter a WordPress staging URL and save settings before testing.";
        if (out) out.textContent = "⚠️ " + msg;
        toast(msg);
        return;
      }
      wpTest.disabled = true;
      if (out) out.textContent = "Testing read-only WordPress staging REST endpoint…";
      try {
        const res = await api("/api/integrations/wpstaging/test", { method: "POST", body: "{}" });
        if (!res.ok) {
          const msg = res.error || "WordPress staging test failed.";
          if (out) out.textContent = "⚠️ " + msg;
          toast(msg);
          return;
        }
        if (out) out.textContent = "✅ Reachable (HTTP " + (res.status || 200) + "): " + (res.site_or_user || "");
        toast("WordPress staging reachable");
      } catch (err) {
        if (out) out.textContent = "⚠️ " + (err.message || err);
        toast("WordPress staging test failed");
      } finally {
        wpTest.disabled = false;
      }
    };
  }
}

document.addEventListener("DOMContentLoaded", () => {
  initIntegrationsPanel();
  loadIntegrations();
});

// ================= v1.4 UX upgrades =================
// 1) One-click prompt templates (never auto-send)
const PROMPT_TEMPLATES = {
  build: "@Web Build a clean, modern, mobile-friendly website for [site/project name]. Save every file in staging/[site/project name]/ with an index.html, styles.css, and any needed pages. Use natural, human-sounding copy with no AI clichés, make it look polished on phone and desktop, then give me the local preview link.",
  staging: "@Web Package staging/[project]/ into a ZIP and upload it to the Hostinger staging host your Hostinger staging domain. Show me the Approve/Deny card before anything is uploaded, and give me the staging link when it is done.",
  seo: "Run an SEO & AEO audit on [live site URL] using the audit_url tool. List the title, meta description, headings, schema, and indexing issues you find, then give me the top 5 fixes in priority order.",
  post: "@Web Write a natural, helpful [article or landing page] about [topic] for [site name]. Write like a real person: plain words, varied sentence length, no AI clichés or filler, no em dashes, and never invent facts, prices, or numbers. Start with a clear title and end with a short, useful next step.",
  competitor: "@Data Use web_search and web_fetch to research the competitor [competitor name or URL]. Summarize what they offer, their pricing if it is published, what their pages do well, and where [my site] can do better. Cite the URLs you used and don't guess at anything you couldn't find.",
  csv: "@Data Use the csv_summary tool on the workspace CSV [uploads/filename.csv] and explain the results in plain English: what the columns are, how many rows, any missing values, and the key numbers or patterns I should know about.",
};

function applyPromptTemplate(key) {
  const text = PROMPT_TEMPLATES[key];
  if (!text) return;
  const input = $("#chat-input");
  input.value = text;
  input.focus();
  const start = text.indexOf("[");
  const end = start >= 0 ? text.indexOf("]", start) : -1;
  if (start >= 0 && end > start) input.setSelectionRange(start, end + 1);
  else input.setSelectionRange(text.length, text.length);
}

// 2) Drag-and-drop + paperclip attachments
const ATTACH_ALLOWED = [".csv", ".tsv", ".txt", ".md", ".html", ".htm", ".css", ".js", ".json", ".xml", ".yaml", ".yml", ".sql", ".py", ".ps1", ".log", ".pdf", ".xlsx", ".png", ".jpg", ".jpeg", ".webp", ".gif"];
const ATTACH_MAX = 10 * 1024 * 1024;
state.attachments = [];

function fmtBytes(n) {
  if (n < 1024) return n + " B";
  if (n < 1024 * 1024) return (n / 1024).toFixed(1) + " KB";
  return (n / 1024 / 1024).toFixed(1) + " MB";
}

function renderAttachChips() {
  const row = $("#attach-chip-row");
  if (!row) return;
  if (!state.attachments.length) { row.classList.add("hidden"); row.innerHTML = ""; return; }
  row.classList.remove("hidden");
  row.innerHTML = state.attachments.map((a, i) =>
    '<span class="attach-chip" title="' + escHtml(a.relative_path) + '">📎 ' + escHtml(a.relative_path) +
    ' <span class="attach-size">' + fmtBytes(a.size_bytes || 0) + '</span>' +
    '<button type="button" class="attach-remove" data-attach-remove="' + i + '" title="Remove attachment">×</button></span>'
  ).join("");
}

function showAttachmentProgress(text, cancel) {
  let row = $("#attach-progress");
  if (!row) {
    const chips = $("#attach-chip-row");
    if (!chips) return;
    row = document.createElement("div");
    row.id = "attach-progress";
    row.className = "attach-progress";
    row.setAttribute("role", "status");
    row.setAttribute("aria-live", "polite");
    chips.insertAdjacentElement("afterend", row);
  }
  row.innerHTML = "";
  row.hidden = !text;
  if (!text) return;
  const label = document.createElement("span");
  label.textContent = text;
  row.appendChild(label);
  if (cancel) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn btn-xs btn-ghost";
    btn.textContent = "Cancel upload";
    btn.onclick = cancel;
    row.appendChild(btn);
  }
}

function sendAttachment(fd, filename) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    let finished = false;
    const finish = (err, value) => {
      if (finished) return;
      finished = true;
      clearTimeout(timer);
      if (err) reject(err);
      else resolve(value);
    };
    const cancel = () => {
      finish(new Error("Upload canceled."));
      try { xhr.abort(); } catch (_) {}
    };
    const update = (text) => showAttachmentProgress(text, cancel);
    const timer = setTimeout(() => {
      finish(new Error("The upload timed out. Try attaching the file again."));
      try { xhr.abort(); } catch (_) {}
    }, 30000);
    try {
      xhr.open("POST", "/api/upload", true);
      xhr.timeout = 30000;
      xhr.upload.onprogress = (e) => {
        if (finished) return;
        if (e.lengthComputable && e.total) {
          const pct = Math.min(100, Math.round(e.loaded * 100 / e.total));
          update(pct < 100 ? ("Uploading " + filename + "... " + pct + "%") : ("Processing " + filename + "..."));
        }
      };
      xhr.onload = () => {
        let data = {};
        try { data = JSON.parse(xhr.responseText || "{}") || {}; } catch (_) {}
        if (!xhr.status) finish(new Error("The connection closed before the upload finished."));
        else finish(null, { status: xhr.status, ok: xhr.status >= 200 && xhr.status < 300, data });
      };
      xhr.onerror = () => finish(new Error("Could not connect to Cuddybots. Try attaching the file again."));
      xhr.ontimeout = () => finish(new Error("The upload timed out. Try attaching the file again."));
      xhr.onabort = () => finish(new Error("Upload canceled."));
      update("Uploading " + filename + "...");
      xhr.send(fd);
    } catch (err) {
      finish(err);
    }
  });
}

state.uploadingAttachments = 0;
async function uploadAttachmentFiles(fileList) {
  const files = Array.from(fileList || []);
  if (!files.length) return;
  state.uploadingAttachments = (state.uploadingAttachments || 0) + 1;
  try {
    for (const f of files) {
      const ext = (f.name.match(/\.[^.]+$/) || [""])[0].toLowerCase();
      if (!ATTACH_ALLOWED.includes(ext)) { toast("Can't attach " + f.name + ": this file type is not supported."); continue; }
      if (f.size > ATTACH_MAX) { toast("Can't attach " + f.name + ": larger than 10 MB."); continue; }
      if (f.size === 0) { toast("Can't attach " + f.name + ": the file is empty."); continue; }
      const fd = new FormData();
      fd.append("file", f, f.name);
      try {
        const res = await sendAttachment(fd, f.name);
        const data = res.data;
        if (res.status === 401 && data.auth_required && typeof showMobileAuthModal === "function") { showMobileAuthModal(); break; }
        if (!res.ok || !data.ok || !data.relative_path) {
          toast("Upload failed: " + (data.error || (res.ok ? "The server returned an invalid response." : ("HTTP " + res.status))));
          continue;
        }
        state.attachments.push(data);
        renderAttachChips();
        toast("Attached " + data.relative_path);
      } catch (err) {
        toast("Upload failed: " + ((err && err.message) || err));
      }
    }
  } finally {
    state.uploadingAttachments = Math.max(0, (state.uploadingAttachments || 1) - 1);
    if (!state.uploadingAttachments) showAttachmentProgress("");
    renderAttachChips();
    const input = $("#chat-input");
    if (input) input.focus();
  }
}

function initAttachments() {
  const panel = $("#panel-chat");
  const overlay = $("#drop-overlay");
  const btn = $("#btn-attach");
  const picker = $("#attach-file-input");
  if (btn && picker) btn.onclick = () => {
    try {
      picker.value = "";
      picker.click();
    } catch (err) {
      toast("Could not open the file picker. Drag and drop the file into the chat instead.");
    }
  };
  if (picker) picker.onchange = () => {
    const selected = Array.from(picker.files || []);
    picker.value = "";
    if (selected.length) {
      uploadAttachmentFiles(selected).catch((err) => toast("Upload failed: " + ((err && err.message) || err)));
    }
  };
  const chipRow = $("#attach-chip-row");
  if (chipRow) chipRow.addEventListener("click", (e) => {
    const rm = e.target.closest("[data-attach-remove]");
    if (!rm) return;
    state.attachments.splice(Number(rm.dataset.attachRemove), 1);
    renderAttachChips();
  });
  if (!panel || !overlay) return;
  let depth = 0;
  const hasFiles = (e) => e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("Files");
  panel.addEventListener("dragenter", (e) => { if (!hasFiles(e)) return; e.preventDefault(); depth++; overlay.classList.remove("hidden"); });
  panel.addEventListener("dragover", (e) => { if (!hasFiles(e)) return; e.preventDefault(); e.dataTransfer.dropEffect = "copy"; });
  panel.addEventListener("dragleave", (e) => { if (!hasFiles(e)) return; depth = Math.max(0, depth - 1); if (!depth) overlay.classList.add("hidden"); });
  panel.addEventListener("drop", (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    depth = 0;
    overlay.classList.add("hidden");
    uploadAttachmentFiles(e.dataTransfer.files);
  });
  window.addEventListener("dragover", (e) => { if (hasFiles(e)) e.preventDefault(); });
  window.addEventListener("drop", (e) => { if (hasFiles(e)) e.preventDefault(); });
}

// 3) Copy + Save to Desktop on every bot reply
function replyRawText(btn) {
  const mid = btn.dataset.replyMsg;
  const msg = mid ? state.currentMessages.find((m) => m.id === mid) : null;
  if (msg) return msg.content || "";
  const row = btn.closest(".msg-row");
  const bubble = row ? row.querySelector(".msg-bubble") : null;
  return bubble ? (bubble.innerText || "") : "";
}

function flashDone(btn, label) {
  const orig = btn.dataset.origLabel || btn.textContent;
  btn.dataset.origLabel = orig;
  btn.textContent = label;
  btn.classList.add("done");
  clearTimeout(btn._flashTimer);
  btn._flashTimer = setTimeout(() => { btn.textContent = orig; btn.classList.remove("done"); }, 2500);
}

async function copyReply(btn) {
  const text = replyRawText(btn);
  try {
    if (navigator.clipboard && window.isSecureContext) await navigator.clipboard.writeText(text);
    else throw new Error("clipboard api unavailable");
  } catch (_) {
    const ta = document.createElement("textarea");
    ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
    document.body.appendChild(ta); ta.select();
    try { document.execCommand("copy"); } catch (_) {}
    ta.remove();
  }
  flashDone(btn, "✓ Copied!");
}

async function saveReplyToDesktop(btn) {
  const text = replyRawText(btn);
  if (!text.trim()) { toast("Nothing to save."); return; }
  const row = btn.closest(".msg-row");
  const sender = row ? ((row.querySelector(".msg-meta span") || {}).textContent || "bot") : "bot";
  const title = (sender.replace(/[^A-Za-z0-9 ]+/g, " ").trim().replace(/\s+/g, "-") || "bot") + "-reply";
  btn.disabled = true;
  try {
    const res = await fetch("/api/export-desktop", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ content: text, title: title, format: "md" }),
    });
    const data = await res.json().catch(() => ({}));
    if (res.status === 401 && data.auth_required && typeof showMobileAuthModal === "function") { showMobileAuthModal(); return; }
    if (!res.ok || !data.ok) throw new Error(data.error || ("HTTP " + res.status));
    flashDone(btn, "Saved: " + data.filename);
    toast("Saved to Desktop: " + data.filename);
  } catch (err) {
    toast("Save failed: " + (err.message || err));
  } finally {
    btn.disabled = false;
  }
}

document.addEventListener("click", (e) => {
  const tpl = e.target.closest(".tpl-chip");
  if (tpl) { applyPromptTemplate(tpl.dataset.tpl); return; }
  const cp = e.target.closest(".copy-reply-btn");
  if (cp) { copyReply(cp); return; }
  const sv = e.target.closest(".save-reply-btn");
  if (sv) { saveReplyToDesktop(sv); }
});

window.addEventListener("DOMContentLoaded", () => { initAttachments(); });


// ================= v1.5 Upgrades: Presets, Sidebar Search/Rename, Model Switcher & Cloud Config =================
const QUICK_PRESETS = {
  rewrite: "Rewrite the text below so it sounds completely natural and human. Strip out AI fluff, hype, cliches, and em dashes. Keep it direct, clear, and accurate:\n\n[paste your text here]",
  summarize: "Summarize the content below in plain English, then list the concrete action items in priority order:\n\n[paste notes, email, or transcript here]",
  email: "Draft a clear, friendly, natural-sounding email to [recipient] about [topic]. Keep it concise and direct with no fluff:\n\nKey points to include: [points]",
  seo_outline: "Create a practical SEO and AEO content outline for the keyword '[target keyword]' on [site name]. Include a direct answer summary for AI engines, H2/H3 structure, FAQ questions real people ask, and key facts to verify.",
  guide: "Write a clean, easy, step-by-step guide for [task]. Number every step, keep each step short and clear, and avoid jargon.",
  pull_product: "Browse [https://example.com/product-or-collection] using web_fetch (or browser_open if JavaScript-rendered). Extract product names, SKUs, prices, key specs, and URLs, then save a clean CSV into workspace/products.csv using create_csv and give me a short summary.",
  build_stage: "Build a clean, responsive webpage for [topic/business] using write_staging_file in staging/[project-name]/index.html, share the local http://localhost:8765/preview/[project-name]/ link, and list available Hostinger staging targets with hostinger_list_staging.",
};

function applyQuickPreset(key) {
  const text = QUICK_PRESETS[key];
  if (!text) return;
  const input = $("#chat-input");
  input.value = text;
  input.focus();
  const start = text.indexOf("[");
  const end = start >= 0 ? text.indexOf("]", start) : -1;
  if (start >= 0 && end > start) input.setSelectionRange(start, end + 1);
  else input.setSelectionRange(text.length, text.length);
}

async function commitChatRename(chatId, newTitle) {
  if (state.renamingChatId !== chatId) return;
  state.renamingChatId = null;
  const clean = (newTitle || "").trim();
  if (clean) {
    await api("/api/chats/" + encodeURIComponent(chatId), {
      method: "PUT",
      body: JSON.stringify({ title: clean }),
    });
    const c = state.chats.find((x) => x.id === chatId);
    if (c) c.title = clean;
    toast("Chat renamed");
  }
  renderChats();
}

async function loadCloudConfig() {
  try {
    const res = await api("/api/cloud-config");
    const c = res.cloud_config || {};
    if ($("#cloud-cfg-enabled")) $("#cloud-cfg-enabled").checked = !!c.enabled;
    if ($("#cloud-cfg-name")) $("#cloud-cfg-name").value = c.name || "Optional Cloud Model";
    if ($("#cloud-cfg-url")) $("#cloud-cfg-url").value = c.base_url || "";
    if ($("#cloud-cfg-model")) $("#cloud-cfg-model").value = c.model_id || "";
    if ($("#cloud-cfg-key")) $("#cloud-cfg-key").value = "";
    if ($("#cloud-cfg-hint")) {
      $("#cloud-cfg-hint").textContent = c.has_key
        ? ("Saved API key: " + c.key_hint)
        : "No cloud API key saved (local models work with zero keys).";
    }
  } catch (_) {}
}

document.addEventListener("DOMContentLoaded", () => {
  // Preset chips
  document.addEventListener("click", (e) => {
    const p = e.target.closest("[data-preset]");
    if (p) applyQuickPreset(p.dataset.preset);
  });

  // More templates dropdown
  const moreSel = $("#more-templates-select");
  if (moreSel) {
    moreSel.onchange = () => {
      if (moreSel.value) {
        applyPromptTemplate(moreSel.value);
        moreSel.value = "";
      }
    };
  }

  // Sidebar search
  let searchTimer = null;
  const searchInp = $("#chat-search-input");
  if (searchInp) {
    searchInp.addEventListener("input", () => {
      state.chatSearchQuery = searchInp.value.trim();
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => loadChatsForBot(state.activeBotId), 180);
    });
  }

  // Archived toggle
  const archBtn = $("#btn-toggle-archived");
  if (archBtn) {
    archBtn.onclick = () => {
      state.showArchivedChats = !state.showArchivedChats;
      loadChatsForBot(state.activeBotId);
    };
  }

  // Inline rename keyboard/blur handling
  document.addEventListener("keydown", (e) => {
    const inp = e.target;
    if (inp && inp.id === "chat-rename-input") {
      if (e.key === "Enter") {
        e.preventDefault();
        commitChatRename(inp.dataset.renameSubmit, inp.value);
      } else if (e.key === "Escape") {
        e.preventDefault();
        state.renamingChatId = null;
        renderChats();
      }
    }
  });
  document.addEventListener("blur", (e) => {
    const inp = e.target;
    if (inp && inp.id === "chat-rename-input") {
      commitChatRename(inp.dataset.renameSubmit, inp.value);
    }
  }, true);

  // Header Model Switcher
  const hsel = $("#header-model-select");
  if (hsel) {
    hsel.onchange = async () => {
      const val = hsel.value || "";
      if (val.startsWith("local:")) {
        const variant = val.slice(6);
        try {
          const res = await api("/api/local-server/switch", {
            method: "POST",
            body: JSON.stringify({ variant }),
          });
          toast(res.message || "Switched local model");
          if (state.activeChatId) {
            rememberChatSelection(state.activeChatId, "local-llama");
            $("#chat-model-select").value = resolveLiveModelId("local-llama");
            updateChatModelBadge("local-llama");
            await api("/api/chats/" + state.activeChatId, {
              method: "PUT",
              body: JSON.stringify({ model_id: "local-llama" }),
            });
          }
          setTimeout(refreshLocalSrvStatus, 1800);
        } catch (err) {
          toast(err.message || "Model switch blocked");
          populateHeaderModelSelect();
        }
      } else if (val.startsWith("model:")) {
        const mid = val.slice(6);
        const selectedChatId = state.activeChatId;
        rememberChatSelection(selectedChatId, mid);
        if (typeof window.__rememberBotModel === "function") await window.__rememberBotModel(mid);
        if (selectedChatId) {
          await api("/api/chats/" + selectedChatId, {
            method: "PUT",
            body: JSON.stringify({ model_id: mid }),
          });
        }
        if (state.activeChatId !== selectedChatId) return;
        const m = getModel(mid);
        $("#composer-hint").textContent = "Model: " + (m ? modelOptionLabel(m) : mid);
        updateChatModelBadge(mid);
        toast("Active chat model: " + (m ? modelOptionLabel(m) : mid));
      }
    };
  }

  // Model settings gear shortcut
  const gearBtn = $("#btn-model-settings");
  if (gearBtn) {
    gearBtn.onclick = () => {
      switchTab("models");
      loadCloudConfig();
    };
  }

  // Optional Cloud Model form
  const cloudForm = $("#cloud-config-form");
  if (cloudForm) {
    cloudForm.onsubmit = async (e) => {
      e.preventDefault();
      try {
        await api("/api/cloud-config", {
          method: "POST",
          body: JSON.stringify({
            enabled: $("#cloud-cfg-enabled").checked,
            name: $("#cloud-cfg-name").value,
            base_url: $("#cloud-cfg-url").value,
            model_id: $("#cloud-cfg-model").value,
            api_key: $("#cloud-cfg-key").value,
          }),
        });
        toast("Optional cloud model config saved");
        await loadCloudConfig();
        await loadBotsAndModels();
      } catch (err) {
        toast("Save failed: " + err.message);
      }
    };
  }
  loadCloudConfig();
});


// ================= v1.6 Workspace Files Drawer =================
function formatBytes(n) {
  if (n < 1024) return n + " B";
  if (n < 1024 * 1024) return (n / 1024).toFixed(1) + " KB";
  return (n / (1024 * 1024)).toFixed(2) + " MB";
}

async function loadWorkspaceFiles() {
  const list = $("#files-drawer-list");
  const sub = $("#files-drawer-sub");
  if (!list) return;
  try {
    const res = await api("/api/workspace/files");
    const files = res.files || [];
    if (sub) sub.textContent = files.length + (files.length === 1 ? " file in workspace" : " files in workspace");
    if (!files.length) {
      list.innerHTML = '<div class="muted" style="padding:12px">No files in workspace yet. Ask a bot to create a CSV/file or drop files into chat.</div>';
      return;
    }
    list.innerHTML = files.map((f) => {
      const rp = escHtml(f.relative_path);
      const staged = f.source === "staging";
      const dl = "/api/workspace/download?path=" + encodeURIComponent(f.relative_path) + (staged ? "&source=staging" : "");
      return '<div class="ws-file-row">'
        + '<div class="ws-file-info">'
        + '<div class="ws-file-name" title="' + rp + '">' + escHtml(f.name) + '</div>'
        + '<div class="ws-file-meta">' + rp + ' · ' + formatBytes(f.size_bytes || 0) + '</div>'
        + '</div>'
        + '<div class="ws-file-actions">'
        + (f.preview_path ? '<a class="btn btn-xs btn-secondary ws-preview-btn" href="' + escHtml(f.preview_path) + '" target="_blank" rel="noopener" title="Open Live Preview">Preview</a>' : '')
        + '<a class="btn btn-xs btn-secondary" href="' + dl + '" download title="Download file">⬇</a>'
        + '<button type="button" class="btn btn-xs btn-secondary ws-copy-desk-btn"' + (staged ? ' data-source="staging"' : '') + ' data-rel="' + rp + '" title="Copy to Desktop\\LocalBot-Exports">🖥️</button>'
        + '</div>'
        + '</div>';
    }).join("");
  } catch (err) {
    list.innerHTML = '<div class="muted" style="padding:12px">Could not load files: ' + escHtml(err.message || err) + '</div>';
  }
}

function setFilesDrawerOpen(open) {
  const drawer = $("#files-drawer");
  if (open && window.innerWidth <= 600 && typeof setActivityOpen === "function") {
    setActivityOpen(false, false);
  }
  const btn = $("#btn-files-toggle");
  if (!drawer) return;
  drawer.classList.toggle("hidden", !open);
  if (btn) btn.setAttribute("aria-pressed", open ? "true" : "false");
  if (open) loadWorkspaceFiles();
}

document.addEventListener("DOMContentLoaded", () => {
  const btnToggle = $("#btn-files-toggle");
  const btnClose = $("#btn-files-close");
  const btnRefresh = $("#btn-files-refresh");
  if (btnToggle) {
    btnToggle.addEventListener("click", () => {
      const drawer = $("#files-drawer");
      setFilesDrawerOpen(drawer ? drawer.classList.contains("hidden") : false);
    });
  }
  if (btnClose) btnClose.addEventListener("click", () => setFilesDrawerOpen(false));
  if (btnRefresh) btnRefresh.addEventListener("click", () => loadWorkspaceFiles());

  document.addEventListener("click", async (e) => {
    const cbtn = e.target.closest(".ws-copy-desk-btn");
    if (!cbtn) return;
    const rel = cbtn.dataset.rel;
    if (!rel) return;
    try {
      const res = await api("/api/workspace/copy-desktop", {
        method: "POST",
        body: JSON.stringify({ rel_path: rel, source: cbtn.dataset.source || "" }),
      });
      toast(res.message || "Copied to Desktop\\LocalBot-Exports");
    } catch (err) {
      toast("Copy failed: " + (err.message || err));
    }
  });
});


// ================= v1.6.1 Thinking mode =================
const THINKING_KEY = "lbs_thinking_mode";
const THINKING_MODES = ["medium", "high", "xhigh"];

function normalizeThinkingMode(value) {
  const v = String(value || "").trim().toLowerCase().replace(/[_-]+/g, " ").replace(/\s+/g, " ");
  if (v === "extra high" || v === "extrahigh" || v === "xhigh") return "xhigh";
  return THINKING_MODES.includes(v) ? v : "medium";
}

function getThinkingMode() {
  const sel = $("#header-thinking-select");
  if (sel && sel.value) return normalizeThinkingMode(sel.value);
  try { return normalizeThinkingMode(localStorage.getItem(THINKING_KEY) || "medium"); } catch (_) { return "medium"; }
}

function setThinkingMode(mode, persist) {
  mode = normalizeThinkingMode(mode);
  const sel = $("#header-thinking-select");
  if (sel) sel.value = mode;
  try { localStorage.setItem(THINKING_KEY, mode); } catch (_) {}
  if (persist) {
    api("/api/thinking", { method: "POST", body: JSON.stringify({ mode }) }).catch(() => {});
  }
}

async function initThinkingMode() {
  let mode = "medium";
  try {
    const saved = safeStorageGet(THINKING_KEY);
    if (saved) mode = normalizeThinkingMode(saved);
  } catch (_) {}
  try {
    const res = await api("/api/thinking");
    if (res && res.mode) {
      const local = (() => { try { return localStorage.getItem(THINKING_KEY); } catch (_) { return null; } })();
      if (!local) mode = normalizeThinkingMode(res.mode);
    }
  } catch (_) {}
  setThinkingMode(mode, false);
  const sel = $("#header-thinking-select");
  if (sel) {
    sel.addEventListener("change", () => setThinkingMode(sel.value, true));
  }
}

document.addEventListener("DOMContentLoaded", () => { initThinkingMode(); });


// ---------------- v1.7.0 Live tok/s + $ Saved ticker ----------------
const usageState = { data: null };

function fmtUsd(v) {
  v = Number(v || 0);
  if (v > 0 && v < 0.01) return "$" + v.toFixed(4);
  return "$" + v.toFixed(2);
}

function fmtInt(v) { return Number(v || 0).toLocaleString("en-US"); }

function renderUsage(data) {
  if (!data) return;
  usageState.data = data;
  const last = data.last_tok_s;
  const saved = (data.all_time && data.all_time.saved_usd) || 0;
  const lbl = $("#usage-label");
  if (lbl) lbl.textContent = (last ? Number(last).toFixed(1) : "--") + " tok/s · Saved " + fmtUsd(saved);
  const set = (id, txt) => { const el = $(id); if (el) el.textContent = txt; };
  set("#usage-last", last ? Number(last).toFixed(1) + " tok/s" : "--");
  const ss = data.session || {}, at = data.all_time || {};
  set("#usage-session-tokens", fmtInt(ss.total_tokens));
  set("#usage-session-avg", Number(ss.avg_tok_s || 0).toFixed(1));
  set("#usage-session-saved", fmtUsd(ss.saved_usd));
  set("#usage-all-tokens", fmtInt(at.total_tokens));
  set("#usage-all-avg", Number(at.avg_tok_s || 0).toFixed(1));
  set("#usage-all-saved", fmtUsd(at.saved_usd));
  const cs = data.cloud_session || {}, ca = data.cloud_all_time || {};
  set("#usage-cloud-session", fmtInt(cs.total_tokens) + (cs.total_tokens ? (" (" + fmtInt(cs.input_tokens) + " in / " + fmtInt(cs.output_tokens) + " out)") : ""));
  set("#usage-cloud-all", fmtInt(ca.total_tokens) + (ca.total_tokens ? (" (" + fmtInt(ca.input_tokens) + " in / " + fmtInt(ca.output_tokens) + " out)") : ""));
  if (data.rates) set("#usage-rates", "Estimate vs $" + data.rates.input_usd_per_m + " / 1M input + $" + data.rates.output_usd_per_m + " / 1M output cloud rates.");
  const tipCopy = saved > 0
    ? ("You kept " + fmtUsd(saved) + " out of a cloud API bill. Cuddybots stays free, so if it saved you real money, toss an optional tip in the jar. Tips fund ongoing updates and new local AI tools.")
    : "Cuddybots stays free with no token fees. Tips fund ongoing updates and new local AI tools.";
  set("#usage-tip-text", tipCopy);
}

async function refreshUsage() {
  try { renderUsage(await api("/api/usage")); } catch (_) {}
}

function initUsageTicker() {
  const pill = $("#usage-pill");
  const pop = $("#usage-popover");
  if (!pill || !pop) return;
  // v1.9.0: on wide layouts the header wraps, so the pill can sit near the left edge of the
  // main area and the right-anchored popover would slide under the sidebar (clipped by
  // .main-area overflow). Shift it right just enough to stay fully visible.
  const placeUsagePopover = () => {
    if (pop.parentElement !== document.body) document.body.appendChild(pop);
    pop.style.position = "fixed";
    pop.style.right = "auto";
    pop.style.bottom = "auto";
    pop.style.margin = "0";
    if (pop.classList.contains("hidden")) return;
    const anchor = pill.getBoundingClientRect();
    const width = Math.min(300, window.innerWidth - 24);
    pop.style.width = width + "px";
    const left = Math.max(12, Math.min(anchor.right - width, window.innerWidth - width - 12));
    const below = window.innerHeight - anchor.bottom - 20;
    const above = anchor.top - 20;
    pop.style.maxHeight = "";
    const wanted = pop.scrollHeight + 2;
    let top;
    if (wanted <= below || below >= above) {
      top = anchor.bottom + 8;
      pop.style.maxHeight = Math.max(100, below) + "px";
    } else {
      const height = Math.min(wanted, Math.max(100, above));
      top = Math.max(12, anchor.top - height - 8);
      pop.style.maxHeight = Math.max(100, above) + "px";
    }
    pop.style.left = Math.round(left) + "px";
    pop.style.top = Math.round(top) + "px";
  };
  pill.onclick = (e) => {
    e.stopPropagation();
    const open = pop.classList.toggle("hidden") === false;
    pill.setAttribute("aria-expanded", open ? "true" : "false");
    if (open) { placeUsagePopover(); refreshUsage(); }
  };
  window.addEventListener("resize", () => { if (!pop.classList.contains("hidden")) placeUsagePopover(); });
  pop.onclick = (e) => e.stopPropagation();
  document.addEventListener("click", () => { pop.classList.add("hidden"); pill.setAttribute("aria-expanded", "false"); });
  const reset = $("#btn-usage-reset");
  if (reset) reset.onclick = async () => {
    try {
      renderUsage(await api("/api/usage/reset", { method: "POST", body: JSON.stringify({ scope: "all" }) }));
      toast("Speed and savings counters reset");
    } catch (e) { toast("Reset failed: " + e.message); }
  };
  refreshUsage();
}

// ---------------- v1.7.0 Benchmark My Rig ----------------
const benchState = { running: false, results: [], card: null };

function activeModelId() {
  const sel = $("#chat-model-select");
  return (sel && sel.value) || "local-llama";
}

function setBenchStep(id, text, cls) {
  const li = document.querySelector('#bench-steps li[data-step="' + id + '"] .bench-step-result');
  if (!li) return;
  li.textContent = text;
  li.className = "bench-step-result " + (cls || "muted");
}

function openBenchmark() {
  const m = getModel(activeModelId());
  $("#bench-model-name").textContent = m ? modelOptionLabel(m) : "Local model";
  $("#bench-backdrop").classList.remove("hidden");
}

function abortBenchmark() {
  benchState.canceled = true;
  if (benchState.abortController) {
    try { benchState.abortController.abort(); } catch (_) {}
  }
}

function closeBenchmark() {
  if (benchState.running) {
    abortBenchmark();
    toast("Benchmark canceled");
  }
  $("#bench-backdrop").classList.add("hidden");
}

function rigScore(card) {
  // Simple shareable score: generation speed weighted with responsiveness.
  const speed = Number(card.avg_tok_s || 0);
  const ttft = Math.max(1, Number(card.avg_ttft_ms || 1));
  return Math.round(speed * 100 + Math.min(2000, 100000 / ttft));
}

function drawRigCard(card) {
  const canvas = $("#rig-canvas");
  const ctx = canvas.getContext("2d");
  const W = canvas.width, H = canvas.height;
  const bg = ctx.createLinearGradient(0, 0, W, H);
  bg.addColorStop(0, "#0b1020");
  bg.addColorStop(1, "#151d36");
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, W, H);
  ctx.fillStyle = "#f5b942";
  ctx.fillRect(0, 0, W, 10);

  ctx.fillStyle = "#ffffff";
  ctx.font = "700 54px 'Segoe UI', Inter, Arial, sans-serif";
  ctx.fillText("Rig Score Card", 60, 100);
  ctx.fillStyle = "#9fb0d0";
  ctx.font = "400 26px 'Segoe UI', Inter, Arial, sans-serif";
  ctx.fillText("Benchmark My Rig · 3 prompts", 60, 142);

  // Score badge
  ctx.fillStyle = "#1f2a4a";
  ctx.beginPath();
  ctx.roundRect ? ctx.roundRect(W - 330, 50, 270, 120, 18) : ctx.rect(W - 330, 50, 270, 120);
  ctx.fill();
  ctx.fillStyle = "#9fb0d0";
  ctx.font = "600 22px 'Segoe UI', Inter, Arial, sans-serif";
  ctx.fillText("RIG SCORE", W - 300, 92);
  ctx.fillStyle = "#f5b942";
  ctx.font = "800 58px 'Segoe UI', Inter, Arial, sans-serif";
  ctx.fillText(String(card.score), W - 300, 152);

  const fit = (text, maxW) => {
    text = String(text || "N/A");
    if (ctx.measureText(text).width <= maxW) return text;
    while (text.length > 3 && ctx.measureText(text + "…").width > maxW) text = text.slice(0, -1);
    return text + "…";
  };
  ctx.font = "600 26px 'Segoe UI', Inter, Arial, sans-serif";
  ctx.fillStyle = "#dbe4f7";
  ctx.fillText("Model: " + fit(stripEndpointText(card.model_name), 640), 60, 200);
  ctx.fillText("GPU: " + fit(card.gpu_name || "N/A", 380), 740, 200);

  const tiles = [
    ["Avg tok/s", card.avg_tok_s.toFixed(1)],
    ["Peak tok/s", card.peak_tok_s.toFixed(1)],
    ["Avg TTFT", Math.round(card.avg_ttft_ms) + " ms"],
    ["Total tokens", fmtInt(card.total_tokens)],
    ["Peak GPU temp", card.peak_gpu_temp_c === null ? "N/A" : card.peak_gpu_temp_c + " °C"],
    ["Peak CPU temp", card.peak_cpu_temp_c === null ? "N/A" : card.peak_cpu_temp_c + " °C"],
    ["Peak VRAM", card.peak_vram_used_gb === null ? "N/A" : card.peak_vram_used_gb.toFixed(1) + "/" + (card.vram_total_gb ? card.vram_total_gb.toFixed(0) : "?") + " GB"],
    ["Prompts passed", card.passed + " / 3"],
  ];
  const tw = 260, th = 130, gx = 20, gy = 18;
  tiles.forEach((t, i) => {
    const col = i % 4, row = Math.floor(i / 4);
    const x = 60 + col * (tw + gx), y = 230 + row * (th + gy);
    ctx.fillStyle = "#18213d";
    ctx.beginPath();
    if (ctx.roundRect) ctx.roundRect(x, y, tw, th, 16); else ctx.rect(x, y, tw, th);
    ctx.fill();
    ctx.fillStyle = "#8fa1c7";
    ctx.font = "600 22px 'Segoe UI', Inter, Arial, sans-serif";
    ctx.fillText(t[0], x + 20, y + 42);
    ctx.fillStyle = "#ffffff";
    ctx.font = "800 40px 'Segoe UI', Inter, Arial, sans-serif";
    ctx.fillText(fit(t[1], tw - 36), x + 20, y + 100);
  });

  ctx.fillStyle = "#9fb0d0";
  const per = card.results.map((r) => r.label + ": " + (r.ok ? Number(r.tok_s).toFixed(1) + " tok/s, TTFT " + r.ttft_ms + " ms" : "failed")).join("   ·   ");
  // Shrink the per-prompt line until every label and stat fits without an ellipsis.
  let perSize = 22;
  ctx.font = "500 " + perSize + "px 'Segoe UI', Inter, Arial, sans-serif";
  while (perSize > 14 && ctx.measureText(per).width > W - 120) {
    perSize -= 1;
    ctx.font = "500 " + perSize + "px 'Segoe UI', Inter, Arial, sans-serif";
  }
  ctx.fillText(fit(per, W - 120), 60, 575);

  ctx.strokeStyle = "#2a365c";
  ctx.beginPath(); ctx.moveTo(60, 600); ctx.lineTo(W - 60, 600); ctx.stroke();
  ctx.fillStyle = "#f5b942";
  ctx.font = "700 26px 'Segoe UI', Inter, Arial, sans-serif";
  ctx.fillText("Cuddybots by Launch Tavern · cuddybots.com", 60, 640);
}

function rigStatsText(card) {
  const na = (v, suffix) => (v === null || v === undefined ? "N/A" : v + suffix);
  return [
    "Cuddybots by Launch Tavern - Rig Score Card",
    "Model: " + stripEndpointText(card.model_name),
    "GPU: " + (card.gpu_name || "N/A"),
    "Rig score: " + card.score,
    "Avg tok/s: " + card.avg_tok_s.toFixed(1),
    "Peak tok/s: " + card.peak_tok_s.toFixed(1),
    "Avg TTFT: " + Math.round(card.avg_ttft_ms) + " ms",
    "Total tokens: " + card.total_tokens,
    "Peak GPU temp: " + na(card.peak_gpu_temp_c, " C"),
    "Peak CPU temp: " + na(card.peak_cpu_temp_c, " C"),
    "Peak VRAM: " + (card.peak_vram_used_gb === null ? "N/A" : card.peak_vram_used_gb.toFixed(1) + " GB"),
  ].concat(card.results.map((r) => r.label + ": " + (r.ok ? Number(r.tok_s).toFixed(1) + " tok/s, TTFT " + r.ttft_ms + " ms, " + r.output_tokens + " tokens" : "failed (" + (r.error || "error") + ")")))
   .concat(["cuddybots.com"]).join("\n");
}

async function runBenchmark() {
  if (benchState.running) return;
  benchState.running = true;
  benchState.canceled = false;
  benchState.abortController = new AbortController();
  const runBtn = $("#bench-run");
  const cancelBtn = $("#bench-cancel");
  runBtn.disabled = true;
  runBtn.textContent = "Running…";
  if (cancelBtn) cancelBtn.classList.remove("hidden");
  $("#bench-error").classList.add("hidden");
  $("#rig-card").classList.add("hidden");
  $("#bench-actions").classList.add("hidden");
  const ids = ["quick_chat", "reasoning", "code"];
  ids.forEach((id) => setBenchStep(id, "Waiting", "muted"));
  const modelId = activeModelId();
  const results = [];
  try {
    for (const id of ids) {
      if (benchState.canceled) break;
      setBenchStep(id, "Running…", "");
      const r = await api("/api/benchmark/run", {
        method: "POST",
        body: JSON.stringify({ model_id: modelId, prompt_id: id }),
        signal: benchState.abortController.signal,
      });
      results.push(r);
      if (r.ok) setBenchStep(id, Number(r.tok_s).toFixed(1) + " tok/s · TTFT " + r.ttft_ms + " ms · " + r.output_tokens + " tokens", "ok");
      else setBenchStep(id, "Failed: " + (r.error || "unknown error"), "bad");
    }
    if (benchState.canceled) {
      $("#bench-error").textContent = "Benchmark canceled.";
      $("#bench-error").classList.remove("hidden");
      return;
    }
    const okRes = results.filter((r) => r.ok);
    if (!okRes.length) {
      $("#bench-error").textContent = "Benchmark failed: " + ((results[0] && results[0].error) || "the model did not respond") + ". Start your local model server and try again.";
      $("#bench-error").classList.remove("hidden");
      return;
    }
    const maxOf = (key) => {
      const vals = results.map((r) => r.hardware && r.hardware[key]).filter((v) => v !== null && v !== undefined);
      return vals.length ? Math.max.apply(null, vals) : null;
    };
    const hwWithGpu = results.find((r) => r.hardware && r.hardware.gpu_name);
    const totalOut = results.reduce((a, r) => a + (r.output_tokens || 0), 0);
    const totalSecs = results.reduce((a, r) => a + (r.gen_seconds || 0), 0);
    const card = {
      model_name: (results.find((r) => r.model_name) || {}).model_name || "Local model",
      gpu_name: hwWithGpu ? hwWithGpu.hardware.gpu_name : null,
      avg_tok_s: totalSecs > 0 ? totalOut / totalSecs : 0,
      peak_tok_s: Math.max.apply(null, okRes.map((r) => Number(r.peak_tok_s || 0))),
      avg_ttft_ms: okRes.reduce((a, r) => a + Number(r.ttft_ms || 0), 0) / okRes.length,
      total_tokens: results.reduce((a, r) => a + (r.output_tokens || 0) + (r.input_tokens || 0), 0),
      peak_gpu_temp_c: maxOf("gpu_temp_c"),
      peak_cpu_temp_c: maxOf("cpu_temp_c"),
      peak_vram_used_gb: maxOf("vram_used_gb"),
      vram_total_gb: hwWithGpu ? hwWithGpu.hardware.vram_total_gb : null,
      passed: okRes.length,
      results: results,
    };
    card.score = rigScore(card);
    benchState.card = card;
    benchState.results = results;
    drawRigCard(card);
    $("#rig-card").classList.remove("hidden");
    $("#bench-actions").classList.remove("hidden");
    refreshUsage();
  } catch (e) {
    if (benchState.canceled || (e && e.name === "AbortError")) {
      $("#bench-error").textContent = "Benchmark canceled.";
      $("#bench-error").classList.remove("hidden");
    } else {
      $("#bench-error").textContent = "Benchmark error: " + e.message;
      $("#bench-error").classList.remove("hidden");
    }
  } finally {
    benchState.running = false;
    benchState.abortController = null;
    runBtn.disabled = false;
    runBtn.textContent = "▶ Run Again";
    if (cancelBtn) cancelBtn.classList.add("hidden");
  }
}

function downloadRigPng() {
  const canvas = $("#rig-canvas");
  if (!benchState.card) return;
  canvas.toBlob((blob) => {
    if (!blob) { toast("Could not create PNG"); return; }
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "cuddybots-rig-score.png";
    document.body.appendChild(a);
    a.click();
    setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
  }, "image/png");
}

async function copyRigStats() {
  if (!benchState.card) return;
  const text = rigStatsText(benchState.card);
  try { await navigator.clipboard.writeText(text); toast("Stats copied"); }
  catch (_) {
    const ta = document.createElement("textarea");
    ta.value = text; document.body.appendChild(ta); ta.select();
    document.execCommand("copy"); ta.remove(); toast("Stats copied");
  }
}

function initBenchmark() {
  const b = $("#btn-benchmark");
  if (!b) return;
  b.onclick = openBenchmark;
  $("#bench-close").onclick = closeBenchmark;
  $("#bench-backdrop").addEventListener("click", (e) => { if (e.target.id === "bench-backdrop") closeBenchmark(); });
  $("#bench-run").onclick = runBenchmark;
  const benchCancelBtn = $("#bench-cancel");
  if (benchCancelBtn) benchCancelBtn.onclick = () => { abortBenchmark(); toast("Benchmark canceled"); };
  $("#bench-download").onclick = downloadRigPng;
  $("#bench-copy").onclick = copyRigStats;
}

document.addEventListener("DOMContentLoaded", () => { initUsageTicker(); initBenchmark(); });


// ---------------- v1.8.0 Store, MCP Connector Manager & One-Click Browser Setup ----------------
const storeState = {
  cat: "all",
  query: "",
  catalog: null,
  browser: null,
  browserTestResult: null,
};

async function loadBrowserStatus() {
  try {
    const res = await api("/api/browser/status");
    storeState.browser = res.browser;
    renderBrowserCards();
  } catch (_) {}
}

function browserCardHtml(b) {
  if (!b) return '<div class="browser-setup-card"><span class="muted">Checking browser status...</span></div>';
  const pillCls = !b.enabled ? "badge-runtime" : (b.ready ? "badge-runtime badge-connected" : "badge-runtime badge-error");
  const pillTxt = !b.enabled ? "Paused" : (b.ready ? ("Ready: " + b.engine) : "Needs Setup");
  const testOut = storeState.browserTestResult
    ? '<div class="browser-test-out">' + escHtml(storeState.browserTestResult) + '</div>'
    : "";
  return (
    '<div class="browser-setup-card">' +
      '<div class="browser-setup-top">' +
        '<div>' +
          '<div class="store-card-title">Local Browser Engine (Playwright Chromium / Chrome / Edge)</div>' +
          '<div class="mcp-row-meta">' + escHtml(b.message || "") + '</div>' +
        '</div>' +
        '<span class="' + pillCls + '">' + escHtml(pillTxt) + '</span>' +
      '</div>' +
      '<div class="browser-setup-controls">' +
        '<label class="toggle-wrap"><input type="checkbox" class="js-browser-enabled" ' + (b.enabled ? "checked" : "") + ' /><span>Enable Browser Tools for Bots</span></label>' +
        '<label class="toolbar-label browser-mode-label"><span>Mode:</span>' +
          '<select class="select-input js-browser-mode" aria-label="Browser mode">' +
            '<option value="headless"' + (b.mode === "headless" ? " selected" : "") + '>Headless</option>' +
            '<option value="visible"' + (b.mode === "visible" ? " selected" : "") + '>Visible Browser</option>' +
          '</select>' +
        '</label>' +
        '<button type="button" class="btn btn-sm btn-primary js-browser-install">⬇ Install / Repair Browser</button>' +
        '<button type="button" class="btn btn-sm btn-secondary js-browser-test">⚡ Test Browser</button>' +
      '</div>' +
      '<div class="mcp-row-meta">Safety note: Bots browse public pages read-only in a temporary incognito session with no saved logins or cookies.</div>' +
      testOut +
    '</div>'
  );
}

function renderBrowserCards() {
  const htmlStr = browserCardHtml(storeState.browser);
  const el1 = $("#store-browser-card");
  const el2 = $("#settings-browser-card");
  if (el1) el1.innerHTML = htmlStr;
  if (el2) el2.innerHTML = htmlStr;
  [el1, el2].forEach((container) => {
    if (!container) return;
    const en = container.querySelector(".js-browser-enabled");
    const md = container.querySelector(".js-browser-mode");
    const inst = container.querySelector(".js-browser-install");
    const tst = container.querySelector(".js-browser-test");
    if (en) en.onchange = async () => {
      const r = await api("/api/browser/settings", { method: "POST", body: JSON.stringify({ enabled: en.checked }) });
      storeState.browser = r.browser;
      renderBrowserCards();
      toast(en.checked ? "Browser tools enabled" : "Browser tools paused");
    };
    if (md) md.onchange = async () => {
      const r = await api("/api/browser/settings", { method: "POST", body: JSON.stringify({ mode: md.value }) });
      storeState.browser = r.browser;
      renderBrowserCards();
      toast("Browser mode: " + md.value);
    };
    if (inst) inst.onclick = async () => {
      inst.disabled = true;
      inst.textContent = "Installing Chromium...";
      try {
        const r = await api("/api/browser/install", { method: "POST", body: "{}" });
        storeState.browser = r.browser || r.status;
        storeState.browserTestResult = r.message || "Browser installed.";
        toast(r.ok ? "Browser installed and ready" : "Browser install had an issue");
      } catch (err) {
        storeState.browserTestResult = "Install error: " + err.message;
        toast("Browser install failed: " + err.message);
      }
      renderBrowserCards();
    };
    if (tst) tst.onclick = async () => {
      tst.disabled = true;
      tst.textContent = "Testing...";
      try {
        const r = await api("/api/browser/test", { method: "POST", body: "{}" });
        if (r.browser) storeState.browser = r.browser;
        if (r.ok) {
          storeState.browserTestResult = "Live Browser Test PASSED (" + r.engine + ", " + r.elapsed_ms + " ms, extracted " + r.chars + " chars): " + (r.excerpt || "").slice(0, 140);
          toast("Browser test passed!");
        } else {
          storeState.browserTestResult = "Browser test failed: " + (r.error || "Unknown error");
          toast("Browser test failed");
        }
      } catch (err) {
        storeState.browserTestResult = "Browser test error: " + err.message;
        toast("Browser test error");
      }
      renderBrowserCards();
    };
  });
}

async function loadStore() {
  try {
    const res = await api("/api/store/catalog");
    storeState.catalog = res;
    storeState.browser = res.browser;
    renderBrowserCards();
    renderStore();
  } catch (err) {
    toast("Could not load Store: " + err.message);
  }
}

function _matchesStoreQuery(parts) {
  const q = (storeState.query || "").trim().toLowerCase();
  if (!q) return true;
  return parts.join(" ").toLowerCase().includes(q);
}

function renderStore() {
  const catData = storeState.catalog;
  if (!catData) return;
  const cat = storeState.cat || "all";

  const instWrap = $("#store-installed-mcp-wrap");
  const instList = $("#store-installed-mcp-list");
  const instServers = catData.installed_mcp_servers || [];
  if (instWrap && instList) {
    const showInst = instServers.length > 0 && (cat === "all" || cat === "mcp");
    instWrap.classList.toggle("hidden", !showInst);
    if (showInst) {
      $("#store-installed-mcp-count").textContent = instServers.length + " installed";
      instList.innerHTML = instServers.map((srv) => {
        const stCls = srv.status === "connected" ? "badge-runtime badge-connected" : (srv.status === "error" ? "badge-runtime badge-error" : "badge-runtime");
        const stTxt = srv.status === "connected" ? ("Connected (" + srv.tool_count + " tools)") : (srv.status === "error" ? "Error" : "Not tested yet");
        const targetTxt = srv.transport === "http" ? ("HTTP: " + srv.url) : ("stdio: " + srv.command + " " + (srv.args || []).join(" "));
        const toolsHtml = (srv.tools || []).length
          ? '<div class="mcp-row-tools">' + srv.tools.slice(0, 12).map((t) => '<span class="mcp-tool-chip" title="' + escHtml(t.description || "") + '">mcp__' + escHtml(srv.slug) + '__' + escHtml(t.name) + '</span>').join("") + (srv.tools.length > 12 ? '<span class="muted">+' + (srv.tools.length - 12) + ' more</span>' : "") + '</div>'
          : "";
        const errHtml = srv.last_error ? '<div class="mcp-row-meta" style="color:var(--danger)">' + escHtml(srv.last_error) + '</div>' : "";
        return (
          '<div class="mcp-row" data-mcp-row="' + escHtml(srv.id) + '">' +
            '<div class="mcp-row-top">' +
              '<div><strong>🔌 ' + escHtml(srv.name) + '</strong> <span class="badge-runtime">' + escHtml(srv.transport) + '</span></div>' +
              '<span class="' + stCls + '">' + escHtml(stTxt) + '</span>' +
            '</div>' +
            '<div class="mcp-row-meta"><code>' + escHtml(targetTxt) + '</code></div>' +
            errHtml + toolsHtml +
            '<div class="mcp-row-actions">' +
              '<button type="button" class="btn btn-xs btn-primary" data-mcp-test="' + escHtml(srv.id) + '">⚡ Test &amp; Discover Tools</button>' +
              '<button type="button" class="btn btn-xs btn-secondary" data-mcp-edit="' + escHtml(srv.id) + '">Configure</button>' +
              '<label class="toggle-wrap"><input type="checkbox" data-mcp-toggle-enabled="' + escHtml(srv.id) + '" ' + (srv.enabled ? "checked" : "") + ' /><span>Enabled</span></label>' +
              '<label class="toggle-wrap"><input type="checkbox" data-mcp-toggle-auto="' + escHtml(srv.id) + '" ' + (srv.auto_approve_reads ? "checked" : "") + ' /><span>Auto-approve reads</span></label>' +
              '<button type="button" class="btn btn-xs btn-danger" data-mcp-del="' + escHtml(srv.id) + '">Uninstall</button>' +
            '</div>' +
          '</div>'
        );
      }).join("");
    }
  }

  const bWrap = $("#store-browser-wrap");
  if (bWrap) {
    const showBrowser = (cat === "all" || cat === "browser") && _matchesStoreQuery(["browser", "playwright", "chromium", "web", "headless"]);
    bWrap.classList.toggle("hidden", !showBrowser);
  }

  const sections = [];

  if (cat === "all" || cat === "mcp") {
    const items = (catData.mcp_connectors || []).filter((c) => _matchesStoreQuery([c.name, c.description, c.runtime, c.slug]));
    if (items.length) {
      sections.push(
        '<div class="store-section">' +
          '<div class="store-section-head"><h3>🔌 Curated MCP Connectors</h3><span class="muted">Official open-source Model Context Protocol servers</span></div>' +
          '<div class="store-grid">' +
            items.map((c) => {
              const isCustom = c.transport === "custom";
              const stBadge = c.installed
                ? (c.server && c.server.status === "connected"
                    ? '<span class="badge-runtime badge-connected">Connected (' + c.server.tool_count + ')</span>'
                    : '<span class="badge-runtime badge-installed">Installed</span>')
                : "";
              const actionBtn = isCustom
                ? '<button type="button" class="btn btn-xs btn-primary" data-store-open-custom="1">Add Custom MCP</button><button type="button" class="btn btn-xs btn-secondary" data-store-open-json="1">Paste JSON</button>'
                : (c.installed
                    ? '<button type="button" class="btn btn-xs btn-primary" data-mcp-test="' + escHtml(c.server.id) + '">⚡ Test</button><button type="button" class="btn btn-xs btn-secondary" data-store-config-mcp="' + escHtml(c.id) + '">Configure</button><button type="button" class="btn btn-xs btn-danger" data-mcp-del="' + escHtml(c.server.id) + '">Uninstall</button>'
                    : '<button type="button" class="btn btn-xs btn-primary" data-store-install-mcp="' + escHtml(c.id) + '">Install</button>');
              return (
                '<div class="store-card">' +
                  '<div class="store-card-top">' +
                    '<div class="store-card-title-wrap"><span class="store-card-icon">' + escHtml(c.icon) + '</span><span class="store-card-title">' + escHtml(c.name) + '</span></div>' +
                    '<span class="badge-runtime">' + escHtml(c.runtime) + '</span>' +
                  '</div>' +
                  '<div class="store-card-desc">' + escHtml(c.description) + '</div>' +
                  '<div class="store-card-badges">' + stBadge + '</div>' +
                  '<div class="store-card-actions">' + actionBtn + '</div>' +
                '</div>'
              );
            }).join("") +
          '</div>' +
        '</div>'
      );
    }
  }

  if (cat === "all" || cat === "bots") {
    const bots = (catData.starter_bots || []).filter((b) => _matchesStoreQuery([b.name, b.role, b.description]));
    if (bots.length) {
      sections.push(
        '<div class="store-section">' +
          '<div class="store-section-head"><h3>🤖 Starter Bot Templates</h3><span class="muted">One-click specialists added straight to your team</span></div>' +
          '<div class="store-grid">' +
            bots.map((b) => (
              '<div class="store-card">' +
                '<div class="store-card-top">' +
                  '<div class="store-card-title-wrap"><span class="store-card-icon">' + escHtml(b.emoji) + '</span><span class="store-card-title">' + escHtml(b.name) + '</span></div>' +
                  (b.installed ? '<span class="badge-runtime badge-installed">In Team</span>' : '<span class="badge-runtime">Starter Bot</span>') +
                '</div>' +
                '<div class="mcp-row-meta">' + escHtml(b.role) + '</div>' +
                '<div class="store-card-desc">' + escHtml(b.description) + '</div>' +
                '<div class="store-card-actions">' +
                  (b.installed
                    ? '<button type="button" class="btn btn-xs btn-secondary" data-store-open-bot="' + escHtml(b.id) + '">Open Chat</button><button type="button" class="btn btn-xs btn-danger" data-store-uninstall-bot="' + escHtml(b.id) + '">Remove</button>'
                    : '<button type="button" class="btn btn-xs btn-primary" data-store-install-bot="' + escHtml(b.id) + '">+ Add Bot to Team</button>') +
                '</div>' +
              '</div>'
            )).join("") +
          '</div>' +
        '</div>'
      );
    }
  }

  if (cat === "all" || cat === "skills") {
    const skills = (catData.skills || []).filter((sk) => _matchesStoreQuery([sk.title, sk.description, sk.category]));
    if (skills.length) {
      sections.push(
        '<div class="store-section">' +
          '<div class="store-section-head"><h3>📚 Skills &amp; Workflow Packs</h3><span class="muted">Added to your Knowledge library so every bot can follow them</span></div>' +
          '<div class="store-grid">' +
            skills.map((sk) => (
              '<div class="store-card">' +
                '<div class="store-card-top">' +
                  '<div class="store-card-title-wrap"><span class="store-card-icon">' + escHtml(sk.icon) + '</span><span class="store-card-title">' + escHtml(sk.title) + '</span></div>' +
                  (sk.installed ? '<span class="badge-runtime badge-installed">Installed</span>' : '<span class="badge-runtime">Skill Pack</span>') +
                '</div>' +
                '<div class="store-card-desc">' + escHtml(sk.description) + '</div>' +
                '<div class="store-card-actions">' +
                  (sk.installed
                    ? '<button type="button" class="btn btn-xs btn-danger" data-store-uninstall-skill="' + escHtml(sk.id) + '">Remove Skill</button>'
                    : '<button type="button" class="btn btn-xs btn-primary" data-store-install-skill="' + escHtml(sk.id) + '">+ Install Skill</button>') +
                '</div>' +
              '</div>'
            )).join("") +
          '</div>' +
        '</div>'
      );
    }
  }

  const secEl = $("#store-catalog-sections");
  if (secEl) {
    secEl.innerHTML = sections.length ? sections.join("") : '<div class="muted" style="padding:18px 0">No matching Store items found.</div>';
  }
}

function openCuratedMcpModal(connector) {
  const fields = connector.fields || [];
  const fieldsHtml = fields.map((f) => (
    '<div class="form-group">' +
      '<label>' + escHtml(f.label) + (f.required ? " *" : "") + '</label>' +
      '<input type="' + escHtml(f.type || "text") + '" class="text-input" id="cmcp-f-' + escHtml(f.key) + '" placeholder="' + escHtml(f.placeholder || "") + '" ' + (f.required ? "required" : "") + ' />' +
    '</div>'
  )).join("");

  openModal("Install MCP: " + connector.name,
    '<form id="curated-mcp-form">' +
      '<p class="muted">' + escHtml(connector.description) + (connector.runtime ? ' (Runtime: ' + escHtml(connector.runtime) + ')' : '') + '</p>' +
      fieldsHtml +
      '<div class="form-group"><label class="toggle-wrap"><input type="checkbox" id="cmcp-auto" checked /><span>Auto-approve read-only tools</span></label></div>' +
      '<div class="card-footer"><span></span><button type="submit" class="btn btn-primary">Save &amp; Install</button></div>' +
    '</form>'
  );
  $("#curated-mcp-form").onsubmit = async (ev) => {
    ev.preventDefault();
    const env = {};
    const args = (connector.args_template || []).slice();
    for (const f of fields) {
      const val = ($("#cmcp-f-" + f.key) && $("#cmcp-f-" + f.key).value || "").trim();
      if (f.target === "env") {
        env[f.key] = val;
      } else if (f.target === "arg") {
        for (let i = 0; i < args.length; i++) {
          args[i] = args[i].replace("{" + f.key + "}", val);
        }
      }
    }
    await api("/api/mcp/servers", {
      method: "POST",
      body: JSON.stringify({
        name: connector.name,
        slug: connector.slug,
        transport: connector.transport || "stdio",
        command: connector.command,
        args,
        env,
        enabled: true,
        auto_approve_reads: $("#cmcp-auto").checked,
      }),
    });
    closeModal();
    toast("Installed MCP: " + connector.name);
    await loadStore();
  };
}

function openCustomMcpModal(srv = null) {
  const isEdit = !!srv;
  const transport = srv ? srv.transport : "stdio";
  openModal(isEdit ? ("Configure MCP: " + srv.name) : "Add Custom MCP Server",
    '<form id="custom-mcp-form">' +
      '<div class="form-group"><label>Server Name</label><input class="text-input" id="mcp-name" required value="' + escHtml(srv ? srv.name : "") + '" placeholder="e.g. Local Files or Company API" /></div>' +
      '<div class="form-group"><label>Transport</label><select class="select-input" id="mcp-transport"><option value="stdio"' + (transport === "stdio" ? " selected" : "") + '>stdio (Local Command)</option><option value="http"' + (transport === "http" ? " selected" : "") + '>HTTP / Streamable SSE URL</option></select></div>' +
      '<div id="mcp-stdio-fields">' +
        '<div class="form-group"><label>Command</label><input class="text-input" id="mcp-cmd" value="' + escHtml(srv ? srv.command : "npx") + '" placeholder="npx, uvx, python3, node..." /></div>' +
        '<div class="form-group"><label>Arguments (one per line)</label><textarea class="text-input" id="mcp-args" rows="3" placeholder="-y&#10;@modelcontextprotocol/server-memory">' + escHtml(srv ? (srv.args || []).join("\n") : "") + '</textarea></div>' +
        '<div class="form-group"><label>Environment Variables (KEY=VALUE, one per line; stored locally &amp; masked)</label><textarea class="text-input" id="mcp-env" rows="2" placeholder="' + ((srv && srv.env_masked && Object.keys(srv.env_masked).length) ? "Saved (leave blank to keep)" : "API_KEY=your_token") + '"></textarea></div>' +
      '</div>' +
      '<div id="mcp-http-fields">' +
        '<div class="form-group"><label>Server URL</label><input class="text-input" id="mcp-url" value="' + escHtml(srv ? srv.url : "") + '" placeholder="https://example.com/mcp" /></div>' +
        '<div class="form-group"><label>HTTP Headers (Key: Value, one per line)</label><textarea class="text-input" id="mcp-headers" rows="2" placeholder="' + ((srv && srv.headers_masked && Object.keys(srv.headers_masked).length) ? "Saved (leave blank to keep)" : "Authorization: Bearer ...") + '"></textarea></div>' +
      '</div>' +
      '<div class="form-group"><label class="toggle-wrap"><input type="checkbox" id="mcp-auto" ' + (!srv || srv.auto_approve_reads ? "checked" : "") + ' /><span>Auto-approve read-only tools</span></label></div>' +
      '<div class="card-footer"><span></span><button type="submit" class="btn btn-primary">' + (isEdit ? "Save Changes" : "Add MCP Server") + '</button></div>' +
    '</form>'
  );
  const toggleFields = () => {
    const isHttp = $("#mcp-transport").value === "http";
    $("#mcp-stdio-fields").classList.toggle("hidden", isHttp);
    $("#mcp-http-fields").classList.toggle("hidden", !isHttp);
  };
  $("#mcp-transport").onchange = toggleFields;
  toggleFields();

  $("#custom-mcp-form").onsubmit = async (ev) => {
    ev.preventDefault();
    const t = $("#mcp-transport").value;
    const args = ($("#mcp-args").value || "").split(/\r?\n/).map((x) => x.trim()).filter(Boolean);
    const env = {};
    ($("#mcp-env").value || "").split(/\r?\n/).forEach((line) => {
      const idx = line.indexOf("=");
      if (idx > 0) env[line.slice(0, idx).trim()] = line.slice(idx + 1).trim();
    });
    const headers = {};
    ($("#mcp-headers").value || "").split(/\r?\n/).forEach((line) => {
      const idx = line.indexOf(":");
      if (idx > 0) headers[line.slice(0, idx).trim()] = line.slice(idx + 1).trim();
    });
    const payload = {
      name: $("#mcp-name").value.trim(),
      transport: t,
      command: $("#mcp-cmd").value.trim(),
      args,
      url: $("#mcp-url").value.trim(),
      env,
      headers,
      enabled: true,
      auto_approve_reads: $("#mcp-auto").checked,
    };
    if (isEdit) await api("/api/mcp/servers/" + srv.id, { method: "PUT", body: JSON.stringify(payload) });
    else await api("/api/mcp/servers", { method: "POST", body: JSON.stringify(payload) });
    closeModal();
    toast(isEdit ? "MCP server updated" : "MCP server added");
    await loadStore();
  };
}

function openMcpJsonImportModal() {
  const sample = JSON.stringify({
    mcpServers: {
      memory: { command: "npx", args: ["-y", "@modelcontextprotocol/server-memory"] }
    }
  }, null, 2);
  openModal("Paste MCP JSON (Cursor / Claude Desktop Format)",
    '<form id="mcp-json-form">' +
      '<p class="muted">Paste any standard <code>mcpServers</code> JSON block (stdio command/args or HTTP url).</p>' +
      '<div class="form-group"><textarea class="text-input" id="mcp-json-input" rows="10" required placeholder="Paste MCP JSON here"></textarea></div>' +
      '<div class="card-footer"><span></span><button type="submit" class="btn btn-primary">Import MCP Servers</button></div>' +
    '</form>'
  );
  $("#mcp-json-form").onsubmit = async (ev) => {
    ev.preventDefault();
    try {
      const r = await api("/api/mcp/import", { method: "POST", body: JSON.stringify({ json_text: $("#mcp-json-input").value }) });
      closeModal();
      toast("Imported " + (r.count || 0) + " MCP server(s)");
      await loadStore();
    } catch (err) {
      toast("Import error: " + err.message);
    }
  };
}

function initStorePanel() {
  const pasteBtn = $("#btn-mcp-paste-json");
  const customBtn = $("#btn-mcp-add-custom");
  const searchEl = $("#store-search");
  if (pasteBtn) pasteBtn.onclick = openMcpJsonImportModal;
  if (customBtn) customBtn.onclick = () => openCustomMcpModal(null);
  if (searchEl) searchEl.oninput = () => { storeState.query = searchEl.value; renderStore(); };
  document.querySelectorAll(".store-filter-btn").forEach((b) => {
    b.onclick = () => {
      storeState.cat = b.dataset.storeCat || "all";
      document.querySelectorAll(".store-filter-btn").forEach((x) => x.classList.toggle("active", x === b));
      renderStore();
    };
  });

  const panel = $("#panel-store");
  if (!panel) return;
  panel.addEventListener("click", async (e) => {
    const t = e.target;
    const openCustom = t.closest("[data-store-open-custom]");
    if (openCustom) { openCustomMcpModal(null); return; }
    const openJson = t.closest("[data-store-open-json]");
    if (openJson) { openMcpJsonImportModal(); return; }

    const instMcp = t.closest("[data-store-install-mcp], [data-store-config-mcp]");
    if (instMcp) {
      const cid = instMcp.dataset.storeInstallMcp || instMcp.dataset.storeConfigMcp;
      const c = (storeState.catalog && storeState.catalog.mcp_connectors || []).find((x) => x.id === cid);
      if (c) openCuratedMcpModal(c);
      return;
    }

    const editMcp = t.closest("[data-mcp-edit]");
    if (editMcp) {
      const srv = (storeState.catalog && storeState.catalog.installed_mcp_servers || []).find((x) => x.id === editMcp.dataset.mcpEdit);
      if (srv) openCustomMcpModal(srv);
      return;
    }

    const testMcp = t.closest("[data-mcp-test]");
    if (testMcp) {
      const sid = testMcp.dataset.mcpTest;
      const orig = testMcp.textContent;
      testMcp.disabled = true;
      testMcp.textContent = "Testing...";
      try {
        const r = await api("/api/mcp/servers/" + sid + "/test", { method: "POST", body: "{}" });
        if (r.ok) toast("Connected! Discovered " + (r.tools || []).length + " tool(s)");
        else toast("MCP error: " + (r.error || "Connection failed"));
      } catch (err) {
        toast("MCP test failed: " + err.message);
      }
      testMcp.disabled = false;
      testMcp.textContent = orig;
      await loadStore();
      return;
    }

    const delMcp = t.closest("[data-mcp-del]");
    if (delMcp) {
      await api("/api/mcp/servers/" + delMcp.dataset.mcpDel, { method: "DELETE" });
      toast("MCP server uninstalled");
      await loadStore();
      return;
    }

    const instBot = t.closest("[data-store-install-bot]");
    if (instBot) {
      await api("/api/store/install-bot", { method: "POST", body: JSON.stringify({ id: instBot.dataset.storeInstallBot }) });
      toast("Starter bot added to your team");
      await loadBotsAndModels();
      await loadStore();
      return;
    }

    const uninstBot = t.closest("[data-store-uninstall-bot]");
    if (uninstBot) {
      await api("/api/store/uninstall-bot/" + uninstBot.dataset.storeUninstallBot, { method: "DELETE" });
      toast("Bot removed from team");
      await loadBotsAndModels();
      await loadStore();
      return;
    }

    const openBot = t.closest("[data-store-open-bot]");
    if (openBot) {
      state.activeBotId = openBot.dataset.storeOpenBot;
      renderBots();
      await loadChatsForBot(state.activeBotId);
      switchTab("chat");
      return;
    }

    const instSkill = t.closest("[data-store-install-skill]");
    if (instSkill) {
      await api("/api/store/install-skill", { method: "POST", body: JSON.stringify({ id: instSkill.dataset.storeInstallSkill }) });
      toast("Skill installed to Knowledge library");
      await loadStore();
      return;
    }

    const uninstSkill = t.closest("[data-store-uninstall-skill]");
    if (uninstSkill) {
      await api("/api/store/uninstall-skill/" + uninstSkill.dataset.storeUninstallSkill, { method: "DELETE" });
      toast("Skill removed");
      await loadStore();
      return;
    }
  });

  panel.addEventListener("change", async (e) => {
    const t = e.target;
    if (t.dataset && t.dataset.mcpToggleEnabled) {
      await api("/api/mcp/servers/" + t.dataset.mcpToggleEnabled, { method: "PUT", body: JSON.stringify({ enabled: t.checked }) });
      toast(t.checked ? "MCP server enabled" : "MCP server disabled");
      await loadStore();
    } else if (t.dataset && t.dataset.mcpToggleAuto) {
      await api("/api/mcp/servers/" + t.dataset.mcpToggleAuto, { method: "PUT", body: JSON.stringify({ auto_approve_reads: t.checked }) });
      toast(t.checked ? "Auto-approve reads ON" : "All calls require approval");
      await loadStore();
    }
  });
}

document.addEventListener("DOMContentLoaded", () => { initStorePanel(); });


// ---------------- v1.8.0 Local Knowledge Base ----------------
function kbHighlight(text, query) {
  const raw = String(text || "");
  const terms = Array.from(new Set(
    String(query || "").split(/[^\p{L}\p{N}_]+/u).filter((t) => t.length > 1)
  )).sort((a, b) => b.length - a.length).slice(0, 12);
  if (!terms.length) return escHtml(raw);
  const escaped = terms.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  let re;
  try {
    re = new RegExp("(" + escaped.join("|") + ")", "gi");
  } catch (_) {
    return escHtml(raw);
  }
  let out = "";
  let last = 0;
  let m;
  while ((m = re.exec(raw)) !== null) {
    if (m.index > last) out += escHtml(raw.slice(last, m.index));
    out += "<mark>" + escHtml(m[0]) + "</mark>";
    last = m.index + m[0].length;
    if (m[0].length === 0) re.lastIndex++;
  }
  if (last < raw.length) out += escHtml(raw.slice(last));
  return out;
}

async function loadKbDocs() {
  const list = $("#kbdocs-list");
  if (!list) return;
  try {
    const d = await api("/api/kb/documents");
    const stats = $("#kbdocs-stats");
    if (stats) stats.textContent = (d.total_documents || 0) + " documents · " + (d.total_pages || 0) + " pages · " + (d.total_chunks || 0) + " chunks · " + (d.fts5 ? "FTS5 full-text search ready" : "FTS5 unavailable, using fallback search") + (d.pypdf ? "" : " · optional: pip install pypdf for complex PDFs");
    const emb = $("#kbdocs-embeddings");
    if (emb) emb.checked = !!d.embeddings_enabled;
    const docs = d.documents || [];
    if (!docs.length) { list.innerHTML = '<div class="muted">No documents indexed yet. Drop files above or index a folder.</div>'; return; }
    list.innerHTML = docs.map((doc) => '<div class="kbdocs-item">' +
      '<span class="kbdocs-name">' + escHtml(doc.filename) + '</span>' +
      '<span class="pill kbdocs-type">' + escHtml(String(doc.file_type || "").toUpperCase()) + '</span>' +
      '<span class="muted">' + (doc.page_count || 0) + (doc.page_count === 1 ? " page" : " pages") + '</span>' +
      '<span class="muted">' + (doc.chunk_count || 0) + (doc.chunk_count === 1 ? " chunk" : " chunks") + '</span>' +
      '<button type="button" class="btn btn-xs btn-danger" data-kbdoc-remove="' + escHtml(doc.id) + '">Remove</button>' +
      '</div>').join("");
  } catch (e) {
    list.innerHTML = '<div class="muted">Could not load documents: ' + escHtml(e.message) + '</div>';
  }
}

function kbSetStatus(text) { const el = $("#kbdocs-status"); if (el) el.textContent = text || ""; }

async function kbUploadFiles(fileList) {
  const files = Array.from(fileList || []);
  if (!files.length) return;
  kbSetStatus("Indexing " + files.length + (files.length === 1 ? " file..." : " files..."));
  const fd = new FormData();
  for (const f of files) fd.append("files", f, f.name);
  try {
    const res = await fetch("/api/kb/upload", { method: "POST", body: fd });
    const d = await res.json().catch(() => ({}));
    if (res.status === 401 && d.auth_required && typeof showMobileAuthModal === "function") { showMobileAuthModal(); kbSetStatus("Authentication required."); return; }
    if (!res.ok) { kbSetStatus("Upload failed: " + (d.error || ("HTTP " + res.status))); return; }
    const failed = (d.results || []).filter((r) => !r.ok);
    kbSetStatus("Indexed " + (d.indexed || 0) + " of " + files.length + "." + (failed.length ? " " + failed.map((r) => r.filename + ": " + r.error).join(" | ") : ""));
  } catch (e) {
    kbSetStatus("Upload failed: " + e.message);
  }
  await loadKbDocs();
}

async function kbIndexFolder() {
  const inp = $("#kbdocs-folder-input");
  const folder = (inp && inp.value || "").trim();
  if (!folder) { kbSetStatus("Enter a folder path first."); return; }
  kbSetStatus("Indexing folder...");
  try {
    const d = await api("/api/kb/index-folder", { method: "POST", body: JSON.stringify({ path: folder }) });
    const folderErrors = (d.errors || []).filter((r) => r && r.error);
    kbSetStatus("Indexed " + (d.indexed || 0) + " files from the folder" + (d.failed ? ", " + d.failed + " could not be read" : "") + "." + (folderErrors.length ? " " + folderErrors.map((r) => (r.filename ? r.filename + ": " : "") + r.error).join(" | ") : ""));
  } catch (e) {
    kbSetStatus("Folder index failed: " + e.message);
  }
  await loadKbDocs();
}

async function kbSearch() {
  const q = ($("#kbdocs-search-input") && $("#kbdocs-search-input").value || "").trim();
  const box = $("#kbdocs-results");
  if (!box) return;
  if (!q) { box.innerHTML = ""; return; }
  box.innerHTML = '<div class="muted">Searching...</div>';
  try {
    const d = await api("/api/kb/search", { method: "POST", body: JSON.stringify({ query: q, limit: 8 }) });
    const rs = d.results || [];
    if (!rs.length) { box.innerHTML = '<div class="muted">No matching passages found.</div>'; return; }
    box.innerHTML = rs.map((r) => '<div class="kbdocs-result">' +
      '<div class="kbdocs-cite">' + kbHighlight(r.filename, q) + ' <span class="pill">p. ' + escHtml(String(r.page_num)) + '</span> <span class="muted">score ' + escHtml(String(r.score)) + '</span></div>' +
      '<div class="kbdocs-snippet">' + kbHighlight(r.snippet, q) + '</div></div>').join("");
  } catch (e) {
    box.innerHTML = '<div class="muted">Search failed: ' + escHtml(e.message) + '</div>';
  }
}

function initKbDocs() {
  const drop = $("#kbdocs-drop");
  if (!drop) return;
  const input = $("#kbdocs-file-input");
  input.addEventListener("change", () => { kbUploadFiles(input.files); input.value = ""; });
  ["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("dragover"); }));
  ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("dragover"); }));
  drop.addEventListener("drop", (e) => { if (e.dataTransfer && e.dataTransfer.files) kbUploadFiles(e.dataTransfer.files); });
  $("#kbdocs-folder-btn").onclick = kbIndexFolder;
  $("#kbdocs-folder-input").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); kbIndexFolder(); } });
  $("#kbdocs-search-btn").onclick = kbSearch;
  $("#kbdocs-search-input").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); kbSearch(); } });
  $("#kbdocs-embeddings").onchange = async (e) => {
    try { await api("/api/kb/settings", { method: "POST", body: JSON.stringify({ embeddings_enabled: e.target.checked }) }); toast(e.target.checked ? "Local embeddings boost ON" : "Local embeddings boost OFF"); } catch (err) { toast(err.message); }
  };
  $("#kbdocs-list").addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-kbdoc-remove]");
    if (!btn) return;
    try { await api("/api/kb/documents/" + btn.dataset.kbdocRemove, { method: "DELETE" }); kbSetStatus("Removed document."); } catch (err) { kbSetStatus(err.message); }
    await loadKbDocs();
  });
  $$(".subtab-btn").forEach((b) => { if (b.dataset.subtab === "kbdocs") b.addEventListener("click", loadKbDocs); });
  $$(".nav-btn").forEach((b) => { if (b.dataset.tab === "knowledge") b.addEventListener("click", loadKbDocs); });
}

document.addEventListener("DOMContentLoaded", () => { initKbDocs(); });


// ---------------- v1.9.0 Live VRAM Gauge + "What Fits My GPU?" Auto Model Recommender ----------------
const gpuRecState = {
  data: null,
  engine: "ollama",
  selectedVram: null,
};

function updateVramPill(hw) {
  const pill = $("#vram-pill");
  const fill = $("#vram-bar-fill");
  const lbl = $("#vram-label");
  if (!pill || !fill || !lbl) return;
  const g = (hw && hw.gpu) || {};
  const r = (hw && hw.ram) || {};
  let pct = 0;
  let txt = "";
  if (g.available && g.vram_total_gb) {
    const used = g.vram_used_gb !== null && g.vram_used_gb !== undefined ? g.vram_used_gb : 0;
    pct = g.vram_pct !== null && g.vram_pct !== undefined
      ? Math.min(100, Math.max(0, g.vram_pct))
      : Math.min(100, Math.round((used / g.vram_total_gb) * 100));
    txt = "VRAM " + used + "/" + g.vram_total_gb + " GB";
    if (g.power_w !== null && g.power_w !== undefined) {
      txt += " · " + Math.round(g.power_w) + "W";
    }
  } else if (r.ram_total_gb) {
    const used = r.ram_used_gb !== null && r.ram_used_gb !== undefined ? r.ram_used_gb : 0;
    pct = r.ram_pct !== null && r.ram_pct !== undefined
      ? Math.min(100, Math.max(0, r.ram_pct))
      : Math.min(100, Math.round((used / r.ram_total_gb) * 100));
    txt = "RAM " + used + "/" + r.ram_total_gb + " GB";
  } else {
    txt = "VRAM N/A";
  }
  lbl.textContent = txt;
  fill.style.width = pct + "%";
  fill.classList.remove("warn", "hot");
  if (pct >= 90) fill.classList.add("hot");
  else if (pct >= 75) fill.classList.add("warn");

  const bSub = $("#gpu-rec-banner-sub");
  if (bSub) {
    if (g.available && g.vram_total_gb) {
      bSub.textContent = "Detected " + (g.short_name || g.name || "GPU") + " (" + g.vram_total_gb + " GB VRAM" + (r.ram_total_gb ? (", " + r.ram_total_gb + " GB RAM") : "") + "). See the top 3 fast models for your rig.";
    } else if (r.ram_total_gb) {
      bSub.textContent = "Detected CPU-only rig with " + r.ram_total_gb + " GB RAM. See the top 3 fast compact models for your machine.";
    }
  }
}

async function copyTextReliable(text) {
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch (_) {}
  try {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    document.body.removeChild(ta);
    return true;
  } catch (_) {
    return false;
  }
}

function renderGpuRecModal() {
  const d = gpuRecState.data;
  if (!d) return;
  const det = d.detected || {};
  const eff = d.effective || {};
  const tier = d.tier || {};

  const chips = [];
  chips.push('<span class="gpu-rec-chip">🖥️ ' + escHtml(det.gpu_available ? (det.gpu_name || "GPU") : "CPU-only") + "</span>");
  if (det.vram_total_gb) {
    const vUsed = det.vram_used_gb !== null && det.vram_used_gb !== undefined ? (det.vram_used_gb + "/") : "";
    chips.push('<span class="gpu-rec-chip">💾 VRAM: ' + escHtml(vUsed + det.vram_total_gb + " GB") + "</span>");
  }
  if (det.ram_total_gb) {
    chips.push('<span class="gpu-rec-chip">🧠 RAM: ' + escHtml(String(det.ram_total_gb) + " GB") + "</span>");
  }
  if (det.power_w !== null && det.power_w !== undefined) {
    chips.push('<span class="gpu-rec-chip">⚡ Live Draw: ' + escHtml(String(det.power_w) + " W") + "</span>");
  }
  if (eff.simulated) {
    chips.push('<span class="gpu-rec-chip" style="border-color:var(--accent);color:var(--accent)">Simulating: ' + escHtml(tier.label || "") + "</span>");
  }
  const detEl = $("#gpu-rec-detected");
  if (detEl) detEl.innerHTML = chips.join("");

  const tiersEl = $("#gpu-rec-tiers");
  if (tiersEl) {
    tiersEl.innerHTML = (d.tiers || []).map((t) => {
      const active = t.id === tier.id ? " active" : "";
      return '<button type="button" class="gpu-tier-pill' + active + '" data-vram-tier="' + escHtml(String(t.sample_vram_gb)) + '" data-tier-id="' + escHtml(t.id) + '">' + escHtml(t.short_label || t.label) + "</button>";
    }).join("");
  }

  const sumEl = $("#gpu-rec-tier-summary");
  if (sumEl) {
    sumEl.textContent = (tier.label || "") + ": " + (tier.summary || "");
  }

  $$("#gpu-rec-engines [data-engine]").forEach((b) => {
    b.classList.toggle("active", b.dataset.engine === gpuRecState.engine);
  });

  const modelsEl = $("#gpu-rec-models");
  if (modelsEl) {
    modelsEl.innerHTML = (d.models || []).map((m, idx) => {
      const cmd = (m.commands && m.commands[gpuRecState.engine]) || "";
      return (
        '<div class="gpu-rec-model-card">' +
          '<div class="gpu-rec-model-head">' +
            '<div class="gpu-rec-model-name">' + (idx + 1) + ". " + escHtml(m.name) + "</div>" +
            '<span class="gpu-rec-quant">' + escHtml(m.quant) + "</span>" +
          "</div>" +
          '<div class="gpu-rec-meta">' +
            "<span>Est. VRAM: <strong>" + escHtml(String(m.vram_gb)) + " GB</strong></span>" +
            "<span>· " + escHtml(m.speed_note) + "</span>" +
          "</div>" +
          '<div class="gpu-rec-best">Best for: ' + escHtml(m.best_for) + "</div>" +
          '<div class="gpu-rec-cmd-box">' + escHtml(cmd) + "</div>" +
          '<button type="button" class="btn btn-xs btn-secondary gpu-rec-copy-btn" data-copy-cmd="' + escHtml(cmd) + '">📋 Copy Command</button>' +
        "</div>"
      );
    }).join("");
  }

  const compatEl = $("#gpu-rec-compat");
  if (compatEl && d.compatibility_note) {
    compatEl.textContent = d.compatibility_note;
  }
}

async function loadGpuRecommendations(vramOverride) {
  const qs = (vramOverride !== null && vramOverride !== undefined && vramOverride !== "")
    ? ("?vram_gb=" + encodeURIComponent(String(vramOverride)))
    : "";
  gpuRecState.selectedVram = vramOverride !== undefined ? vramOverride : null;
  const data = await api("/api/hardware/recommendations" + qs);
  gpuRecState.data = data;
  renderGpuRecModal();
}

async function openGpuRecModal() {
  const bd = $("#gpu-rec-backdrop");
  if (!bd) return;
  bd.classList.remove("hidden");
  try {
    await loadGpuRecommendations(null);
  } catch (e) {
    toast("Could not load GPU recommendations: " + e.message);
  }
}

function closeGpuRecModal() {
  const bd = $("#gpu-rec-backdrop");
  if (bd) bd.classList.add("hidden");
}

function initGpuRecommender() {
  const btnTop = $("#btn-gpu-rec");
  const btnSettings = $("#btn-settings-gpu-rec");
  const vramPill = $("#vram-pill");
  const closeBtn = $("#gpu-rec-close");
  const bd = $("#gpu-rec-backdrop");

  if (btnTop) btnTop.onclick = openGpuRecModal;
  if (btnSettings) btnSettings.onclick = openGpuRecModal;
  if (vramPill) vramPill.onclick = openGpuRecModal;
  if (closeBtn) closeBtn.onclick = closeGpuRecModal;
  if (bd) bd.onclick = (e) => { if (e.target.id === "gpu-rec-backdrop") closeGpuRecModal(); };

  const tiersEl = $("#gpu-rec-tiers");
  if (tiersEl) {
    tiersEl.addEventListener("click", async (e) => {
      const btn = e.target.closest("[data-vram-tier]");
      if (!btn) return;
      try {
        await loadGpuRecommendations(btn.dataset.vramTier);
      } catch (err) {
        toast("Tier switch failed: " + err.message);
      }
    });
  }

  const enginesEl = $("#gpu-rec-engines");
  if (enginesEl) {
    enginesEl.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-engine]");
      if (!btn) return;
      gpuRecState.engine = btn.dataset.engine;
      renderGpuRecModal();
    });
  }

  const modelsEl = $("#gpu-rec-models");
  if (modelsEl) {
    modelsEl.addEventListener("click", async (e) => {
      const btn = e.target.closest("[data-copy-cmd]");
      if (!btn) return;
      const cmd = btn.getAttribute("data-copy-cmd") || "";
      await copyTextReliable(cmd);
      const origTxt = btn.textContent;
      btn.textContent = "✓ Copied!";
      btn.classList.add("copied");
      setTimeout(() => {
        btn.textContent = origTxt;
        btn.classList.remove("copied");
      }, 1800);
    });
  }

  // First-launch dismissible banner
  const banner = $("#gpu-rec-banner");
  const openBannerBtn = $("#btn-gpu-rec-banner-open");
  const dismissBannerBtn = $("#btn-gpu-rec-banner-dismiss");
  if (banner) {
    let dismissed = false;
    try { dismissed = localStorage.getItem("lbs_gpu_rec_dismissed_v190") === "1"; } catch (_) {}
    if (!dismissed) banner.classList.remove("hidden");
  }
  if (openBannerBtn) openBannerBtn.onclick = openGpuRecModal;
  if (dismissBannerBtn) {
    dismissBannerBtn.onclick = () => {
      if (banner) banner.classList.add("hidden");
      try { localStorage.setItem("lbs_gpu_rec_dismissed_v190", "1"); } catch (_) {}
    };
  }
}

// ---------------- v1.9.0 Side-by-Side Model Arena + Power Cost Share Card ----------------
const ARENA_PRESETS = {
  reasoning: "A warehouse has 3 boxes. One has apples, one has oranges, and one has both. Every label is wrong. You can pull one fruit from one box without looking inside. Which box do you pick from and how do you fix all three labels? Keep it crisp.",
  coding: "Write a clean Python function parse_duration(text) that converts strings like '1h 30m', '45m', or '2h 5m 10s' into total seconds. Include brief edge-case handling.",
  writing: "Write a tight 4-sentence launch announcement for a free local AI workspace that runs offline with zero token fees. Keep it natural and concrete.",
};

const arenaState = {
  running: false,
  lastResult: null,
};

function populateArenaModelSelects() {
  const selA = $("#arena-model-a");
  const selB = $("#arena-model-b");
  if (!selA || !selB) return;
  const prevA = selA.value;
  const prevB = selB.value;
  const opts = (state.models || []).map((m) =>
    '<option value="' + escHtml(m.id) + '">' + escHtml(modelOptionLabel(m)) + "</option>"
  ).join("");
  selA.innerHTML = opts;
  selB.innerHTML = opts;
  if (prevA && state.models.some((m) => m.id === prevA)) selA.value = prevA;
  if (prevB && state.models.some((m) => m.id === prevB)) {
    selB.value = prevB;
  } else if (state.models.length > 1) {
    selB.value = state.models[1].id;
  }
}

function fmtTinyUsd(v) {
  const n = Number(v || 0);
  if (!isFinite(n) || n <= 0) return "$0.0000";
  if (n < 0.01) return "$" + n.toFixed(4);
  return "$" + n.toFixed(2);
}

function renderArenaSlot(slotKey, slot, winners) {
  const nameEl = $("#arena-name-" + slotKey);
  const winEl = $("#arena-winners-" + slotKey);
  const metEl = $("#arena-metrics-" + slotKey);
  const resEl = $("#arena-response-" + slotKey);
  if (!nameEl || !winEl || !metEl || !resEl) return;

  nameEl.textContent = (slot && slot.model_name) ? slot.model_name : "Model " + slotKey.toUpperCase();
  const badges = [];
  if (slot && slot.ok) {
    if (winners && winners.fastest === slotKey) badges.push('<span class="arena-win-badge">⚡ Fastest</span>');
    if (winners && winners.lowest_cost === slotKey) badges.push('<span class="arena-win-badge cost">💰 Lowest Cost</span>');
  }
  winEl.innerHTML = badges.join("");

  const tempVal = slot && slot.peak_gpu_temp_c !== null && slot.peak_gpu_temp_c !== undefined
    ? (slot.peak_gpu_temp_c + "°C")
    : (slot && slot.peak_cpu_temp_c !== null && slot.peak_cpu_temp_c !== undefined ? (slot.peak_cpu_temp_c + "°C CPU") : "N/A");
  const wattsVal = slot && slot.avg_watts !== null && slot.avg_watts !== undefined
    ? (slot.avg_watts + "W" + (slot.peak_watts ? (" (pk " + slot.peak_watts + "W)") : ""))
    : "N/A";
  const costVal = slot && slot.is_local
    ? (slot.power_measured ? fmtTinyUsd(slot.power_cost_usd) : "$0.0000 (est)")
    : fmtTinyUsd(slot ? slot.cloud_cost_usd : 0);

  const metrics = [
    ["Speed (tok/s)", slot && slot.ok ? (Number(slot.tok_s || 0).toFixed(1) + " tok/s") : "--"],
    ["TTFT", slot && slot.ok ? (slot.ttft_ms + " ms") : "--"],
    ["Tokens", slot && slot.ok ? String(slot.output_tokens || 0) : "--"],
    ["Peak Temp (°C)", slot && slot.ok ? tempVal : "--"],
    ["Live Draw (W)", slot && slot.ok ? wattsVal : "--"],
    ["Power Cost", slot && slot.ok ? costVal : "--"],
    ["Saved vs Cloud", slot && slot.ok ? fmtTinyUsd(slot.saved_vs_cloud_usd) : "--"],
  ];
  metEl.innerHTML = metrics.map(([k, v]) =>
    '<div class="arena-metric"><span>' + escHtml(k) + "</span><strong>" + escHtml(v) + "</strong></div>"
  ).join("");

  resEl.classList.remove("muted", "arena-error");
  if (!slot || !slot.ok) {
    resEl.classList.add("arena-error");
    resEl.textContent = (slot && slot.error) ? ("Error: " + slot.error) : "Model did not return a response.";
  } else {
    resEl.textContent = slot.response || "(empty response)";
  }
}

function drawArenaCard(result) {
  const canvas = $("#arena-canvas");
  if (!canvas || !result) return;
  const ctx = canvas.getContext("2d");
  const W = 1200, H = 675;
  canvas.width = W;
  canvas.height = H;

  // Background gradient
  const grad = ctx.createLinearGradient(0, 0, W, H);
  grad.addColorStop(0, "#0b1020");
  grad.addColorStop(1, "#141d34");
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, W, H);

  // Subtle top accent bar
  const bar = ctx.createLinearGradient(0, 0, W, 0);
  bar.addColorStop(0, "#4f8cff");
  bar.addColorStop(1, "#10b981");
  ctx.fillStyle = bar;
  ctx.fillRect(0, 0, W, 7);

  // Header
  ctx.fillStyle = "#4f8cff";
  ctx.font = "800 18px system-ui, -apple-system, Segoe UI, sans-serif";
  ctx.fillText("LOCAL MODEL ARENA", 48, 56);

  ctx.fillStyle = "#f8fafc";
  ctx.font = "700 32px system-ui, -apple-system, Segoe UI, sans-serif";
  ctx.fillText("Head-to-head on local hardware", 48, 96);

  // Hardware pill (strictly sanitized: GPU name + VRAM/RAM only, never IP/port/username/path)
  const hw = result.hardware || {};
  const hwParts = [hw.gpu_name || "CPU-only"];
  if (hw.vram_total_gb) hwParts.push(hw.vram_total_gb + " GB VRAM");
  if (hw.ram_total_gb) hwParts.push(hw.ram_total_gb + " GB RAM");
  const hwText = hwParts.join("  |  ");
  ctx.fillStyle = "#94a3b8";
  ctx.font = "600 15px system-ui, -apple-system, Segoe UI, sans-serif";
  ctx.fillText(hwText.slice(0, 88), 48, 126);

  // Prompt summary box
  const promptShort = String(result.prompt || "").replace(/\s+/g, " ").trim();
  const promptLine = "Prompt: " + (promptShort.length > 105 ? promptShort.slice(0, 102) + "..." : promptShort);
  ctx.fillStyle = "rgba(255,255,255,0.05)";
  ctx.strokeStyle = "rgba(148,163,184,0.22)";
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.roundRect(48, 146, W - 96, 46, 10);
  ctx.fill();
  ctx.stroke();
  ctx.fillStyle = "#e2e8f0";
  ctx.font = "500 15px system-ui, -apple-system, Segoe UI, sans-serif";
  ctx.fillText(promptLine, 64, 174);

  // Two side-by-side slot cards
  const slots = [
    { key: "a", label: "MODEL A", data: result.model_a || {}, x: 48 },
    { key: "b", label: "MODEL B", data: result.model_b || {}, x: 616 },
  ];
  const cardW = 536, cardH = 382, cardY = 212;
  const winners = result.winners || {};

  for (const s of slots) {
    const d = s.data;
    ctx.fillStyle = "rgba(15, 23, 42, 0.82)";
    ctx.strokeStyle = winners.fastest === s.key ? "#4f8cff" : "rgba(148,163,184,0.25)";
    ctx.lineWidth = winners.fastest === s.key ? 2 : 1;
    ctx.beginPath();
    ctx.roundRect(s.x, cardY, cardW, cardH, 14);
    ctx.fill();
    ctx.stroke();

    ctx.fillStyle = "#4f8cff";
    ctx.font = "800 13px system-ui, -apple-system, Segoe UI, sans-serif";
    ctx.fillText(s.label + (d.is_local ? " (LOCAL)" : " (CLOUD)"), s.x + 22, cardY + 32);

    if (d.ok && winners.fastest === s.key) {
      ctx.fillStyle = "rgba(16, 185, 129, 0.2)";
      ctx.beginPath();
      ctx.roundRect(s.x + cardW - 118, cardY + 14, 96, 26, 999);
      ctx.fill();
      ctx.fillStyle = "#4ade80";
      ctx.font = "700 12px system-ui, -apple-system, Segoe UI, sans-serif";
      ctx.fillText("FASTEST", s.x + cardW - 96, cardY + 31);
    }

    ctx.fillStyle = "#f8fafc";
    ctx.font = "700 22px system-ui, -apple-system, Segoe UI, sans-serif";
    const mName = String(d.model_name || "Model").slice(0, 34);
    ctx.fillText(mName, s.x + 22, cardY + 66);

    const tempStr = d.peak_gpu_temp_c !== null && d.peak_gpu_temp_c !== undefined
      ? (d.peak_gpu_temp_c + "°C")
      : (d.peak_cpu_temp_c !== null && d.peak_cpu_temp_c !== undefined ? (d.peak_cpu_temp_c + "°C") : "N/A");
    const wattsStr = d.avg_watts !== null && d.avg_watts !== undefined ? (d.avg_watts + " W") : "N/A";
    const powerVsCloud = d.ok
      ? (fmtTinyUsd(d.is_local ? d.power_cost_usd : d.cloud_cost_usd) + " vs " + fmtTinyUsd(d.cloud_cost_usd))
      : "Offline";

    const rows = [
      ["Speed (tok/s)", d.ok ? (Number(d.tok_s || 0).toFixed(1) + " tok/s  (TTFT " + d.ttft_ms + " ms)") : "Offline / Error"],
      ["Peak Temp (°C)", d.ok ? tempStr : "--"],
      ["Live Draw (W)", d.ok ? wattsStr : "--"],
      ["Power Cost vs Cloud", powerVsCloud],
    ];

    let ry = cardY + 98;
    for (const [label, val] of rows) {
      ctx.fillStyle = "rgba(255,255,255,0.04)";
      ctx.beginPath();
      ctx.roundRect(s.x + 20, ry, cardW - 40, 52, 8);
      ctx.fill();

      ctx.fillStyle = "#94a3b8";
      ctx.font = "600 12px system-ui, -apple-system, Segoe UI, sans-serif";
      ctx.fillText(label, s.x + 34, ry + 20);

      ctx.fillStyle = "#f8fafc";
      ctx.font = "700 17px system-ui, -apple-system, Segoe UI, sans-serif";
      ctx.fillText(val, s.x + 34, ry + 42);
      ry += 62;
    }

    // Bottom saved callout inside slot
    ctx.fillStyle = d.ok && d.is_local ? "#4ade80" : "#94a3b8";
    ctx.font = "700 14px system-ui, -apple-system, Segoe UI, sans-serif";
    const savedTxt = d.ok
      ? (d.is_local ? ("Saved vs Cloud: " + fmtTinyUsd(d.saved_vs_cloud_usd) + "  |  " + d.output_tokens + " tokens") : ("Cloud API run  |  " + d.output_tokens + " tokens"))
      : String(d.error || "Slot offline").slice(0, 58);
    ctx.fillText(savedTxt, s.x + 22, cardY + cardH - 18);
  }

  // Footer brand line (exact approved string)
  ctx.fillStyle = "#94a3b8";
  ctx.font = "600 15px system-ui, -apple-system, Segoe UI, sans-serif";
  ctx.fillText("Cuddybots by Launch Tavern | Free at cuddybots.com", 48, H - 28);

  ctx.fillStyle = "#64748b";
  ctx.font = "600 14px system-ui, -apple-system, Segoe UI, sans-serif";
  ctx.textAlign = "right";
  ctx.fillText("v2.1.4  |  Rate $" + Number(result.electricity_rate_kwh || 0.16).toFixed(2) + "/kWh", W - 48, H - 28);
  ctx.textAlign = "left";
}

function downloadArenaPng() {
  if (!arenaState.lastResult) {
    toast("Run an Arena comparison first.");
    return;
  }
  drawArenaCard(arenaState.lastResult);
  const wrap = $("#arena-card-preview-wrap");
  if (wrap) wrap.classList.remove("hidden");
  const canvas = $("#arena-canvas");
  if (!canvas) return;
  const a = document.createElement("a");
  a.download = "cuddybots-arena-card.png";
  a.href = canvas.toDataURL("image/png");
  a.click();
  toast("Downloaded cuddybots-arena-card.png");
}

async function runArenaComparison() {
  if (arenaState.running) return;
  const prompt = ($("#arena-prompt") && $("#arena-prompt").value || "").trim();
  const modelA = $("#arena-model-a") ? $("#arena-model-a").value : "";
  const modelB = $("#arena-model-b") ? $("#arena-model-b").value : "";
  const rate = parseFloat($("#arena-rate-kwh") ? $("#arena-rate-kwh").value : "0.16");
  if (modelA && modelB && modelA === modelB) {
    if (state.models.length < 2) {
      toast("Only 1 model is installed. Add or start a second model in Settings to compare two different models.");
    } else {
      toast("Model A and Model B are the same model. Pick two different models for a real comparison.");
    }
    return;
  }
  if (!prompt) {
    toast("Enter a prompt to run in the Arena.");
    return;
  }
  arenaState.running = true;
  const runBtn = $("#arena-run-btn");
  const statusEl = $("#arena-status-text");
  if (runBtn) { runBtn.disabled = true; runBtn.textContent = "⏳ Running Arena..."; }
  if (statusEl) statusEl.textContent = "Running both models and sampling live GPU watts and temperature...";
  $("#arena-response-a").textContent = "Generating response...";
  $("#arena-response-b").textContent = "Generating response...";
  $("#arena-response-a").classList.remove("arena-error");
  $("#arena-response-b").classList.remove("arena-error");

  try {
    const res = await api("/api/arena/run", {
      method: "POST",
      body: JSON.stringify({
        prompt,
        model_a: modelA,
        model_b: modelB,
        electricity_rate_kwh: isFinite(rate) ? rate : 0.16,
      }),
    });
    arenaState.lastResult = res;
    renderArenaSlot("a", res.model_a, res.winners);
    renderArenaSlot("b", res.model_b, res.winners);
    drawArenaCard(res);
    const wrap = $("#arena-card-preview-wrap");
    if (wrap) wrap.classList.remove("hidden");
    const expBtn = $("#arena-export-btn");
    if (expBtn) expBtn.disabled = false;
    if (statusEl) {
      statusEl.textContent = "Arena complete (" + (res.execution_mode || "parallel") + "). Click Export Arena Card (PNG) to save.";
    }
    refreshUsage();
  } catch (e) {
    if (statusEl) statusEl.textContent = "Arena failed: " + e.message;
    toast("Arena error: " + e.message);
  } finally {
    arenaState.running = false;
    if (runBtn) { runBtn.disabled = false; runBtn.textContent = "⚔️ Run Arena"; }
  }
}

function initArena() {
  const runBtn = $("#arena-run-btn");
  if (!runBtn) return;
  runBtn.onclick = runArenaComparison;
  const expBtn = $("#arena-export-btn");
  if (expBtn) expBtn.onclick = downloadArenaPng;
  const dlBtn = $("#arena-download-png");
  if (dlBtn) dlBtn.onclick = downloadArenaPng;

  $$("[data-arena-preset]").forEach((btn) => {
    btn.onclick = () => {
      const p = ARENA_PRESETS[btn.dataset.arenaPreset];
      if (p && $("#arena-prompt")) {
        $("#arena-prompt").value = p;
        $("#arena-prompt").focus();
      }
    };
  });
  populateArenaModelSelects();
}

document.addEventListener("DOMContentLoaded", () => {
  initGpuRecommender();
  initArena();
});


// ---------------- v2.0.0 Mobile Control PWA, Ollama Model Downloader, Export JSON & Slash Commands ----------------

const SLASH_COMMANDS = [
  {
    cmd: "/new",
    desc: "Start a fresh chat with this bot",
    template: "/new",
  },
  {
    cmd: "/summarize",
    desc: "Structured summary with key takeaways and action items",
    template: "Summarize the following clearly with:\n1. Executive Summary (2-3 sentences)\n2. Key Takeaways (bullets)\n3. Action Items & Owners\n\nContent:\n",
  },
  {
    cmd: "/code",
    desc: "Clean implementation with explanation and edge-case checks",
    template: "Write clean, production-ready code for the task below. Include a brief explanation, error handling, and edge-case tests.\n\nTask:\n",
  },
  {
    cmd: "/compare",
    desc: "Side-by-side comparison table with pros, cons, and pick",
    template: "Create a structured side-by-side comparison table with pros, cons, pricing/effort, and a clear recommendation.\n\nOptions to compare:\n",
  },
  {
    cmd: "/audit",
    desc: "Technical, security, and quality audit with prioritized fixes",
    template: "Run a thorough audit of the item below. List issues by severity (Critical, High, Medium, Low) with exact, actionable fixes.\n\nTarget to audit:\n",
  },
  {
    cmd: "/seo",
    desc: "SEO & AEO content brief with keywords, H2 outline, and FAQs",
    template: "Create a writer-ready SEO & AEO content brief including: primary & secondary keywords, search intent, H2/H3 outline, direct-answer intro, and 4 FAQ questions.\n\nTopic:\n",
  },
];

window.__slashPopoverOpen = false;
let slashSelectedIdx = 0;
let slashFiltered = [];

function initSlashCommands() {
  const input = $("#chat-input");
  const pop = $("#slash-cmd-popover");
  if (!input || !pop) return;

  function closePopover() {
    window.__slashPopoverOpen = false;
    pop.classList.add("hidden");
    pop.innerHTML = "";
    slashFiltered = [];
    slashSelectedIdx = 0;
  }

  window.__closeSlashPopover = closePopover;

  function applySlashItem(item) {
    if (!item) return;
    if (item.cmd === "/new") {
      input.value = "";
      closePopover();
      $("#btn-new-chat").click();
      return;
    }
    input.value = item.template;
    closePopover();
    input.focus();
    input.setSelectionRange(input.value.length, input.value.length);
  }

  function renderPopover(query) {
    const q = query.toLowerCase();
    slashFiltered = SLASH_COMMANDS.filter((c) => c.cmd.startsWith(q));
    if (!slashFiltered.length) {
      closePopover();
      return;
    }
    if (slashSelectedIdx >= slashFiltered.length) slashSelectedIdx = 0;
    window.__slashPopoverOpen = true;
    pop.classList.remove("hidden");
    pop.innerHTML = slashFiltered
      .map(
        (c, idx) =>
          '<button type="button" class="slash-cmd-item' +
          (idx === slashSelectedIdx ? " active" : "") +
          '" role="option" data-slash-idx="' +
          idx +
          '"><span class="slash-cmd-name">' +
          escHtml(c.cmd) +
          '</span><span class="slash-cmd-desc">' +
          escHtml(c.desc) +
          "</span></button>"
      )
      .join("");
  }

  input.addEventListener("input", () => {
    const val = input.value;
    if (val.startsWith("/") && !val.includes("\n") && !val.includes(" ")) {
      renderPopover(val);
    } else if (window.__slashPopoverOpen) {
      closePopover();
    }
  });

  input.addEventListener("keydown", (e) => {
    if (!window.__slashPopoverOpen || !slashFiltered.length) return;
    if (e.key === "ArrowDown") {
      e.preventDefault();
      slashSelectedIdx = (slashSelectedIdx + 1) % slashFiltered.length;
      renderPopover(input.value);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      slashSelectedIdx = (slashSelectedIdx - 1 + slashFiltered.length) % slashFiltered.length;
      renderPopover(input.value);
    } else if (e.key === "Enter" || e.key === "Tab") {
      e.preventDefault();
      e.stopPropagation();
      applySlashItem(slashFiltered[slashSelectedIdx]);
    } else if (e.key === "Escape") {
      e.preventDefault();
      closePopover();
    }
  });

  pop.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-slash-idx]");
    if (!btn) return;
    const idx = parseInt(btn.dataset.slashIdx, 10);
    if (!isNaN(idx) && slashFiltered[idx]) {
      applySlashItem(slashFiltered[idx]);
    }
  });

  document.addEventListener("click", (e) => {
    if (window.__slashPopoverOpen && !pop.contains(e.target) && e.target !== input) {
      closePopover();
    }
  });
}

// Export Chat as JSON
async function exportChatJson() {
  if (!state.activeChatId) {
    toast("Open a chat to export first.");
    return;
  }
  try {
    const res = await fetch("/api/chats/" + encodeURIComponent(state.activeChatId) + "/export?format=json");
    if (res.status === 401) {
      const d = await res.json().catch(() => ({}));
      if (d.auth_required && typeof showMobileAuthModal === "function") { showMobileAuthModal(); return; }
    }
    if (!res.ok) throw new Error("Export failed (HTTP " + res.status + ")");
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "cuddybots-chat-" + state.activeChatId + ".json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    toast("Exported chat as JSON");
  } catch (e) {
    toast("Export JSON failed: " + e.message);
  }
}

// ---------------- Mobile Control PWA + QR Pairing + Remote HITL Banner ----------------

function showMobileAuthModal() {
  const bd = $("#mobile-auth-backdrop");
  if (bd) bd.classList.remove("hidden");
}

function hideMobileAuthModal() {
  const bd = $("#mobile-auth-backdrop");
  if (bd) bd.classList.add("hidden");
}

async function initMobileAuthFlow() {
  // Register safe network-first Service Worker for PWA installability
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }

  // Handle QR pairing token in URL (?pair=...)
  const params = new URLSearchParams(window.location.search);
  const pairTok = (params.get("pair") || "").trim();
  if (pairTok) {
    try {
      const cleanUrl = window.location.pathname + (window.location.hash || "");
      window.history.replaceState({}, document.title, cleanUrl);
    } catch (_) {}
    try {
      const r = await fetch("/api/mobile/pair", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token: pairTok }),
      });
      const data = await r.json().catch(() => ({}));
      if (r.ok && data.ok) {
        hideMobileAuthModal();
        toast("Phone paired successfully!");
        window.location.reload();
        return;
      } else {
        showMobileAuthModal();
        const errEl = $("#mobile-pair-error");
        if (errEl) {
          errEl.textContent = data.error || "QR code expired. Enter the 6-digit PIN instead.";
          errEl.classList.remove("hidden");
        }
      }
    } catch (_) {}
  }

  // Check remote auth status
  try {
    const r = await fetch("/api/mobile/auth-status");
    const st = await r.json().catch(() => ({}));
    if (st && st.ok && !st.is_localhost && !st.authenticated) {
      showMobileAuthModal();
    }
  } catch (_) {}

  // Wire PIN pairing form
  const form = $("#mobile-pair-form");
  if (form) {
    form.onsubmit = async (e) => {
      e.preventDefault();
      const pin = ($("#mobile-pair-pin-input") && $("#mobile-pair-pin-input").value || "").trim();
      const label = ($("#mobile-pair-label-input") && $("#mobile-pair-label-input").value || "").trim();
      const errEl = $("#mobile-pair-error");
      const btn = $("#btn-mobile-pair-submit");
      if (errEl) errEl.classList.add("hidden");
      if (btn) btn.disabled = true;
      try {
        const r = await fetch("/api/mobile/pair", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ pin, label }),
        });
        const data = await r.json().catch(() => ({}));
        if (r.ok && data.ok) {
          hideMobileAuthModal();
          toast("Device paired!");
          window.location.reload();
        } else {
          if (errEl) {
            errEl.textContent = data.error || "Pairing failed.";
            errEl.classList.remove("hidden");
          }
        }
      } catch (err) {
        if (errEl) {
          errEl.textContent = "Connection error: " + err.message;
          errEl.classList.remove("hidden");
        }
      } finally {
        if (btn) btn.disabled = false;
      }
    };
  }
}

function renderMobileControlStatus(st) {
  if (!st || !st.ok) return;
  const remoteAdmin = st.is_localhost === false || st.pairing_secrets_local_only === true;
  const card = $("#mobile-control-card");
  if (card) {
    card.querySelectorAll("#mobile-cfg-enabled, #btn-mobile-net-lan, #btn-mobile-net-ts, #btn-mobile-rotate, #btn-mobile-copy-url, #btn-mobile-revoke-all").forEach((el) => {
      el.disabled = remoteAdmin;
    });
    let note = card.querySelector("#mobile-localhost-only-note");
    if (remoteAdmin && !note) {
      note = document.createElement("div");
      note.id = "mobile-localhost-only-note";
      note.className = "mobile-notice";
      note.textContent = "Mobile Control settings and pairing codes can only be changed on the PC itself.";
      card.appendChild(note);
    }
    if (note) note.classList.toggle("hidden", !remoteAdmin);
  }
  const chk = $("#mobile-cfg-enabled");
  const body = $("#mobile-control-body");
  const notice = $("#mobile-restart-notice");
  if (chk) chk.checked = !!st.enabled;
  if (body) body.classList.toggle("hidden", !st.enabled);
  if (notice) notice.classList.toggle("hidden", !st.restart_required);

  const btnLan = $("#btn-mobile-net-lan");
  const btnTs = $("#btn-mobile-net-ts");
  if (btnLan) btnLan.classList.toggle("active", st.network_mode !== "tailscale");
  if (btnTs) {
    btnTs.classList.toggle("active", st.network_mode === "tailscale");
    btnTs.disabled = remoteAdmin || !st.tailscale_detected;
    btnTs.title = st.tailscale_detected
      ? ("Use Tailscale IP: " + st.tailscale_ip)
      : "Tailscale not detected on this PC";
  }

  const ipsEl = $("#mobile-net-ips");
  if (ipsEl) {
    const lanTxt = st.lan_ip ? ("LAN: " + st.lan_ip) : "LAN: not detected";
    const tsTxt = st.tailscale_ip ? ("Tailscale: " + st.tailscale_ip) : "Tailscale: not detected";
    ipsEl.textContent = lanTxt + "  |  " + tsTxt;
  }

  const qrBox = $("#mobile-qr-box");
  if (qrBox) {
    qrBox.innerHTML = st.qr_svg || '<div class="muted">Enable Mobile Access to generate a local QR code.</div>';
  }
  const pinEl = $("#mobile-pin-code");
  if (pinEl) pinEl.textContent = st.pairing_pin || "------";
  const urlInp = $("#mobile-pair-url");
  if (urlInp) urlInp.value = st.pair_url || "";

  const devs = st.devices || [];
  const cntEl = $("#mobile-devices-count");
  if (cntEl) cntEl.textContent = String(devs.length);
  const listEl = $("#mobile-devices-list");
  if (listEl) {
    if (!devs.length) {
      listEl.innerHTML = '<div class="muted" style="font-size:12px">No phones paired yet.</div>';
    } else {
      listEl.innerHTML = devs
        .map(
          (d) =>
            '<div class="mobile-device-row"><div><strong>' +
            escHtml(d.label || "Paired Phone") +
            '</strong> <span class="muted">(' +
            escHtml(d.ip_address || "LAN") +
            ')</span><div class="muted" style="font-size:11px">Paired: ' +
            escHtml((d.paired_at || "").replace("T", " ").slice(0, 19)) +
            " · Last seen: " +
            escHtml((d.last_seen || "").replace("T", " ").slice(0, 19)) +
            '</div></div>' +
            (remoteAdmin ? "" : '<button type="button" class="btn btn-xs btn-secondary" data-revoke-device="' +
            escHtml(d.id) +
            '">Revoke</button>') +
            "</div>"
        )
        .join("");
    }
  }
}

async function refreshMobileControlStatus() {
  try {
    const st = await api("/api/mobile/status");
    renderMobileControlStatus(st);
  } catch (_) {}
}

function initMobileControlPanel() {
  const chk = $("#mobile-cfg-enabled");
  if (chk) {
    chk.onchange = async () => {
      try {
        const st = await api("/api/mobile/config", {
          method: "POST",
          body: JSON.stringify({ enabled: chk.checked }),
        });
        renderMobileControlStatus(st);
        toast(chk.checked ? "Mobile Access enabled" : "Mobile Access turned OFF");
      } catch (e) {
        toast("Could not update Mobile Access: " + e.message);
      }
    };
  }

  const setMode = async (mode) => {
    try {
      const st = await api("/api/mobile/config", {
        method: "POST",
        body: JSON.stringify({ network_mode: mode }),
      });
      renderMobileControlStatus(st);
    } catch (e) {
      toast("Network mode error: " + e.message);
    }
  };
  const btnLan = $("#btn-mobile-net-lan");
  if (btnLan) btnLan.onclick = () => setMode("lan");
  const btnTs = $("#btn-mobile-net-ts");
  if (btnTs) btnTs.onclick = () => setMode("tailscale");

  const btnRot = $("#btn-mobile-rotate");
  if (btnRot) {
    btnRot.onclick = async () => {
      try {
        const st = await api("/api/mobile/rotate", { method: "POST", body: "{}" });
        renderMobileControlStatus(st);
        toast("Generated new QR code and 6-digit PIN");
      } catch (e) {
        toast("Rotate failed: " + e.message);
      }
    };
  }

  const btnCopy = $("#btn-mobile-copy-url");
  if (btnCopy) {
    btnCopy.onclick = async () => {
      const val = ($("#mobile-pair-url") && $("#mobile-pair-url").value) || "";
      if (!val) return;
      try {
        await navigator.clipboard.writeText(val);
        toast("Pairing URL copied");
      } catch (_) {
        const inp = $("#mobile-pair-url");
        if (inp) { inp.select(); document.execCommand("copy"); }
        toast("Pairing URL copied");
      }
    };
  }

  const btnRevAll = $("#btn-mobile-revoke-all");
  if (btnRevAll) {
    btnRevAll.onclick = async () => {
      try {
        const r = await api("/api/mobile/revoke-all", { method: "POST", body: "{}" });
        if (r.status) renderMobileControlStatus(r.status);
        toast("Revoked all paired phones (" + (r.revoked_count || 0) + ")");
      } catch (e) {
        toast("Revoke failed: " + e.message);
      }
    };
  }

  const devList = $("#mobile-devices-list");
  if (devList) {
    devList.addEventListener("click", async (e) => {
      const btn = e.target.closest("[data-revoke-device]");
      if (!btn) return;
      const devId = btn.dataset.revokeDevice;
      try {
        await api("/api/mobile/devices/" + encodeURIComponent(devId), { method: "DELETE" });
        await refreshMobileControlStatus();
        toast("Device revoked");
      } catch (err) {
        toast("Revoke failed: " + err.message);
      }
    });
  }

  refreshMobileControlStatus();
}

// Remote HITL Sticky Tool-Approval Banner
async function refreshRemoteHitlBanner() {
  const banner = $("#mobile-hitl-banner");
  if (!banner) return;
  try {
    const r = await api("/api/approvals");
    const pending = (r.approvals || []).filter((a) => a.status === "pending");
    if (!pending.length) {
      banner.classList.add("hidden");
      banner.innerHTML = "";
      return;
    }
    const top = pending[0];
    banner.classList.remove("hidden");
    banner.innerHTML =
      '<div><strong>⚠️ Approval Needed (' +
      pending.length +
      "):</strong> <code>" +
      escHtml(top.tool_name || "tool") +
      "</code></div>" +
      '<div class="mobile-hitl-actions">' +
      '<button type="button" class="btn btn-xs btn-primary" data-hitl-approve="' +
      escHtml(top.id) +
      '">✓ Approve</button>' +
      '<button type="button" class="btn btn-xs btn-danger" data-hitl-deny="' +
      escHtml(top.id) +
      '">✕ Deny</button>' +
      "</div>";
  } catch (_) {}
}

function initRemoteHitlBanner() {
  const banner = $("#mobile-hitl-banner");
  if (!banner) return;
  banner.addEventListener("click", async (e) => {
    const appBtn = e.target.closest("[data-hitl-approve]");
    const denBtn = e.target.closest("[data-hitl-deny]");
    if (!appBtn && !denBtn) return;
    const aid = appBtn ? appBtn.dataset.hitlApprove : denBtn.dataset.hitlDeny;
    const decision = appBtn ? "approve" : "deny";
    const actionBtns = Array.from(banner.querySelectorAll("[data-hitl-approve], [data-hitl-deny]"));
    if (actionBtns.some((b) => b.disabled)) return;
    actionBtns.forEach((b) => { b.disabled = true; });
    try {
      await api("/api/approvals/" + encodeURIComponent(aid) + "/" + decision, {
        method: "POST",
        body: "{}",
      });
      toast(decision === "approve" ? "Tool approved" : "Tool denied");
      refreshRemoteHitlBanner();
      if (state.activeChatId && typeof loadMessages === "function") {
        loadMessages(state.activeChatId);
      }
    } catch (err) {
      actionBtns.forEach((b) => { b.disabled = false; });
      toast("Approval action failed: " + err.message);
    }
  });
  refreshRemoteHitlBanner();
  setInterval(refreshRemoteHitlBanner, 5000);
}

// ---------------- 1-Click Ollama Model Downloader + VRAM Fit Badges ----------------

const ollamaUiState = {
  data: null,
  category: "All",
  pollTimer: null,
};

function renderOllamaPullBox(pull) {
  const box = $("#ollama-pull-box");
  if (!box) return;
  if (!pull || (!pull.active && !pull.error && !pull.done && !pull.cancelled)) {
    box.classList.add("hidden");
    return;
  }
  box.classList.remove("hidden");
  const titleEl = $("#ollama-pull-title");
  const fillEl = $("#ollama-progress-fill");
  const stEl = $("#ollama-pull-status-text");
  const bytesEl = $("#ollama-pull-bytes");
  const cancelBtn = $("#btn-ollama-pull-cancel");

  if (titleEl) titleEl.textContent = (pull.active ? "Downloading " : "") + (pull.model || "model");
  if (fillEl) fillEl.style.width = (pull.percent || 0) + "%";
  if (stEl) stEl.textContent = pull.error ? ("Error: " + pull.error) : (pull.status || "");
  if (bytesEl) {
    bytesEl.textContent = pull.total_bytes > 0
      ? (pull.completed_label + " / " + pull.total_label + " (" + pull.percent + "%)")
      : ((pull.percent || 0) + "%");
  }
  if (cancelBtn) cancelBtn.classList.toggle("hidden", !pull.active);
}

function startOllamaPullPolling() {
  if (ollamaUiState.pollTimer) clearInterval(ollamaUiState.pollTimer);
  ollamaUiState.pollTimer = setInterval(async () => {
    try {
      const r = await api("/api/ollama/pull/status");
      const p = r.active_pull;
      renderOllamaPullBox(p);
      if (!p || !p.active) {
        clearInterval(ollamaUiState.pollTimer);
        ollamaUiState.pollTimer = null;
        if (p && p.done) {
          toast("Downloaded " + p.model + " successfully!");
          loadOllamaModelsModal();
        }
      }
    } catch (_) {
      clearInterval(ollamaUiState.pollTimer);
      ollamaUiState.pollTimer = null;
    }
  }, 800);
}

function renderOllamaCatalog() {
  const grid = $("#ollama-catalog-grid");
  if (!grid || !ollamaUiState.data) return;
  const cat = ollamaUiState.category;
  const items = (ollamaUiState.data.catalog || []).filter(
    (m) => cat === "All" || m.category === cat
  );
  const online = !!ollamaUiState.data.ollama_online;
  grid.innerHTML = items
    .map((m) => {
      const fit = m.fit || { tier: "fits_great", label: "Fits Great", reason: "" };
      const btnHtml = m.installed
        ? '<button type="button" class="btn btn-xs btn-primary" data-ollama-use="' + escHtml(m.tag) + '">Use Now</button>'
        : '<button type="button" class="btn btn-xs btn-secondary" data-ollama-pull="' + escHtml(m.tag) + '"' + (online ? "" : " disabled") + '>⬇ Pull</button>';
      return (
        '<div class="ollama-cat-card">' +
        '<div class="ollama-cat-top">' +
        '<div><strong>' + escHtml(m.name) + '</strong> <span class="muted" style="font-size:11.5px"><code>' + escHtml(m.tag) + '</code></span></div>' +
        '<span class="fit-badge ' + escHtml(fit.tier) + '" title="' + escHtml(fit.reason) + '">' + escHtml(fit.label) + "</span>" +
        "</div>" +
        '<div class="muted" style="font-size:12px">' + escHtml(m.description) + "</div>" +
        '<div class="ollama-cat-actions">' +
        '<span class="muted" style="font-size:11.5px">' + escHtml(m.category) + " · " + escHtml(m.size_label) + " · ~" + m.vram_gb + " GB VRAM</span>" +
        btnHtml +
        "</div></div>"
      );
    })
    .join("");
}

async function loadOllamaModelsModal() {
  const statusBar = $("#ollama-status-bar");
  if (statusBar) {
    statusBar.className = "ollama-status-bar";
    statusBar.textContent = "Checking local Ollama server...";
  }
  try {
    const data = await api("/api/ollama/models");
    ollamaUiState.data = data;
    if (statusBar) {
      if (data.ollama_online) {
        statusBar.className = "ollama-status-bar online";
        const hwTxt = data.gpu_vram_gb > 0
          ? ("GPU VRAM: " + data.gpu_vram_gb + " GB")
          : ("CPU Mode · System RAM: " + (data.system_ram_gb || "?") + " GB");
        statusBar.textContent = "Ollama Connected (" + data.ollama_url + ")  |  " + hwTxt;
      } else {
        statusBar.className = "ollama-status-bar offline";
        statusBar.innerHTML = escHtml(data.error || "Ollama is not running locally. Start Ollama to pull models with 1 click.") + ' <a href="https://ollama.com/download" target="_blank" rel="noopener noreferrer" style="color:var(--accent);text-decoration:underline;margin-left:6px">Download Ollama</a>';
      }
    }

    const inst = data.installed || [];
    const cntEl = $("#ollama-installed-count");
    if (cntEl) cntEl.textContent = String(inst.length);
    const listEl = $("#ollama-installed-list");
    if (listEl) {
      if (!inst.length) {
        listEl.innerHTML = '<div class="muted" style="font-size:12.5px">' +
          (data.ollama_online ? "No Ollama models installed yet. Click Pull on any model below." : "Start Ollama locally to see installed models.") +
          "</div>";
      } else {
        listEl.innerHTML = inst
          .map((m) => {
            const fit = m.fit || { tier: "fits_great", label: "Fits Great", reason: "" };
            const meta = [m.size_label, m.parameter_size, m.quant, m.family].filter(Boolean).join(" · ");
            const modDate = (m.modified_at || "").slice(0, 10);
            return (
              '<div class="ollama-installed-row">' +
              '<div><strong>' + escHtml(m.name) + '</strong> <span class="fit-badge ' + escHtml(fit.tier) + '" title="' + escHtml(fit.reason) + '">' + escHtml(fit.label) + '</span>' +
              '<div class="muted" style="font-size:11.5px">' + escHtml(meta) + (modDate ? (" · Updated " + escHtml(modDate)) : "") + "</div></div>" +
              '<div style="display:flex;gap:6px">' +
              '<button type="button" class="btn btn-xs btn-primary" data-ollama-use="' + escHtml(m.name) + '">Use Now</button>' +
              '<button type="button" class="btn btn-xs btn-danger" data-ollama-delete="' + escHtml(m.name) + '">Delete</button>' +
              "</div></div>"
            );
          })
          .join("");
      }
    }

    renderOllamaCatalog();
    if (data.active_pull && data.active_pull.active) {
      renderOllamaPullBox(data.active_pull);
      startOllamaPullPolling();
    } else {
      renderOllamaPullBox(null);
    }
  } catch (e) {
    if (statusBar) {
      statusBar.className = "ollama-status-bar offline";
      statusBar.textContent = "Could not load Ollama models: " + e.message;
    }
  }
}

function openOllamaModelsModal() {
  const bd = $("#ollama-models-backdrop");
  if (!bd) return;
  bd.classList.remove("hidden");
  loadOllamaModelsModal();
}

function closeOllamaModelsModal() {
  const bd = $("#ollama-models-backdrop");
  if (bd) bd.classList.add("hidden");
}

function initOllamaModelsModal() {
  const openers = ["#btn-ollama-models", "#btn-settings-ollama-models", "#btn-gpu-rec-open-ollama"];
  openers.forEach((sel) => {
    const el = $(sel);
    if (el) {
      el.onclick = () => {
        const gpuBd = $("#gpu-rec-backdrop");
        if (gpuBd) gpuBd.classList.add("hidden");
        openOllamaModelsModal();
      };
    }
  });

  const closeBtn = $("#ollama-models-close");
  if (closeBtn) closeBtn.onclick = closeOllamaModelsModal;
  const bd = $("#ollama-models-backdrop");
  if (bd) {
    bd.addEventListener("click", (e) => {
      if (e.target === bd) closeOllamaModelsModal();
    });
  }
  const refBtn = $("#btn-ollama-refresh");
  if (refBtn) refBtn.onclick = loadOllamaModelsModal;

  const pills = $("#ollama-cat-pills");
  if (pills) {
    pills.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-cat]");
      if (!btn) return;
      ollamaUiState.category = btn.dataset.cat;
      $$("#ollama-cat-pills [data-cat]").forEach((b) => b.classList.toggle("active", b === btn));
      renderOllamaCatalog();
    });
  }

  async function triggerPull(tag) {
    if (!tag) return;
    try {
      const r = await api("/api/ollama/pull", {
        method: "POST",
        body: JSON.stringify({ model: tag }),
      });
      if (!r.ok) {
        toast(r.error || "Could not start pull");
        return;
      }
      renderOllamaPullBox(r.active_pull);
      startOllamaPullPolling();
      toast("Started downloading " + tag);
    } catch (e) {
      toast("Pull error: " + e.message);
    }
  }

  const customForm = $("#ollama-custom-form");
  if (customForm) {
    customForm.onsubmit = (e) => {
      e.preventDefault();
      const inp = $("#ollama-custom-tag");
      const tag = (inp && inp.value || "").trim();
      if (!tag) return;
      triggerPull(tag);
    };
  }

  const cancelBtn = $("#btn-ollama-pull-cancel");
  if (cancelBtn) {
    cancelBtn.onclick = async () => {
      try {
        const r = await api("/api/ollama/pull/cancel", { method: "POST", body: "{}" });
        renderOllamaPullBox(r.active_pull);
        toast("Download cancelled");
      } catch (e) {
        toast("Cancel failed: " + e.message);
      }
    };
  }

  const modalEl = $("#ollama-models-modal");
  if (modalEl) {
    modalEl.addEventListener("click", async (e) => {
      const pullBtn = e.target.closest("[data-ollama-pull]");
      if (pullBtn) {
        triggerPull(pullBtn.dataset.ollamaPull);
        return;
      }
      const delBtn = e.target.closest("[data-ollama-delete]");
      if (delBtn) {
        const tag = delBtn.dataset.ollamaDelete;
        if (!window.confirm("Delete installed Ollama model '" + tag + "' from disk?")) return;
        try {
          const r = await api("/api/ollama/delete", {
            method: "POST",
            body: JSON.stringify({ model: tag }),
          });
          if (r.ok) {
            toast("Deleted " + tag);
            loadOllamaModelsModal();
          } else {
            toast(r.error || "Delete failed");
          }
        } catch (err) {
          toast("Delete failed: " + err.message);
        }
        return;
      }
      const useBtn = e.target.closest("[data-ollama-use]");
      if (useBtn) {
        const tag = useBtn.dataset.ollamaUse;
        try {
          const r = await api("/api/ollama/use", {
            method: "POST",
            body: JSON.stringify({ model: tag, chat_id: state.activeChatId || "" }),
          });
          if (r.ok && r.model_id) {
            // Refresh the model list without reloading chats (which would reset the selection).
            try {
              const mRes = await api("/api/models");
              state.models = mRes.models || [];
              populateModelSelects();
            } catch (e) {}
            const sel = $("#chat-model-select");
            if (sel) {
              sel.value = r.model_id;
              if (sel.value !== r.model_id && r.model) {
                state.models.push(r.model);
                populateModelSelects();
                sel.value = r.model_id;
              }
              if (typeof updateChatModelBadge === "function") updateChatModelBadge(r.model_id);
            }
            if (typeof syncHeaderModelSelect === "function") syncHeaderModelSelect(r.model_id);
            const hint = $("#composer-hint");
            if (hint) {
              const m = getModel(r.model_id);
              hint.textContent = "Model: " + (m ? modelOptionLabel(m) : ("Ollama: " + tag));
            }
            const activeChat = (state.chats || []).find((c) => c.id === state.activeChatId);
            if (activeChat) activeChat.model_id = r.model_id;
            closeOllamaModelsModal();
            toast("Switched active model to Ollama: " + tag);
          } else {
            toast((r && r.error) || "Could not switch model");
          }
        } catch (err) {
          toast("Could not switch model: " + err.message);
        }
      }
    });
  }
}

document.addEventListener("DOMContentLoaded", () => {
  const expJson = $("#btn-export-json");
  if (expJson) expJson.onclick = exportChatJson;
  initSlashCommands();
  initMobileAuthFlow();
  initMobileControlPanel();
  initRemoteHitlBanner();
  initOllamaModelsModal();
});


// Read-only update / notice check: runs once on startup and stays silent on any failure.
function safeUpdateDownloadUrl(value) {
  try {
    const u = new URL(String(value || ""), window.location.href);
    if (u.protocol !== "https:" || u.username || u.password) return "";
    return u.href;
  } catch (_) {
    return "";
  }
}

function renderUpdateNotice(data) {
  const banner = document.getElementById("update-notice-banner");
  if (!banner || !data || typeof data !== "object") return;
  const notice = typeof data.notice === "string" ? data.notice.trim() : "";
  const updateAvailable = data.update_available === true;
  if (!updateAvailable) {
    banner.classList.add("hidden");
    return;
  }
  const parts = [];
  if (updateAvailable && data.latest_version) parts.push("Cuddybots v" + String(data.latest_version) + " is available.");
  if (notice) parts.push(notice);
  if (!parts.length) {
    banner.classList.add("hidden");
    return;
  }
  const textEl = document.getElementById("update-notice-text");
  if (textEl) textEl.textContent = parts.join(" ");
  const link = document.getElementById("update-notice-link");
  if (link) {
    const safe = safeUpdateDownloadUrl(data.download_url);
    if (safe) {
      link.href = safe;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.classList.remove("hidden");
    } else {
      link.removeAttribute("href");
      link.classList.add("hidden");
    }
  }
  const dismiss = document.getElementById("btn-dismiss-update-notice");
  if (dismiss) dismiss.onclick = () => banner.classList.add("hidden");
  banner.classList.remove("hidden");
}

async function checkForAppUpdate() {
  try {
    const res = await fetch("/api/update-check", { method: "GET", cache: "no-store", credentials: "same-origin" });
    if (!res.ok) return;
    const data = await res.json();
    renderUpdateNotice(data);
  } catch (_) {
    // Offline or unreachable: show nothing.
  }
}

window.addEventListener("DOMContentLoaded", () => { checkForAppUpdate(); });


// Re-sync active chat cleanly when returning from mobile background after an SSE stream pause/drop.
document.addEventListener("visibilitychange", () => {
  if (document.hidden) {
    if (state.streaming) {
      state.wasStreamingWhenHidden = true;
      state.streamInterruptedChatId = state.activeChatId;
    }
    return;
  }
  if ((state.streamInterruptedInBackground || state.wasStreamingWhenHidden) && !state.streaming) {
    const cid = state.activeChatId;
    state.streamInterruptedInBackground = false;
    state.wasStreamingWhenHidden = false;
    if (cid && typeof loadMessages === "function") {
      loadMessages(cid).catch(() => {});
    }
  }
});

// v2.1.3 Auto-collapse Live Activity panel when viewport resizes to mobile width
window.addEventListener("resize", () => {
  if (window.innerWidth <= 820) {
    const p = document.getElementById("activity-panel");
    if (p) p.classList.remove("open");
    if (typeof setActivityOpen === "function") {
      try { setActivityOpen(false, false); } catch (_) {}
    }
  }
});

// ---------------- Keyboard shortcuts and accessibility ----------------
const KEYBOARD_SHORTCUTS = [
  ["Enter", "Send the message in the chat box"],
  ["Shift + Enter", "Insert a new line in the chat box"],
  ["?", "Show keyboard shortcuts (when not typing in a field)"],
  ["Escape", "Close the open dialog, or close drawers, popovers, and slash and @ menus"],
  ["/", "Show slash commands when typed at the start of the chat box"],
  ["@", "Show teammate mentions when typed in the chat box"],
  ["Up / Down", "Move through the open slash command or @ mention menu"],
  ["Enter / Tab", "Choose the highlighted option when the slash or @ menu is open"],
  ["Enter in chat rename", "Save the new chat name"],
  ["Enter in Knowledge Base search", "Search indexed documents"],
  ["Ctrl / Cmd + Enter", "Send the message in the chat box"]
];

function keyboardShortcutsHtml() {
  return '<ul class="keyboard-shortcuts-list">' + KEYBOARD_SHORTCUTS.map((s) =>
    '<li><kbd>' + escHtml(s[0]) + '</kbd><span>' + escHtml(s[1]) + '</span></li>'
  ).join("") + "</ul>";
}

function showKeyboardShortcuts() {
  openModal("Keyboard shortcuts", keyboardShortcutsHtml());
}

function closeAllDrawersAndPopovers() {
  const mp = $("#mention-popover");
  if (mp) mp.remove();
  window.__mentionPopoverOpen = false;
  if (typeof window.__closeSlashPopover === "function") window.__closeSlashPopover();
  else {
    const sp = $("#slash-cmd-popover");
    if (sp) sp.classList.add("hidden");
    window.__slashPopoverOpen = false;
  }
  const usage = $("#usage-popover");
  if (usage) usage.classList.add("hidden");
  const usagePill = $("#usage-pill");
  if (usagePill) usagePill.setAttribute("aria-expanded", "false");
  const files = $("#files-drawer");
  if (files && !files.classList.contains("hidden")) setFilesDrawerOpen(false);
  const activity = $("#activity-panel");
  if (activity && activity.classList.contains("open")) setActivityOpen(false, false);
  const sidebar = $("#sidebar");
  if (sidebar && sidebar.classList.contains("open")) sidebar.classList.remove("open");
}

window.addEventListener("keydown", (e) => {
  if (e.key === "Escape" || e.key === "Esc") {
    const modal = Array.from(document.querySelectorAll(".modal-backdrop, [role='dialog'][aria-modal='true']")).some((m) =>
      !m.classList.contains("hidden") && !m.hidden && getComputedStyle(m).display !== "none" &&
      getComputedStyle(m).visibility !== "hidden" && (m.classList.contains("modal-backdrop") || m.getClientRects().length > 0) &&
      m.id !== "usage-popover");
    if (modal) return;
    if (e.target && e.target.id === "chat-rename-input") return;
    closeAllDrawersAndPopovers();
    return;
  }
  if (e.key === "?" && !e.ctrlKey && !e.metaKey && !e.altKey && !e.isComposing) {
    const t = e.target;
    const editable = t && (t.isContentEditable || (t.closest && t.closest("input, textarea, select, [contenteditable='true']")));
    if (editable) return;
    const modal = Array.from(document.querySelectorAll(".modal-backdrop")).some((m) => !m.classList.contains("hidden"));
    if (modal) {
      if (!$("#modal-backdrop").classList.contains("hidden") && $("#modal-title").textContent === "Keyboard shortcuts") {
        e.preventDefault();
        closeModal();
      }
      return;
    }
    e.preventDefault();
    showKeyboardShortcuts();
  }
}, true);

document.addEventListener("DOMContentLoaded", () => {
  const list = $("#settings-keyboard-shortcuts");
  if (list) list.innerHTML = keyboardShortcutsHtml();
  $("#modal-close")?.setAttribute("aria-label", "Close dialog");
});


// Preview links and keyboard shortcut hints
function previewViewPath(value) {
  const raw = String(value || "");
  try {
    const u = new URL(raw, window.location.href);
    if (u.origin !== window.location.origin && !["localhost", "127.0.0.1", "[::1]"].includes(u.hostname)) return raw;
    if (u.origin !== window.location.origin && u.port && u.port !== window.location.port) return raw;
    if (/^\/preview\/[A-Za-z0-9_-]+(?:\/|$)/.test(u.pathname)) {
      return u.pathname.replace(/^\/preview\//, "/preview-view/") + u.search + u.hash;
    }
  } catch (_) {}
  return raw;
}

function applyShortcutHints() {
  const hints = [
    ["#chat-input", "Enter to send. Shift + Enter for a new line. Type / for commands or @ to mention a teammate.", "Enter Shift+Enter"],
    ["#btn-send", "Send message (Enter). Press ? for keyboard shortcuts.", "Enter"],
    ["#btn-files-toggle", "Open Workspace Files drawer (download or copy to Desktop). Escape closes it.", "Escape"],
    ["#btn-activity-toggle", "Show or hide the Live Activity panel. Escape closes it.", "Escape"],
    ["#files-drawer #btn-files-close", "Close Files drawer (Escape)", "Escape"],
    ["#btn-activity-close", "Hide Live Activity (Escape)", "Escape"],
    ["#usage-pill", "Live generation speed and estimated cloud API dollars saved. Escape closes the usage details.", "Escape"],
    ["#btn-new-chat", "Start a new saved chat. Type /new in the chat box.", ""],
    ["#btn-keyboard-shortcuts", "Keyboard shortcuts (?)", "?"],
    ["#mic-device-select", "Choose microphone", ""],
    ["#btn-theme", "Toggle Dark/Light Theme. Press ? for keyboard shortcuts.", ""]
  ];
  hints.forEach(([selector, title, keys]) => {
    const el = $(selector);
    if (!el) return;
    el.title = title;
    if (keys) el.setAttribute("aria-keyshortcuts", keys);
  });
}

document.addEventListener("DOMContentLoaded", applyShortcutHints);

document.addEventListener("click", (e) => {
  const link = e.target && e.target.closest ? e.target.closest("a[href]") : null;
  if (!link || link.hasAttribute("download")) return;
  const href = link.getAttribute("href") || "";
  if (!href.includes("/preview/")) return;
  const next = previewViewPath(href);
  if (next !== href) {
    link.setAttribute("href", next);
    link.setAttribute("target", "_blank");
    link.setAttribute("rel", "noopener");
  }
}, true);


// Keep modal dialogs below the notification bar when a notification is visible.
(() => {
  const wrap = document.getElementById("toast-wrap");
  if (!wrap) return;
  const syncToastSpace = () => {
    const visible = wrap.childElementCount > 0;
    const height = visible ? wrap.getBoundingClientRect().bottom : 0;
    document.body.classList.toggle("toast-visible", visible);
    document.body.style.setProperty("--toast-height", Math.ceil(Math.max(0, height)) + "px");
  };
  new MutationObserver(syncToastSpace).observe(wrap, { childList: true, subtree: true, characterData: true });
  if (window.ResizeObserver) new ResizeObserver(syncToastSpace).observe(wrap);
  window.addEventListener("resize", syncToastSpace);
  syncToastSpace();
})();
