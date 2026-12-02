const $ = (id) => document.getElementById(id);
let PASS = "";
try { PASS = localStorage.getItem("pass") || ""; } catch (e) {}
let THEME = null;
let RULES = null;

const COLOR_NAMES = { bg: "Фон", card: "Карточки", text: "Текст", muted: "Подписи", accent: "Акцент", danger: "Удаление" };
const STATUS_RU = { pending: "⏳ Ждёт одобрения", scheduled: "Запланирован", publishing: "Публикуется…", published: "Опубликован", error: "Ошибка" };
const TYPE_RU = { IMAGE: "Фото", REELS: "Reels", STORIES: "Сторис", STORY_LINK: "Сторис со ссылкой (вручную)" };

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
      <p><b>${TYPE_RU[p.media_type]}</b> · ${when}${p.account_name ? " · " + esc(p.account_name) : ""}</p>
      <p class="st-${p.status}">${STATUS_RU[p.status]}</p>
      ${p.error ? `<p class="muted">${esc(p.error)}</p>` : ""}
      <p class="muted">${esc(p.caption).slice(0, 90)}</p>
      ${p.status === "pending" ? `<button class="small" data-admin onclick="approvePost(${p.id})">Одобрить</button>` : ""}
      ${p.status !== "published" ? `<button class="small" data-admin onclick="publishNow(${p.id})">Сейчас</button>` : ""}
      <button class="small danger" data-admin onclick="delPost(${p.id})">Удалить</button>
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
  fd.append("auto_caption", $("auto-caption").checked ? "1" : "");
  fd.append("account_id", $("acc").value || "0");
  if ($("auto-caption").checked) toast("ИИ пишет подпись…");
  await api("/api/posts", { method: "POST", body: fd });
  $("file").value = ""; $("caption").value = "";
  toast("Запланировано");
  loadPosts();
}
async function bestSlot() {
  const r = await api(`/api/next-slot?account_id=${$("acc").value || 0}&media_type=${$("mtype").value}`);
  $("when").value = r.at;
  toast("Поставил на " + r.at.replace("T", " "));
}
async function approvePost(id) { await api(`/api/posts/${id}/approve`, { method: "POST" }); toast("Одобрено"); loadPosts(); }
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
    ...r,
    keywords: document.querySelector(`[data-kw="${i}"]`).value.split(",").map((s) => s.trim()).filter(Boolean),
    reply: document.querySelector(`[data-rp="${i}"]`).value,
  }));
  RULES.enabled = $("dm-enabled").checked;
  RULES.ai_enabled = $("ai-enabled").checked;
  RULES.default_reply = $("default-reply").value;
  RULES.ai_instructions = $("ai-instr").value;
  RULES.voice_mode = $("voice-mode").value;
  RULES.booking_agent = $("booking-agent").checked;
  RULES.comment_keywords = $("comment-kw").value.split(",").map((x) => x.trim()).filter(Boolean);
  RULES.comment_dm_text = $("comment-text").value;
}
function addRule() { collectRules(); RULES.rules.push({ keywords: [], reply: "" }); renderRules(); }
function delRule(i) { collectRules(); RULES.rules.splice(i, 1); renderRules(); }
async function loadRules() {
  RULES = await api("/api/replies");
  $("dm-enabled").checked = RULES.enabled;
  $("ai-enabled").checked = RULES.ai_enabled;
  $("default-reply").value = RULES.default_reply;
  $("ai-instr").value = RULES.ai_instructions;
  $("voice-mode").value = RULES.voice_mode || "mirror";
  $("booking-agent").checked = !!RULES.booking_agent;
  $("comment-kw").value = (RULES.comment_keywords || []).join(", ");
  $("comment-text").value = RULES.comment_dm_text || "";
  renderRules();
}
async function saveRules() { collectRules(); await api("/api/replies", json("PUT", RULES)); toast("Сохранено"); }
async function testReply() {
  await saveRules();
  const isVoice = $("test-voice").checked;
  const r = await api("/api/replies/test", json("POST", { text: $("test-text").value, voice: isVoice, speak: isVoice || $("voice-mode").value === "always" }));
  const src = { rule: "по правилу", ai: "ИИ", default: "общий ответ", skipped: "не ответит" }[r.source];
  const how = r.would_voice ? "🎤 голосом" : "💬 текстом";
  $("test-out").textContent = r.reply ? `(${src}, ${how}) ${r.reply}` : `Бот не ответит (${src})`;
  if (r.audio) { $("test-audio").src = r.audio; $("test-audio").classList.remove("hidden"); }
  else { $("test-audio").classList.add("hidden"); }
}
async function learnDM() {
  if (!confirm("Изучить переписки всех страниц? ИИ один раз прочитает диалоги и ваши голосовые и настроит ответы вашими словами. Старые ответы сохранятся в резервную копию.")) return;
  await api("/api/dm/learn", { method: "POST" });
  const box = $("learn-out");
  const poll = async () => {
    const s = await api("/api/dm/learn");
    if (s.state === "running") { box.textContent = "⏳ " + s.step; return setTimeout(poll, 3000); }
    if (s.state === "error") { box.textContent = "❌ " + s.error; return; }
    const r = s.result || {};
    box.textContent = `✅ Изучил ${r.dialogs} переписок. Новых ответов: ${r.rules}, ваших голосовых: ${r.voices}.\nТемы: ${(r.topics || []).join(", ")}\n\nСтиль: ${r.style || ""}`;
    loadRules();
  };
  poll();
}
async function loadMessages() {
  const m = await api("/api/messages");
  $("messages").innerHTML = m.length ? m.map((x) => `<div class="msg">
    <div>${x.voice ? "🎤" : "💬"} ${esc(x.text)}</div><div class="muted">↪ ${x.voice_reply ? "🔊 " : ""}${esc(x.reply) || "без ответа"}</div></div>`).join("")
    : `<p class="muted">Сообщений пока нет</p>`;
}

