const $ = (id) => document.getElementById(id);
let PASS = "";
try { PASS = localStorage.getItem("pass") || ""; } catch (e) {}
let THEME = null;
let RULES = null;

const COLOR_NAMES = { bg: "Фон", card: "Карточки", text: "Текст", muted: "Подписи", accent: "Акцент", danger: "Удаление" };
const STATUS_RU = { scheduled: "Запланирован", publishing: "Публикуется…", published: "Опубликован", error: "Ошибка" };
const TYPE_RU = { IMAGE: "Фото", REELS: "Reels", STORIES: "Сторис" };

function toast(text) {
  $("toast").textContent = text;
  $("toast").classList.remove("hidden");
  setTimeout(() => $("toast").classList.add("hidden"), 2500);
}

async function api(path, opts = {}) {
  opts.headers = { ...(opts.headers || {}), "X-Password": PASS };
  const r = await fetch(path, opts);
  if (r.status === 401) { showLogin(); throw new Error("auth"); }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) { toast(data.detail || "Ошибка"); throw new Error(data.detail); }
  return data;
}
const json = (method, body) => ({ method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

// ---------- Тема ----------
function applyTheme(t) {
  const root = document.documentElement.style;
  for (const [k, v] of Object.entries(t.colors)) root.setProperty(`--${k}`, v);
  root.setProperty("--radius", t.radius);
  root.setProperty("--font", t.font);
  $("brand").textContent = t.brand_name;
  $("tagline").textContent = t.tagline;
  document.title = t.brand_name;
}
function fillThemeForm(t) {
  $("t-brand").value = t.brand_name;
  $("t-tagline").value = t.tagline;
  $("t-radius").value = parseInt(t.radius);
  $("t-colors").innerHTML = Object.entries(t.colors).map(([k, v]) =>
    `<div><label class="muted">${COLOR_NAMES[k] || k}</label><input type="color" data-color="${k}" value="${v}"></div>`).join("");
}
function readThemeForm() {
  const t = structuredClone(THEME);
  t.brand_name = $("t-brand").value;
  t.tagline = $("t-tagline").value;
  t.radius = $("t-radius").value + "px";
  document.querySelectorAll("[data-color]").forEach((el) => (t.colors[el.dataset.color] = el.value));
  return t;
}
async function loadTheme() {
  THEME = await (await fetch("/api/theme")).json();
  applyTheme(THEME);
  fillThemeForm(THEME);
}
async function saveTheme() {
  THEME = readThemeForm();
  await api("/api/theme", json("PUT", THEME));
  applyTheme(THEME);
  toast("Сохранено");
}
async function restyle() {
  const request = $("look-request").value.trim();
  if (!request) return;
  toast("Меняю оформление…");
  THEME = await api("/api/theme/ai", json("POST", { request }));
  applyTheme(THEME);
  fillThemeForm(THEME);
  toast("Готово");
}
document.addEventListener("input", (e) => { if (e.target.closest("#tab-look") && THEME) applyTheme(readThemeForm()); });

// ---------- Посты ----------
async function loadPosts() {
  const posts = await api("/api/posts");
  $("posts").innerHTML = posts.length ? posts.map((p) => {
    const media = p.media_file.match(/\.(mp4|mov)$/i)
      ? `<video src="/media/${p.media_file}" muted></video>` : `<img src="/media/${p.media_file}">`;
    const when = new Date(p.publish_at).toLocaleString("ru-RU", { dateStyle: "short", timeStyle: "short" });
    return `<div class="card post">${media}<div class="info">
      <p><b>${TYPE_RU[p.media_type]}</b> · ${when}</p>
      <p class="st-${p.status}">${STATUS_RU[p.status]}</p>
      ${p.error ? `<p class="muted">${esc(p.error)}</p>` : ""}
      <p class="muted">${esc(p.caption).slice(0, 90)}</p>
      ${p.status !== "published" ? `<button class="small" onclick="publishNow(${p.id})">Сейчас</button>` : ""}
      <button class="small danger" onclick="delPost(${p.id})">Удалить</button>
    </div></div>`;
  }).join("") : `<p class="muted">Пока нет запланированных публикаций</p>`;
}
async function addPost() {
  const f = $("file").files[0];
  if (!f || !$("when").value) return toast("Выберите файл и время");
  const fd = new FormData();
  fd.append("file", f);
  fd.append("caption", $("caption").value);
  fd.append("media_type", $("mtype").value);
  fd.append("publish_at", $("when").value);
  await api("/api/posts", { method: "POST", body: fd });
  $("file").value = ""; $("caption").value = "";
  toast("Запланировано");
  loadPosts();
}
async function publishNow(id) { await api(`/api/posts/${id}/publish-now`, { method: "POST" }); toast("Публикую…"); setTimeout(loadPosts, 3000); }
async function delPost(id) { if (confirm("Удалить пост из плана?")) { await api(`/api/posts/${id}`, { method: "DELETE" }); loadPosts(); } }

// ---------- Директ ----------
function renderRules() {
  $("rules").innerHTML = RULES.rules.map((r, i) => `<div class="rule">
    <label class="muted">Если в сообщении есть слова (через запятую)</label>
    <input data-kw="${i}" value="${esc(r.keywords.join(", "))}">
    <label class="muted">Ответить</label>
    <textarea data-rp="${i}" rows="3">${esc(r.reply)}</textarea>
    <button class="small danger" onclick="delRule(${i})">Удалить правило</button></div>`).join("");
}
function collectRules() {
  RULES.rules = RULES.rules.map((r, i) => ({
    keywords: document.querySelector(`[data-kw="${i}"]`).value.split(",").map((s) => s.trim()).filter(Boolean),
    reply: document.querySelector(`[data-rp="${i}"]`).value,
  }));
  RULES.enabled = $("dm-enabled").checked;
  RULES.ai_enabled = $("ai-enabled").checked;
  RULES.default_reply = $("default-reply").value;
  RULES.ai_instructions = $("ai-instr").value;
}
function addRule() { collectRules(); RULES.rules.push({ keywords: [], reply: "" }); renderRules(); }
function delRule(i) { collectRules(); RULES.rules.splice(i, 1); renderRules(); }
async function loadRules() {
  RULES = await api("/api/replies");
  $("dm-enabled").checked = RULES.enabled;
  $("ai-enabled").checked = RULES.ai_enabled;
  $("default-reply").value = RULES.default_reply;
  $("ai-instr").value = RULES.ai_instructions;
  renderRules();
}
async function saveRules() { collectRules(); await api("/api/replies", json("PUT", RULES)); toast("Сохранено"); }
async function testReply() {
  await saveRules();
  const r = await api("/api/replies/test", json("POST", { text: $("test-text").value }));
  const src = { rule: "по правилу", ai: "ИИ", default: "общий ответ", skipped: "не ответит" }[r.source];
  $("test-out").textContent = r.reply ? `(${src}) ${r.reply}` : `Бот не ответит (${src})`;
}
async function loadMessages() {
  const m = await api("/api/messages");
  $("messages").innerHTML = m.length ? m.map((x) => `<div class="msg">
    <div>💬 ${esc(x.text)}</div><div class="muted">↪ ${esc(x.reply) || "без ответа"}</div></div>`).join("")
    : `<p class="muted">Сообщений пока нет</p>`;
}

// ---------- Навигация и вход ----------
document.querySelectorAll("nav button").forEach((b) => b.addEventListener("click", () => {
  document.querySelectorAll("nav button").forEach((x) => x.classList.toggle("active", x === b));
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("hidden", t.id !== `tab-${b.dataset.tab}`));
  if (b.dataset.tab === "dm") loadMessages();
}));
function showLogin() { $("login").classList.remove("hidden"); $("app").classList.add("hidden"); }
async function login() {
  PASS = $("password").value;
  try { localStorage.setItem("pass", PASS); } catch (e) {}
  start();
}
async function start() {
  try {
    const s = await api("/api/status");
    $("status").textContent = s.instagram_connected ? "● Instagram подключён" : "○ Instagram не подключён";
    $("login").classList.add("hidden");
    $("app").classList.remove("hidden");
    loadPosts(); loadRules();
  } catch (e) {}
}
const d = new Date(Date.now() + 3600e3);
$("when").value = new Date(d - d.getTimezoneOffset() * 60e3).toISOString().slice(0, 16);
loadTheme();
start();
setInterval(() => { if (!$("app").classList.contains("hidden")) loadPosts(); }, 30000);