// ---------- Аналитика ----------
const num = (n) => (n || 0).toLocaleString("ru-RU");
async function loadStats() {
  const s = await api(`/api/analytics?account_id=${$("stats-acc").value || 0}`);
  const t = s.totals;
  $("kpis").innerHTML = [["Видео", s.posts], ["Просмотры", t.views], ["Лайки", t.likes],
    ["Сохранения", t.saved], ["Репосты", t.shares], ["Коммент.", t.comments]]
    .map(([k, v]) => `<div class="kpi"><b>${num(v)}</b><span>${k}</span></div>`).join("");
  $("best").textContent = s.best_hours.length
    ? `⏰ Лучшее время: ${s.best_hours.map((h) => h + ":00").join(", ")}` + (s.best_days.length ? ` · 📅 ${s.best_days.join(", ")}` : "")
    : "Лучшее время появится, когда наберётся статистика (от 4 видео).";
  $("top").innerHTML = s.top.length ? s.top.map((v, i) => `<div class="msg top">
    <div>${i + 1}. ${esc((v.caption || "").slice(0, 70))}</div>
    <div class="muted">👁 ${num(v.views)} · ❤️ ${num(v.likes)} · 💾 ${num(v.saved)} · ↗️ ${num(v.shares)}</div>
    ${v.permalink ? `<a href="${esc(v.permalink)}" target="_blank">Открыть</a>` : ""}</div>`).join("")
    : `<p class="muted">Пока нет данных. Подключите Instagram и нажмите «Обновить».</p>`;
  const refs = await api("/api/references");
  $("refs").innerHTML = refs.length ? refs.map((r) => `<details class="msg"><summary>${esc(r.note || r.source).slice(0, 60)}</summary>
    <div class="pre">${esc(r.analysis)}</div></details>`).join("")
    : `<p class="muted">Пришлите видео с подписью «реф» в Telegram-бота — разбор появится здесь.</p>`;
}
// ---------- Реклама ----------
const money = (x) => (x || 0).toLocaleString("ru-RU", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " $";
async function loadAds() {
  const d = await api("/api/ads/report").catch(() => null);
  const box = $("ads");
  if (!d || (!d.ads.length && !d.clients.length)) { box.innerHTML = `<p class="muted">Отчёта пока нет</p>`; return; }
  const periods = [...new Set(d.ads.map((a) => a.period).filter(Boolean))];
  const sel = window.ADS_PERIOD && periods.includes(window.ADS_PERIOD) ? window.ADS_PERIOD : (periods[periods.length - 1] || "");
  const MONTHS = { "Январь": "01", "Февраль": "02", "Март": "03", "Апрель": "04", "Май": "05", "Июнь": "06", "Июль": "07", "Август": "08", "Сентябрь": "09", "Октябрь": "10", "Ноябрь": "11", "Декабрь": "12" };
  const inPeriod = (c) => !sel || !MONTHS[sel.split(" ")[0]] || (c.date || "").slice(5, 7) === MONTHS[sel.split(" ")[0]];
  const head = periods.length > 1 ? `<select onchange="window.ADS_PERIOD=this.value;loadAds()">${periods.map((p) => `<option ${p === sel ? "selected" : ""}>${esc(p)}</option>`).join("")}</select>` : (sel ? `<p class="muted">${esc(sel)}</p>` : "");
  box.innerHTML = head + d.pages.map((page) => {
    const ads = d.ads.filter((a) => a.page === page && (!sel || a.period === sel)), cl = d.clients.filter((c) => c.page === page && inPeriod(c));
    if (!ads.length && !cl.length) return "";
    const conv = ads.reduce((s, a) => s + a.conversations, 0), spend = ads.reduce((s, a) => s + a.spend, 0);
    const convSpend = ads.filter((a) => a.goal === "Переписки").reduce((s, a) => s + a.spend, 0);
    const stopped = ads.some((a) => /оплат/.test(a.status));
    const groups = {};
    cl.forEach((c) => (groups[c.ad] = groups[c.ad] || []).push(c));
    return `<details class="msg"><summary><b>${esc(page)}</b> — ${conv} переписок, ${money(spend)}${conv ? ", одна " + money(convSpend / conv) : ""}${stopped ? " ⛔️ реклама стоит (оплата)" : ""}<br>
      <span class="muted">клиентов из рекламы: ${cl.filter((c) => !/без пометки/.test(c.ad)).length}, телефон: ${cl.filter((c) => c.phone).length}, записаны: ${cl.filter((c) => c.booked).length}</span></summary>
      ${ads.map((a) => `<div class="muted">• ${esc(a.ad)} (${esc(a.campaign)}): ${a.goal === "Переписки" ? a.conversations + " переписок, " : esc(a.goal.toLowerCase()) + ", "}${money(a.spend)} — ${esc(a.status)}</div>`).join("")}
      ${Object.entries(groups).sort((x, y) => y[1].length - x[1].length).map(([ad, cs]) => `<details style="margin-top:6px"><summary>🔹 ${esc(ad)} — ${cs.length} чел., записаны ${cs.filter((c) => c.booked).length}</summary>
        ${cs.map((c) => `<div>${c.booked ? "✅" : c.phone ? "📞" : "💬"} ${esc(c.name)} — ${esc((c.date || "").split("-").reverse().slice(0, 2).join("."))}${c.phone ? ", " + esc(c.phone) : ""}</div>`).join("")}</details>`).join("")}
    </details>`;
  }).join("") + `<p class="muted">✅ записан · 📞 оставил телефон · 💬 только спросил</p>`;
}
async function uploadAds(input) {
  const f = input.files[0]; if (!f) return;
  try {
    const r = await api("/api/ads/report", json("PUT", JSON.parse(await f.text())));
    toast(`Загружено: объявлений ${r.ads}, клиентов ${r.clients}`); loadAds();
  } catch (e) { toast("Не получилось прочитать файл"); }
  input.value = "";
}
async function syncStats() { toast("Обновляю…"); const r = await api("/api/analytics/sync", { method: "POST" }); toast(`Обновлено видео: ${r.synced}`); loadStats(); }
async function getAdvice() { $("advice").textContent = "Думаю…"; const r = await api("/api/analytics/advice", { method: "POST" }); $("advice").textContent = r.text; }

// ---------- Настройки ----------
let SETTINGS = null;
async function loadSettings() {
  SETTINGS = await api("/api/settings");
  const st = await api("/api/status");
  $("checks").innerHTML = [[st.instagram_connected, `Instagram (подключено страниц: ${st.pages_connected} из ${st.pages})`], [st.ai_available, "ИИ (Claude)"],
    [st.telegram, "Telegram-бот"], [st.voice_in, "Распознавание голосовых"], [st.voice_out, "Ответы голосом"]]
    .map(([ok, n]) => `<div>${ok ? "✅" : "⚪️"} ${n}</div>`).join("");
  $("fields").innerHTML = SETTINGS.fields.map((f) => `<label class="muted">${esc(f.label)}</label>
    <input data-field="${f.key}" ${f.secret ? 'type="text" autocomplete="off"' : ""} placeholder="${f.is_set ? "" : "не задано"}" value="${esc(f.value)}">`).join("");
  $("webhook-url").textContent = SETTINGS.webhook_url + "  ·  Redirect URL: " + SETTINGS.oauth_redirect;
  $("google-email").innerHTML = SETTINGS.google_email ? `Откройте доступ к Google Календарю и Таблице для: <b>${esc(SETTINGS.google_email)}</b> (права «Вносить изменения»)` : "";
  const c = SETTINGS.content;
  $("c-keywords").value = (c.keywords || []).join(", ");
  $("c-hashtags").value = (c.hashtags || []).join(" ");
  $("c-style").value = c.caption_style || "";
  $("c-slots").value = (c.post_slots || []).join(", ");
  $("c-best").checked = !!c.use_best_hours;
  $("c-report").value = c.daily_report_time || "21:00";
}
async function saveSettings() {
  const fields = {};
  document.querySelectorAll("[data-field]").forEach((el) => (fields[el.dataset.field] = el.value));
  const c = { ...SETTINGS.content,
    keywords: $("c-keywords").value.split(",").map((s) => s.trim()).filter(Boolean),
    hashtags: $("c-hashtags").value.split(/\s+/).filter(Boolean),
    caption_style: $("c-style").value,
    post_slots: $("c-slots").value.split(",").map((s) => s.trim()).filter(Boolean),
    use_best_hours: $("c-best").checked,
    daily_report_time: $("c-report").value || "21:00" };
  await api("/api/settings", json("PUT", { fields, content: c }));
  if (fields.DASHBOARD_PASSWORD && !fields.DASHBOARD_PASSWORD.includes("•••")) {
    PASS = fields.DASHBOARD_PASSWORD;
    try { localStorage.setItem("pass", PASS); } catch (e) {}
  }
  toast("Сохранено");
  loadSettings(); start();
}

// ---------- Записи ----------
// ---------- Все записавшиеся: бот + вручную + реклама ----------
let BOOK_ROWS = [], BOOK_FILTER = "booked", SHEET_FILTER = "booked";
const RU_MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"];
const dayLabel = (iso) => { const [y, m, d] = (iso || "").split("-"); return d ? `${+d} ${RU_MONTHS[+m - 1]} ${y}` : "Без даты"; };
const STATUS_ICON = { booked: "✅", phone: "📞" };
const STATUS_TXT = { booked: "Записан", phone: "Оставил телефон" };
const fromLabel = (r) => /без пометки|Написал сам/.test(r.from || "") ? "Написал сам (не с рекламы)" : (r.from || r.how);
function telLink(p) {
  const d = String(p || "").replace(/\D/g, "");
  if (!d) return "";
  const full = d.length === 9 ? "+998" + d : "+" + d;
  return `<a href="tel:${full}">${esc(full)}</a>`;
}
async function collectBookRows() {
  const accId = +($("book-acc").value || 0);
  const accName = accId ? (ACCS.find((a) => a.id === accId) || {}).name : "";
  const [b, ads] = await Promise.all([
    api(`/api/bookings?account_id=${accId}&limit=100000`),
    api("/api/ads/report").catch(() => ({ clients: [] }))]);
  const rows = b.recent.map((x) => ({ date: (x.created_at || "").slice(0, 10), name: x.client_name, phone: x.phone,
    page: x.account, from: x.source || "", visit: (x.start_at || "").slice(0, 16).replace("T", " "), service: x.service,
    status: "booked", how: x.created_by === "manual" ? "вручную" : "бот" }));
  (ads.clients || []).filter((c) => (c.booked || c.phone) && (!accName || c.page === accName)).forEach((c) => rows.push({
    date: c.date || "", name: c.name, phone: c.phone, page: c.page, from: c.ad, visit: "", service: "",
    status: c.booked ? "booked" : "phone", how: "реклама" }));
  rows.sort((x, y) => (y.date || "").localeCompare(x.date || ""));
  BOOK_ROWS = rows;
  return b;
}
function chipsHtml(cur, fn) {
  const n = (f) => BOOK_ROWS.filter((r) => f === "all" || r.status === f).length;
  return [["booked", "✅ Записаны"], ["phone", "📞 Телефон"], ["all", "Все"]].map(([f, t]) =>
    `<button class="chip ${cur === f ? "active" : ""}" onclick="${fn}('${f}')">${t} · ${n(f)}</button>`).join("");
}
function setBookFilter(f) { BOOK_FILTER = f; renderBookDays(); }
function renderBookDays() {
  $("book-chips").innerHTML = chipsHtml(BOOK_FILTER, "setBookFilter");
  const rows = BOOK_ROWS.filter((r) => BOOK_FILTER === "all" || r.status === BOOK_FILTER);
  if (!rows.length) { $("book-days").innerHTML = `<p class="muted">Пока никого.</p>`; return; }
  const days = {};
  rows.forEach((r) => (days[r.date] = days[r.date] || []).push(r));
  $("book-days").innerHTML = Object.entries(days).map(([d, rs]) => `<div class="day">
    <div class="day-head">${dayLabel(d)} <span>${rs.length}</span></div>
    ${rs.map((r) => `<div class="msg"><div>${STATUS_ICON[r.status]} <b><bdi>${esc(r.name || "Без имени")}</bdi></b>${r.phone ? " · " + telLink(r.phone) : ""}</div>
      <div class="muted">${esc(r.page)} · ${esc(fromLabel(r))}${r.service ? " · " + esc(r.service) : ""}${r.visit ? " · визит " + esc(r.visit) : ""}</div></div>`).join("")}
  </div>`).join("");
}
function setSheetFilter(f) { SHEET_FILTER = f; renderSheet(); }
function renderSheet() {
  const rows = BOOK_ROWS.filter((r) => SHEET_FILTER === "all" || r.status === SHEET_FILTER);
  $("sheet-chips").innerHTML = chipsHtml(SHEET_FILTER, "setSheetFilter");
  $("sheet-sub").textContent = `${$("book-acc").selectedOptions[0]?.textContent || ""} · строк: ${rows.length}`;
  $("sheet-table").innerHTML = `<thead><tr><th>Дата</th><th>Клиент</th><th>Телефон</th><th>Страница</th><th>Откуда пришёл</th><th>Статус</th><th>Визит</th></tr></thead>
    <tbody>${rows.map((r) => `<tr><td>${esc((r.date || "").split("-").reverse().join("."))}</td><td><bdi>${esc(r.name)}</bdi></td>
      <td>${telLink(r.phone)}</td><td>${esc(r.page)}</td><td>${esc(fromLabel(r))}</td>
      <td>${STATUS_ICON[r.status]} ${STATUS_TXT[r.status]}</td><td>${esc(r.visit)}</td></tr>`).join("")}</tbody>`;
}
async function openTable() {
  if (!BOOK_ROWS.length) await collectBookRows();
  renderSheet();
  $("sheet").classList.remove("hidden");
  document.body.style.overflow = "hidden";
}
function closeTable() { $("sheet").classList.add("hidden"); document.body.style.overflow = ""; }

async function loadBookings() {
  const r = await collectBookRows();
  renderBookDays();
  $("book-kpis").innerHTML = [["Всего", r.total], ["Записал бот", r.by_bot], ["Через голосовые", r.via_voice]]
    .map(([k, v]) => `<div class="kpi"><b>${num(v)}</b><span>${k}</span></div>`).join("");
  $("book-since").textContent = r.automation_start ? `Автоматизация записывает с ${r.automation_start.slice(0, 10)}` : "";
  // Публикации и объявления: записи бота + клиенты из переписок (реклама и «написал сам»)
  const pubs = {};
  r.by_publication.forEach((p) => { pubs[p.account + "|" + p.label] = { page: p.account, label: p.label, booked: p.count, phone: 0, voice: p.voice, url: p.url, names: [] }; });
  BOOK_ROWS.filter((x) => x.how === "реклама").forEach((x) => {
    const k = x.page + "|" + fromLabel(x);
    const g = pubs[k] = pubs[k] || { page: x.page, label: fromLabel(x), booked: 0, phone: 0, voice: 0, url: "", names: [] };
    g[x.status === "booked" ? "booked" : "phone"]++;
    g.names.push(x);
  });
  const list = Object.values(pubs).sort((a, b) => b.booked - a.booked || b.phone - a.phone);
  $("book-pubs").innerHTML = list.length ? list.map((p) => `<details class="msg"><summary>
      Записались: <b>${p.booked}</b>${p.phone ? ` · 📞 телефон: ${p.phone}` : ""}<br>
      <span class="muted">${esc(p.page)} · ${esc(p.label)}${p.voice ? ` · голосом: ${p.voice}` : ""}</span></summary>
      ${p.names.map((x) => `<div>${STATUS_ICON[x.status]} <bdi>${esc(x.name)}</bdi> — ${esc((x.date || "").split("-").reverse().slice(0, 2).join("."))}${x.phone ? " · " + telLink(x.phone) : ""}</div>`).join("")}
      ${p.url ? `<a href="${esc(p.url)}" target="_blank" style="font-size:13px">Открыть публикацию</a>` : ""}</details>`).join("")
    : `<p class="muted">Записей пока нет.</p>`;
  $("book-list").innerHTML = r.recent.slice(0, 50).map((b) => `<div class="msg">
    <div>👤 ${esc(b.client_name)} ${esc(b.phone)} · ${esc(b.service)}</div>
    <div class="muted">📅 ${new Date(b.start_at).toLocaleString("ru-RU", { dateStyle: "short", timeStyle: "short" })} · ${esc(b.account)} · ${esc(b.source)} ${b.via_voice ? "· 🎤" : ""} ${b.created_by === "manual" ? "· вручную" : ""}</div>
    <button class="small danger" data-admin style="margin-top:6px" onclick="cancelBooking(${b.id})">Отменить</button></div>`).join("") || `<p class="muted">—</p>`;
}
async function cancelBooking(id) { if (confirm("Отменить запись?")) { await api(`/api/bookings/${id}`, { method: "DELETE" }); loadBookings(); } }
async function addBooking() {
  await api("/api/bookings", json("POST", { account_id: +$("mb-acc").value, client_name: $("mb-name").value, phone: $("mb-phone").value,
    service: $("mb-service").value, start: $("mb-start").value, source_kind: $("mb-kind").value, source_title: $("mb-title").value }));
  toast("Записано"); ["mb-name", "mb-phone", "mb-service", "mb-title"].forEach((i) => ($(i).value = "")); loadBookings();
}
async function downloadCsv() {
  const r = await fetch(`/api/bookings.csv?account_id=${$("book-acc").value || 0}`, { headers: { "X-Password": PASS } });
  const url = URL.createObjectURL(await r.blob());
  const a = document.createElement("a"); a.href = url; a.download = "zapisi.csv"; a.click();
}

// ---------- Страницы ----------
let ACCS = [];
const PAGE_FIELDS = [["name", "Название (например perm.men)"], ["ig_user_id", "Instagram ID"], ["token", "Токен доступа"],
  ["topic", "О чём страница (для подбора видео)"], ["keywords", "Ключевые слова (через запятую)"],
  ["hashtags", "Хэштеги (через пробел)"], ["caption_style", "Стиль подписей"]];
const BOOK_FIELDS = [["address", "Адрес салона"], ["manager_tg", "Менеджер в Telegram (@ник)"],
  ["calendar_id", "Google Календарь: ID (по желанию)"], ["work_start", "Работаем с", "time"], ["work_end", "до", "time"],
  ["work_days", "Рабочие дни (1=пн … 7=вс, через запятую)"]];
async function loadAccounts() {
  ACCS = await api("/api/accounts");
  const opts = ACCS.map((a) => `<option value="${a.id}">${esc(a.name)}</option>`).join("");
  $("acc").innerHTML = opts || `<option value="0">— сначала добавьте страницу в ⚙︎ —</option>`;
  $("stats-acc").innerHTML = `<option value="0">Все страницы</option>` + opts;
  $("book-acc").innerHTML = `<option value="0">Все страницы</option>` + opts;
  $("mb-acc").innerHTML = opts;
}
function renderPages() {
  $("pages").innerHTML = ACCS.map((a, i) => `<details class="rule" ${a.id ? "" : "open"}>
    <summary><b>${esc(a.name || "Новая страница")}</b> ${a.token ? "✅" : "⚪️"} · ${a.window_start}–${a.window_end}, шаг ${a.interval_min} мин</summary>
    ${PAGE_FIELDS.map(([k, l]) => `<label class="muted">${l}</label><input data-p="${i}" data-k="${k}" value="${esc(a[k] ?? "")}">`).join("")}
    <div class="colors">
      <div><label class="muted">Окно с</label><input type="time" data-p="${i}" data-k="window_start" value="${a.window_start}"></div>
      <div><label class="muted">до</label><input type="time" data-p="${i}" data-k="window_end" value="${a.window_end}"></div>
    </div>
    <label class="muted">Шаг (минут между публикациями)</label><input type="number" min="5" data-p="${i}" data-k="interval_min" value="${a.interval_min}">
    <label class="row"><input type="checkbox" data-p="${i}" data-k="enabled" ${a.enabled ? "checked" : ""}> Включена</label>
    <h2 style="margin-top:14px">📅 Запись клиентов</h2>
    <label class="row"><input type="checkbox" data-p="${i}" data-k="booking_enabled" ${a.booking_enabled !== 0 ? "checked" : ""}> Бот записывает клиентов из директа</label>
    <label class="muted">Услуги — по строке: «Название — минут — цена»</label>
    <textarea rows="3" data-p="${i}" data-k="services" placeholder="Химия — 120 — 1 500 000 сум">${esc(a.services || "")}</textarea>
    ${BOOK_FIELDS.map(([k, l, t]) => `<label class="muted">${l}</label><input ${t ? `type="${t}"` : ""} data-p="${i}" data-k="${k}" value="${esc(a[k] ?? "")}">`).join("")}
    <button class="small" onclick="savePage(${i})">Сохранить</button>
    ${a.id ? `<button class="small ghost" onclick="connectPage(${a.id})">🔗 ${a.token ? "Переподключить" : "Подключить"} Instagram</button>` : ""}
    ${a.id ? `<button class="small danger" onclick="delPage(${a.id})">Удалить</button>` : ""}
  </details>`).join("") || `<p class="muted">Страниц пока нет.</p>`;
}
function addPage() { ACCS.push({ name: "", window_start: "09:00", window_end: "22:00", interval_min: 60, enabled: 1, booking_enabled: 1, work_start: "10:00", work_end: "20:00", work_days: "1,2,3,4,5,6" }); renderPages(); }
async function savePage(i) {
  const a = { id: ACCS[i].id };
  document.querySelectorAll(`[data-p="${i}"]`).forEach((el) => (a[el.dataset.k] = el.type === "checkbox" ? (el.checked ? 1 : 0) : el.value));
  a.interval_min = parseInt(a.interval_min) || 60;
  await api("/api/accounts", json("PUT", a));
  toast("Страница сохранена");
  await loadAccounts(); renderPages(); start();
}
async function connectPage(id) {
  const r = await api(`/api/accounts/${id}/connect`, { method: "POST" });
  location.href = r.url;
}
async function delPage(id) { if (confirm("Удалить страницу?")) { await api(`/api/accounts/${id}`, { method: "DELETE" }); await loadAccounts(); renderPages(); } }

// ---------- Наблюдатели ----------
async function loadViewers() {
  const vs = await api("/api/viewers");
  $("viewers").innerHTML = vs.map((v) => `<div class="msg">
    <div><b>${esc(v.name)}</b> · страницы: ${esc(v.pages ? v.pages_names.join(", ") : "все")}</div>
    <div class="muted">Пароль для входа в панель:</div><div class="copy">${esc(v.password)}</div>
    <div class="muted">Ссылка-коннектор для его Claude (Настройки → Коннекторы → Добавить свой коннектор):</div>
    <div class="copy">${esc(v.mcp_url)}</div>
    <button class="small" onclick="copyText('${esc(v.mcp_url)}')">Скопировать ссылку</button>
    <button class="small danger" onclick="delViewer(${v.id})">Удалить</button></div>`).join("") || `<p class="muted">Пока никого.</p>`;
  const accs = await api("/api/accounts");
  $("v-pages").innerHTML = `<p class="muted">Какие страницы показывать (ничего не отмечено — все):</p>` +
    accs.map((a) => `<label class="row"><input type="checkbox" data-vp="${a.id}"> ${esc(a.name)}</label>`).join("");
}
async function addViewer() {
  if (!$("v-name").value.trim()) { toast("Впишите имя наблюдателя"); $("v-name").focus(); return; }
  const pages = [...document.querySelectorAll("[data-vp]:checked")].map((el) => +el.dataset.vp);
  await api("/api/viewers", json("POST", { name: $("v-name").value, pages }));
  $("v-name").value = ""; toast("Наблюдатель добавлен"); loadViewers();
}
async function delViewer(id) { if (confirm("Удалить наблюдателя? Его пароль и ссылка перестанут работать.")) { await api(`/api/viewers/${id}`, { method: "DELETE" }); loadViewers(); } }
function copyText(t) { try { navigator.clipboard.writeText(t); toast("Скопировано"); } catch (e) { toast("Скопируйте вручную"); } }

// ---------- Навигация и вход ----------
document.querySelectorAll("nav button").forEach((b) => b.addEventListener("click", () => {
  document.querySelectorAll("nav button").forEach((x) => x.classList.toggle("active", x === b));
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("hidden", t.id !== `tab-${b.dataset.tab}`));
  if (b.dataset.tab === "dm") loadMessages();
  if (b.dataset.tab === "stats") { loadStats(); loadAds(); }
  if (b.dataset.tab === "bookings") loadBookings();
  if (b.dataset.tab === "settings") { loadSettings(); loadAccounts().then(renderPages); loadViewers(); }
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
    $("status").textContent = s.pages ? `● Страниц: ${s.pages_connected}/${s.pages}` : "○ Instagram не подключён";
    $("status").onclick = () => s.role === "admin" && document.querySelector('nav button[data-tab="settings"]').click();
    document.body.classList.toggle("viewer", s.role === "viewer");
    if (s.role === "viewer") $("tagline").textContent = `👀 ${s.viewer_name} · только просмотр`;
    $("login").classList.add("hidden");
    $("app").classList.remove("hidden");
    loadAccounts(); loadPosts();
    if (s.role === "admin") loadRules(); else loadMessages();
  } catch (e) {}
}
const d = new Date(Date.now() + 3600e3);
$("when").value = new Date(d - d.getTimezoneOffset() * 60e3).toISOString().slice(0, 16);
loadTheme();
start();
(() => {
  const q = new URLSearchParams(location.search);
  if (q.get("connected")) toast(`✅ Подключено: ${q.get("connected")}`);
  if (q.get("connect_error")) toast(`⚠️ ${q.get("connect_error")}`);
  if (q.toString()) history.replaceState(null, "", "/");
})();
setInterval(() => { if (!$("app").classList.contains("hidden")) loadPosts(); }, 30000);
