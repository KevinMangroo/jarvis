// JARVIS dashboard. Jamaica, Queens (11434).
const LAT = 40.676, LON = -73.776, TZ = "America/New_York";
const $ = id => document.getElementById(id);
const SVGNS = "http://www.w3.org/2000/svg";

const prefs = { mode: "auto", brightness: 100, night_brightness: 60, mail_images: true };
let theme = null;          // "day" | "night" actually shown
let weather = null;        // last good Open-Meteo response
let lastExchange = null;   // { you, reply, at }

// ---------- helpers ----------
function el(tag, attrs = {}, parent) {
  const e = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  if (parent) parent.appendChild(e);
  return e;
}
const rand = (a, b) => a + Math.random() * (b - a);
const fmtTime = d => d.toLocaleTimeString("en-US", { timeZone: TZ, hour: "numeric", minute: "2-digit" });

async function api(path, opts) {
  const r = await fetch(path, opts);
  if (!r.ok) throw new Error(path + " " + r.status);
  return r.json();
}

// ---------- scene setup (once) ----------
function buildScene() {
  const stars = $("stars");
  for (let i = 0; i < 90; i++) {
    const c = el("circle", { cx: rand(0, 1024), cy: rand(0, 360), r: rand(0.6, 1.8) }, stars);
    c.style.animationDelay = rand(0, 4) + "s";
    c.style.animationDuration = rand(3, 6) + "s";
  }

  // Lakeside: pine shores (inside #land so the lake reflects them)
  const pines = $("pines");
  const pine = (x, y, s) => {
    const g = el("g", { transform: `translate(${x} ${y}) scale(${s})` }, pines);
    el("path", { class: "pine", d: "M0,-90 L22,-50 L12,-50 L30,-20 L16,-20 L34,0 L-34,0 L-16,-20 L-30,-20 L-12,-50 L-22,-50Z" }, g);
    el("path", { class: "pine-lit", d: "M0,-90 L22,-50 L12,-50 L30,-20 L16,-20 L34,0 L0,0Z" }, g);
  };
  for (let x = 10; x < 300; x += rand(20, 30)) pine(x, 426, rand(0.45, 0.78));
  for (let x = 760; x < 1030; x += rand(20, 28)) if (Math.abs(x - 872) > 26) pine(x, 426, rand(0.45, 0.72));

  // chimney smoke from the cabin
  for (let i = 0; i < 3; i++) {
    const c = el("circle", { class: "puff", cx: 883, cy: 372, r: 4 }, $("chimney"));
    c.style.animationDelay = -i * 1.6 + "s";
  }
  // water: drifting shimmer lines, sun sparkles, moon streak, ripples
  for (let i = 0; i < 14; i++) {
    const r = el("rect", { x: rand(0, 980), y: rand(434, 590), width: rand(40, 130), height: 2, rx: 1 }, $("shimmer"));
    r.style.animationDuration = rand(5, 9) + "s"; r.style.animationDelay = -rand(0, 8) + "s";
  }
  for (let i = 0; i < 10; i++) {
    const x = rand(-70, 70), y = rand(440, 540);
    const s = el("path", { d: `M${x},${y} l3,-6 l3,6 l-3,6Z` }, $("sunStreak"));
    s.style.animationDuration = rand(1.6, 3) + "s"; s.style.animationDelay = -rand(0, 3) + "s";
  }
  for (let k = 0; k < 16; k++) {
    const w = rand(10, 26);
    const r = el("rect", { x: rand(-10, 10) - w / 2, y: 432 + k * 10, width: w, height: 3, rx: 1.5, opacity: (0.7 - k * 0.035).toFixed(2) }, $("moonStreak"));
    r.style.animationDelay = -rand(0, 5) + "s";
  }
  [[180, 524, 0], [960, 566, -2.2], [520, 590, -1.1]].forEach(([x, y, d]) => {
    const e = el("ellipse", { cx: x, cy: y, rx: 18, ry: 5 }, $("ripples"));
    e.style.animationDelay = d + "s";
  });

  const ff = $("fireflies");
  for (let i = 0; i < 18; i++) {
    const left = i % 2 === 0;
    const c = el("circle", { cx: left ? rand(10, 300) : rand(760, 1010), cy: rand(360, 428), r: rand(3, 5), fill: "url(#firefly)" }, ff);
    c.style.animationDelay = rand(0, 9) + "s";
    c.style.animationDuration = rand(7, 12) + "s";
  }

  const petals = document.querySelector("#bloom .petals");
  for (let i = 0; i < 8; i++) {
    const p = el("ellipse", { class: "petal", cx: 0, cy: -52, rx: 24, ry: 50 }, petals);
    p.style.setProperty("--a", i * 45 + "deg");
  }
  for (let i = 0; i < 8; i++) {
    const p = el("ellipse", { class: "petal inner", cx: 0, cy: -34, rx: 16, ry: 32 }, petals);
    p.style.setProperty("--a", i * 45 + 22.5 + "deg");
  }
}

function setClouds(count, grey) {
  const g = $("clouds");
  g.innerHTML = "";
  for (let i = 0; i < count; i++) {
    const y = rand(60, 260), s = rand(0.7, 1.4);
    const cloud = el("g", { class: "cloud", opacity: grey ? 0.9 : rand(0.55, 0.85) }, g);
    [[0, 0, 38], [34, -14, 30], [62, 2, 34], [30, 10, 34]].forEach(([dx, dy, r]) =>
      el("circle", { cx: dx * s, cy: y + dy * s, r: r * s }, cloud));
    cloud.style.animationDuration = rand(140, 240) + "s";
    cloud.style.animationDelay = -rand(0, 240) + "s";
  }
}

function setPrecip(kind) {
  const box = $("precip");
  if (box.dataset.kind === kind) return;
  box.dataset.kind = kind;
  box.className = kind;
  box.innerHTML = "";
  if (!kind) return;
  const n = kind === "rain" ? 70 : 45;
  for (let i = 0; i < n; i++) {
    const d = document.createElement("i");
    d.style.left = rand(0, 1060) + "px";
    d.style.animationDuration = (kind === "rain" ? rand(0.7, 1.2) : rand(6, 11)) + "s";
    d.style.animationDelay = -rand(0, 10) + "s";
    box.appendChild(d);
  }
}

// ---------- sky: theme, sun, moon ----------
function skyState(now) {
  const today = Astro.sunTimes(now, LAT, LON);
  const isDay = now >= today.sunrise && now < today.sunset;
  let start, end;
  if (isDay) { start = today.sunrise; end = today.sunset; }
  else if (now >= today.sunset) { start = today.sunset; end = Astro.sunTimes(new Date(+now + 86400000), LAT, LON).sunrise; }
  else { start = Astro.sunTimes(new Date(+now - 86400000), LAT, LON).sunset; end = today.sunrise; }
  return { isDay, progress: (now - start) / (end - start), sunrise: today.sunrise, sunset: today.sunset, nextChange: end };
}

function arc(progress) {
  // Drifts left to right through the open sky between the clock and the bloom,
  // rising to a peak midway, so the sun and moon are never hidden behind a panel.
  const p = Math.min(1, Math.max(0, progress));
  return { x: 490 + 130 * p, y: 150 - Math.sin(Math.PI * p) * 75 };
}

function updateSky() {
  const now = new Date();
  const s = skyState(now);
  const want = prefs.mode === "auto" ? (s.isDay ? "day" : "night") : prefs.mode;
  if (want !== theme) {
    theme = want;
    document.body.classList.remove("theme-day", "theme-night");
    document.body.classList.add("theme-" + theme);
    applyBrightness();
    if (weather) renderWeather();   // icons differ day/night
  }

  // Sun follows the real day; when Day is forced at night, park it high.
  const sp = arc(s.isDay ? s.progress : 0.62);
  $("sun").setAttribute("transform", `translate(${sp.x} ${sp.y})`);
  const mp = arc(!s.isDay ? s.progress : 0.68);
  $("moon").setAttribute("transform", `translate(${mp.x} ${mp.y})`);

  const m = Astro.moonPhase(now);
  $("moonLit").setAttribute("d", m.illumination < 0.01 ? "" : Astro.moonPath(m.fraction, 38));
  $("sunStreak").setAttribute("transform", `translate(${sp.x} 0)`);
  $("moonStreak").setAttribute("transform", `translate(${mp.x} 0)`);
  $("moonStreak").style.opacity = Math.max(0.15, m.illumination).toFixed(2);

  const pct = Math.round(m.illumination * 100);
  $("sky-line").textContent = theme === "night"
    ? `${m.name} · ${pct}% lit · sunrise ${fmtTime(s.isDay ? s.sunrise : s.nextChange)}`
    : `Sunset ${fmtTime(s.sunset)} · ${m.name}`;
}

// ---------- sky life ----------
function spawnBirds() {
  if (theme !== "day" || document.hidden) return;
  const flock = el("g", { class: "flock" }, $("birds"));
  const y = rand(50, 190), n = 2 + Math.floor(rand(0, 3)), dir = Math.random() < 0.5 ? 1 : -1;
  flock.style.setProperty("--from", (dir > 0 ? -90 : 1110) + "px");
  flock.style.setProperty("--to", (dir > 0 ? 1110 : -90) + "px");
  flock.style.animationDuration = rand(22, 34) + "s";
  for (let i = 0; i < n; i++) {
    const holder = el("g", { transform: `translate(${-i * rand(24, 36) * dir} ${y + rand(-14, 14)}) scale(${rand(0.7, 1.1)})` }, flock);
    const wing = el("path", { class: "bird", d: "M-9 0 Q-4.5 -6 0 0 Q4.5 -6 9 0" }, holder);
    wing.style.animationDelay = -rand(0, 0.6) + "s";
  }
  setTimeout(() => flock.remove(), 36000);
}

function shootingStar() {
  if (theme !== "night" || document.hidden) return;
  const x = rand(220, 880), y = rand(20, 150);
  const s = el("line", { class: "shoot", x1: x, y1: y, x2: x + 64, y2: y + 24 }, $("stars"));
  setTimeout(() => s.remove(), 1500);
}

function skyLife() {
  const loop = (fn, lo, hi) => { const go = () => { fn(); setTimeout(go, rand(lo, hi) * 1000); }; setTimeout(go, rand(6, 14) * 1000); };
  loop(spawnBirds, 35, 80);
  loop(shootingStar, 25, 60);
}

// ---------- clock ----------
function updateClock() {
  const now = new Date();
  const [hm, ap] = fmtTime(now).split(" ");
  const [h, m] = hm.split(":");
  const c = $("clock");
  if (!c.dataset.built) {
    c.innerHTML = '<span id="c-h"></span><span id="c-colon">:</span><span id="c-m"></span><small id="c-ap"></small>';
    c.dataset.built = "1";
  }
  if ($("c-h").textContent !== h) $("c-h").textContent = h;
  if ($("c-m").textContent !== m) {            // minute changed: little tick-over animation
    const cm = $("c-m");
    cm.textContent = m;
    cm.classList.remove("tick"); void cm.offsetWidth; cm.classList.add("tick");
  }
  $("c-ap").textContent = ap;
  $("date").textContent = now.toLocaleDateString("en-US", { timeZone: TZ, weekday: "long", month: "long", day: "numeric" });
}

// ---------- weather ----------
const WX = c =>
  c === 0 ? ["clear", "Clear"] : c <= 2 ? ["partly", c === 1 ? "Mostly clear" : "Partly cloudy"] :
  c === 3 ? ["cloud", "Overcast"] : c <= 48 ? ["fog", "Fog"] : c <= 57 ? ["rain", "Drizzle"] :
  c <= 67 ? ["rain", "Rain"] : c <= 77 ? ["snow", "Snow"] : c <= 82 ? ["rain", "Showers"] :
  c <= 86 ? ["snow", "Snow showers"] : ["storm", "Thunderstorm"];

function icon(kind, night) {
  const sun = '<circle class="sunfill" cx="24" cy="24" r="9"/><g>' +
    [0, 45, 90, 135, 180, 225, 270, 315].map(a => `<line x1="24" y1="8" x2="24" y2="4" transform="rotate(${a} 24 24)"/>`).join("") + "</g>";
  const moon = '<path class="moonfill" d="M30 10a13 13 0 1 0 8 22a11 11 0 1 1 -8 -22z"/>';
  const cloud = (x = 0, y = 0) => `<path class="cloudfill" transform="translate(${x} ${y})" d="M14 36h22a8 8 0 0 0 0-16a11 11 0 0 0-21-2a8 8 0 0 0-1 18z"/>`;
  const body = {
    clear: night ? moon : sun,
    partly: `<g transform="translate(-6 -6) scale(.8)">${night ? moon : sun}</g>${cloud(2, 4)}`,
    cloud: cloud(0, 2),
    fog: `${cloud(0, -4)}<line x1="10" y1="40" x2="38" y2="40"/><line x1="14" y1="45" x2="34" y2="45"/>`,
    rain: `${cloud(0, -4)}<line class="drop" x1="17" y1="38" x2="15" y2="44"/><line class="drop" x1="25" y1="38" x2="23" y2="44"/><line class="drop" x1="33" y1="38" x2="31" y2="44"/>`,
    snow: `${cloud(0, -4)}<circle cx="17" cy="41" r="1.6"/><circle cx="25" cy="44" r="1.6"/><circle cx="33" cy="41" r="1.6"/>`,
    storm: `${cloud(0, -4)}<path class="bolt" d="M25 34l-5 8h5l-3 7l8-10h-5l3-5z"/>`,
  }[kind];
  return `<svg class="ic" viewBox="0 0 48 48">${body}</svg>`;
}

async function fetchWeather() {
  const url = "https://api.open-meteo.com/v1/forecast?latitude=" + LAT + "&longitude=" + LON +
    "&current=temperature_2m,apparent_temperature,weather_code,wind_speed_10m,relative_humidity_2m,cloud_cover" +
    "&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max" +
    "&temperature_unit=fahrenheit&wind_speed_unit=mph&timezone=" + encodeURIComponent(TZ) + "&forecast_days=4";
  try {
    const r = await fetch(url);
    if (!r.ok) throw new Error(r.status);
    weather = await r.json();
    weather.fetchedAt = Date.now();
    renderWeather();
  } catch (e) {
    if (!weather) $("wx-cond").textContent = "Weather unavailable";
  }
}

function renderWeather() {
  const c = weather.current, d = weather.daily, night = theme === "night";
  const [kind, label] = WX(c.weather_code);
  $("wx-icon").innerHTML = icon(kind, night);
  $("wx-temp").textContent = Math.round(c.temperature_2m) + "°";
  $("wx-cond").textContent = label;
  $("wx-extra").textContent = `Feels ${Math.round(c.apparent_temperature)}° · ` +
    `H ${Math.round(d.temperature_2m_max[0])}° L ${Math.round(d.temperature_2m_min[0])}° · ` +
    `${Math.round(c.wind_speed_10m)} mph`;
  $("wx-days").innerHTML = [1, 2, 3].map(i => {
    const day = new Date(d.time[i] + "T12:00:00").toLocaleDateString("en-US", { weekday: "short" });
    const rain = d.precipitation_probability_max[i];
    return `<div class="wx-day"><b>${day}</b>${icon(WX(d.weather_code[i])[0], false)}` +
      `<span>${Math.round(d.temperature_2m_max[i])}° <em>${Math.round(d.temperature_2m_min[i])}°</em></span>` +
      `${rain >= 30 ? `<span><em> · ${rain}%</em></span>` : ""}</div>`;
  }).join("");

  // Scene follows the weather
  const cover = c.cloud_cover ?? 30;
  const grey = ["cloud", "rain", "storm", "snow", "fog"].includes(kind);
  setClouds(cover < 15 ? 1 : cover < 50 ? 3 : cover < 85 ? 5 : 7, grey);
  document.body.classList.toggle("wx-grey", grey);
  setPrecip(kind === "rain" || kind === "storm" ? "rain" : kind === "snow" ? "snow" : "");
}

// ---------- today: calendar, email, alerts, reminders ----------
const ICONS = {
  cal: '<svg viewBox="0 0 24 24"><rect x="3" y="5" width="18" height="16" rx="3"/><path d="M3 10h18M8 3v4M16 3v4"/></svg>',
  mail: '<svg viewBox="0 0 24 24"><rect x="3" y="5" width="18" height="14" rx="3"/><path d="M3 7l9 6 9-6"/></svg>',
  bell: '<svg viewBox="0 0 24 24"><path d="M6 16V11a6 6 0 0 1 12 0v5l2 2H4z"/><path d="M10 20a2 2 0 0 0 4 0"/></svg>',
  chat: '<svg viewBox="0 0 24 24"><path d="M4 5h16v11H9l-5 4z"/></svg>',
  warn: '<svg viewBox="0 0 24 24"><path d="M12 3l10 18H2z"/><path d="M12 10v5M12 18v.5"/></svg>',
  wifi: '<svg viewBox="0 0 24 24"><path d="M2 9a15 15 0 0 1 20 0M5 12.5a10 10 0 0 1 14 0M8.5 16a5 5 0 0 1 7 0"/><path d="M12 19.5v.5"/></svg>',
};
const esc = s => String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const row = (icon, bold, text, cls = "") =>
  `<div class="row ${cls}">${ICONS[icon]}${bold ? `<b>${esc(bold)}</b>` : ""}<span>${esc(text)}</span></div>`;

function dayLabel(iso) {
  const d = new Date(iso), t = new Date();
  const tomorrow = new Date(t); tomorrow.setDate(t.getDate() + 1);
  if (d.toDateString() === t.toDateString()) return "";
  if (d.toDateString() === tomorrow.toDateString()) return "Tmrw ";
  return d.toLocaleDateString("en-US", { weekday: "short" }) + " ";
}

async function pollToday() {
  let t;
  try { t = await api("/api/today"); } catch { return; }
  const rows = [];
  for (const a of (t.alerts && t.alerts.alerts) || []) rows.push(row("warn", "", a.event, "alert"));
  const cal = t.calendar || {}, mail = t.email || {};
  if (cal.ok === false && mail.ok === false && /connected/i.test(cal.error || "")) {
    rows.push(row("cal", "", "Connect Google for calendar and email", "muted"));
  } else {
    const events = (cal.events || []).slice(0, 2);
    if (cal.ok && !events.length) rows.push(row("cal", "", "Nothing on the calendar", "muted"));
    events.forEach(e => rows.push(row("cal", dayLabel(e.start) + e.time, e.title)));
    if (mail.ok) {
      const m = mail.messages || [];
      rows.push(m.length ? row("mail", `${mail.count} unread`, `${m[0].from}: ${m[0].subject}`)
                         : row("mail", "", "No new email", "muted"));
    }
  }
  for (const w of t.warnings || []) rows.unshift(row("warn", "", w, "alert"));
  const net = t.network || {};
  if (net.status === "down")
    rows.unshift(row("wifi", "Internet down", net.outage_since ? "since " + fmtTime(new Date(net.outage_since * 1000)) : "", "alert"));
  else if (net.status === "router") rows.unshift(row("wifi", "Wi-Fi", "Can't reach the router", "alert"));
  else if (net.status === "unstable") rows.unshift(row("wifi", "Internet", "Unstable: slow or dropping packets", "alert"));
  const nd = net.new_devices || [];
  if (nd.length) rows.unshift(row("wifi", nd.length > 1 ? `${nd.length} new devices` : "New device",
    (nd.length > 1 ? nd.map(d => d.name).join(", ") : `${nd[0].name} joined at ${nd[0].at}`), "alert newdev"));
  if (t.texts && t.texts.ok && t.texts.unread)
    rows.push(row("chat", `${t.texts.unread} text${t.texts.unread > 1 ? "s" : ""}`, (t.texts.from || []).join(", ")));
  const r = (t.reminders || [])[0];
  if (r) rows.push(row("bell", r.when.replace(/ today$/, ""), r.text));
  const box = $("today");
  box.innerHTML = rows.slice(0, 4).join("");
  const nr = box.querySelector(".newdev");
  if (nr) nr.onclick = () => goPage(pages.indexOf(netPage));
  box.classList.toggle("hidden", rows.length === 0);
}

// ---------- pages ----------
// Home, Messages, then one mail page per account group. Google accounts are their own group
// ("personal", "work"); Outlook lives inside Personal as a sub-tab, next to Gmail.
const OUTLOOK_GROUP = "personal";
const IDLE_HOME_MS = 90000;
let pageIndex = 0, lastTouch = Date.now();
const pages = [];       // { key, label, el, badge, onShow }
const mailPages = [];   // { group, label, accounts, account (active), el, loadedAt, selected, unread: {} }

const cap = s => s.replace(/^./, c => c.toUpperCase());
const groupOf = a => a === "outlook" ? OUTLOOK_GROUP : a.replace(/^google:/, "");
const subLabel = a => a === "outlook" ? "Outlook" : "Gmail";

function renderTabs() {
  const tabs = $("tabs");
  tabs.innerHTML = '<i id="tab-pill"></i>' + pages.map((p, i) =>
    `<button class="tab ${i === pageIndex ? "active" : ""}" data-page="${i}">${esc(p.label)}${p.badge ? `<span class="n">${p.badge}</span>` : ""}</button>`).join("");
  tabs.querySelectorAll(".tab").forEach(b => b.onclick = () => goPage(+b.dataset.page));
  movePill();
}

function movePill() {   // slide the highlight under the active tab
  const b = document.querySelector(`#tabs .tab[data-page="${pageIndex}"]`), pill = $("tab-pill");
  if (!b || !pill) return;
  pill.style.width = b.offsetWidth + "px";
  pill.style.transform = `translateX(${b.offsetLeft}px)`;
}

function setBadge(page, n) {
  if (!page || page.badge === n) return;
  const grew = n > (page.badge || 0);
  page.badge = n;
  const b = document.querySelector(`#tabs .tab[data-page="${pages.indexOf(page)}"]`);
  if (b) b.innerHTML = esc(page.label) + (n ? `<span class="n ${grew ? "pulse" : ""}">${n}</span>` : "");
  movePill();
}

function goPage(i) {
  document.querySelectorAll(".bub-video video").forEach(v => v.pause());
  const leaving = pages[pageIndex];
  if (leaving && leaving.onHide && leaving !== pages[Math.max(0, Math.min(pages.length - 1, i))]) leaving.onHide();
  pageIndex = Math.max(0, Math.min(pages.length - 1, i));
  $("pages").style.transform = `translateX(${-1024 * pageIndex}px)`;
  document.querySelectorAll("#tabs .tab").forEach((t, k) => t.classList.toggle("active", k === pageIndex));
  movePill();
  const p = pages[pageIndex];
  if (p && p.onShow) p.onShow();
}

// One Email page. Inside it, each account group (Personal, Work) has its own list + reader block;
// a Personal | Work switch picks which block shows, and Personal has a Gmail | Outlook switch.
let emailPage = null;
const emailState = { group: null };

function activeMail() { return mailPages.find(m => m.group === emailState.group); }

function showGroup(group) {
  emailState.group = group;
  mailPages.forEach(m => m.el.classList.toggle("hidden-block", m.group !== group));
  const mp = activeMail();
  if (mp && Date.now() - mp.loadedAt > 60000) loadMailList(mp);
  if (mp && mp.current) markMailSeen(mp, mp.selected);
  mailPages.forEach(showCounts);
  glanceMail(mp);
}

async function setupAccounts() {
  let res;
  try { res = await api("/api/accounts"); } catch { res = {}; }
  const accounts = res.accounts || [];
  // Mac not answering yet (e.g. restarting during a deploy): try again soon instead of in 10 minutes
  if (!accounts.length) { clearTimeout(setupAccounts.retry); setupAccounts.retry = setTimeout(setupAccounts, 15000); return; }
  const known = mailPages.flatMap(p => p.accounts).sort().join(",");
  if ([...accounts].sort().join(",") === known && mailPages.length) return;
  const groups = {};
  for (const a of accounts) (groups[groupOf(a)] ||= []).push(a);
  for (const g in groups) groups[g].sort((x, y) => (x === "outlook") - (y === "outlook"));   // Gmail before Outlook
  const order = Object.keys(groups).sort((x, y) => (y === "personal") - (x === "personal") || x.localeCompare(y));

  if (!emailPage) {
    const el = document.createElement("div");
    el.className = "page";
    $("pages").appendChild(el);
    emailPage = { key: "email", label: "Email", el, badge: 0,
                  onShow: () => { const mp = activeMail(); if (!mp) return;
                                  if (Date.now() - mp.loadedAt > 60000) loadMailList(mp);
                                  if (mp.current) markMailSeen(mp, mp.selected);
                                  glanceMail(mp); } };
    pages.push(emailPage);
  }
  mailPages.splice(0).forEach(p => p.el.remove());
  const groupSwitch = order.length > 1
    ? `<div class="gseg">${order.map(g => `<button data-group="${esc(g)}">${esc(cap(g))}<span class="n"></span></button>`).join("")}</div>`
    : `<h2></h2>`;
  order.forEach(group => {
    const accts = groups[group];
    const el = document.createElement("div");
    el.className = "mail";
    el.innerHTML = `<div class="mail-list glass"><div class="mail-head">${groupSwitch}<span class="count"></span></div>
        <div class="seg"></div>
        <div class="mail-items"><div class="mail-empty">Loading…</div></div></div>
      <div class="mail-read glass"><div class="mail-empty">Tap an email to read it.</div></div>`;
    const h2 = el.querySelector("h2");
    if (h2) h2.textContent = cap(group);
    el.querySelectorAll(".gseg button").forEach(b => b.onclick = () => showGroup(b.dataset.group));
    emailPage.el.appendChild(el);
    const mp = { group, label: cap(group), accounts: accts, account: accts[0], el, loadedAt: 0, selected: null,
                 unread: {}, ids: {}, page: emailPage };
    mailPages.push(mp);
    const seg = el.querySelector(".seg");
    if (accts.length > 1) {
      seg.innerHTML = accts.map(a => `<button data-acct="${esc(a)}">${subLabel(a)}<span class="n"></span></button>`).join("");
      seg.querySelectorAll("button").forEach(b => b.onclick = () => {
        if (mp.account === b.dataset.acct) return;
        mp.account = b.dataset.acct; mp.selected = null;
        mp.el.querySelector(".mail-read").innerHTML = '<div class="mail-empty">Tap an email to read it.</div>';
        loadMailList(mp);
      });
    } else seg.remove();
  });
  if (!order.includes(emailState.group)) emailState.group = order[0] || null;
  showGroup(emailState.group);
  renderTabs();
  goPage(Math.min(pageIndex, pages.length - 1));
  mailPages.forEach(refreshCounts);
}

// A video in a thread: preview frame + play button; tap to play in place.
function videoTile(v) {
  const box = document.createElement("div");
  box.className = "bub-video";
  if (v.poster) box.style.backgroundImage = `url("${v.poster}")`;
  box.innerHTML = '<div class="play"><svg viewBox="0 0 24 24"><path d="M8 5v14l11-7z"/></svg></div><div class="vnote"></div>';
  box.onclick = () => {
    if (box.querySelector("video")) return;
    box.classList.add("loading");
    box.querySelector(".vnote").textContent = "Preparing video…";
    const vid = document.createElement("video");
    vid.controls = true; vid.playsInline = true; vid.preload = "auto";
    vid.src = "/api/messages/video?id=" + v.id;
    vid.oncanplay = () => { box.classList.remove("loading"); box.classList.add("playing"); vid.play().catch(() => {}); };
    vid.onerror = async () => {
      box.classList.remove("loading");
      let msg = "Couldn't play this video";
      try { const r = await fetch(vid.src, { headers: { Range: "bytes=0-0" } }); if (!r.ok) msg = (await r.json()).error || msg; } catch {}
      box.querySelector(".vnote").textContent = msg;
      vid.remove();
    };
    box.appendChild(vid);
  };
  return box;
}
const videoPlaying = () => [...document.querySelectorAll(".bub-video video")].some(v => !v.paused && !v.ended);

// Opening something on the Pi clears its unread marker in JARVIS (the Mac remembers it).
async function markThreadSeen(id, lastId) {
  if (pages[pageIndex] !== msgPage) return;
  if (!lastId || msgState.seen[id] >= lastId) return;
  msgState.seen[id] = lastId;
  const item = msgPage.el.querySelector(`.conv[data-id="${id}"]`);
  if (item) { item.classList.remove("unread"); const n = item.querySelector(".unread-n"); if (n) n.remove(); }
  try { await fetch("/api/messages/seen", { method: "POST", headers: { "Content-Type": "application/json" },
                                            body: JSON.stringify({ id, last_id: lastId }) }); } catch {}
  msgState.sig = null;            // force the list to re-render with fresh counts
  refreshConversations(true); pollToday();
}

async function markMailSeen(mp, id) {
  // Only what's actually on screen counts: the first email opens in the background on load
  if (pages[pageIndex] !== emailPage || mp.group !== emailState.group || !id) return;
  const item = mp.el.querySelector(`.mail-item[data-id="${CSS.escape(id)}"]`);
  if (!item || !item.classList.contains("unread")) return;
  item.classList.remove("unread");
  mp.unread[mp.account] = Math.max(0, (mp.unread[mp.account] || 0) - 1);
  showCounts(mp);
  try { await fetch("/api/mail/seen", { method: "POST", headers: { "Content-Type": "application/json" },
                                        body: JSON.stringify({ account: mp.account, id }) }); } catch {}
  mp.sig = null; pollToday();
}

// ---------- Contents page: YouTube ----------
let contentPage = null;
const yt = { query: "", sig: "", playing: null };

function buildContentsPage() {
  const el = document.createElement("div");
  el.className = "page";
  el.innerHTML = `<div class="contents">
    <div class="yt glass">
      <div class="yt-head"><button class="yt-search"><span class="ico">⌕</span><span class="q">Search YouTube</span></button>
        <button class="btn yt-trend">Trending</button></div>
      <div class="yt-items"><div class="mail-empty">Loading…</div></div>
    </div></div>`;
  msgPage.el.after(el);
  contentPage = { key: "contents", label: "Contents", el, badge: 0, onShow: () => { if (!yt.sig) loadVideos(yt.query); } };
  pages.splice(pages.indexOf(msgPage) + 1, 0, contentPage);
  el.querySelector(".yt-search").onclick = () => openKeyboard(yt.query, q => loadVideos(q));
  el.querySelector(".yt-trend").onclick = () => loadVideos("");
}

async function loadVideos(q) {
  yt.query = q;
  contentPage.el.querySelector(".yt-search .q").textContent = q || "Search YouTube";
  contentPage.el.querySelector(".yt-search").classList.toggle("has", !!q);
  const box = contentPage.el.querySelector(".yt-items");
  box.innerHTML = '<div class="mail-empty">Loading…</div>';
  let r;
  try { r = await api("/api/youtube/search?q=" + encodeURIComponent(q) + "&limit=12"); }
  catch { r = { ok: false, error: "Dashboard server unreachable" }; }
  if (q !== yt.query) return;
  if (!r.ok) { box.innerHTML = `<div class="mail-empty">${esc(r.error || "YouTube unavailable")}</div>`; yt.sig = ""; return; }
  yt.sig = q + "|" + Date.now();
  box.innerHTML = (r.videos || []).map((v, i) => `<button class="vid" style="--i:${i}" data-id="${esc(v.id)}">
      <img src="${esc(v.thumb)}" alt="" loading="lazy"><span class="v-title">${esc(v.title)}</span>
      <span class="v-ch">${esc(v.channel)}</span></button>`).join("") || '<div class="mail-empty">No videos found.</div>';
  box.scrollTop = 0;
  box.querySelectorAll(".vid").forEach(b => b.onclick = () => {
    const v = r.videos.find(x => x.id === b.dataset.id); openPlayer(v.id, v.title);
  });
}

function openPlayer(id, title) {
  closePlayer();
  yt.playing = id;
  const p = document.createElement("div");
  p.id = "player";
  p.innerHTML = `<div class="p-bar"><span class="p-title">${esc(title || "")}</span><button class="btn p-close">Close</button></div>
    <iframe src="https://www.youtube-nocookie.com/embed/${encodeURIComponent(id)}?autoplay=1&playsinline=1&rel=0&modestbranding=1"
      allow="autoplay; encrypted-media; fullscreen; picture-in-picture" allowfullscreen referrerpolicy="strict-origin-when-cross-origin"></iframe>`;
  document.body.appendChild(p);
  p.querySelector(".p-close").onclick = closePlayer;
}
function closePlayer() { const p = $("player"); if (p) p.remove(); yt.playing = null; }

async function pollMedia() {   // play/stop commands given by voice ("Hey JARVIS, play ... on YouTube")
  let r;
  try { r = await api("/api/media/next"); } catch { return; }
  const c = r && r.command;
  if (!c) return;
  if (c.type === "stop") return closePlayer();
  if (c.type === "youtube") { goPage(pages.indexOf(contentPage)); openPlayer(c.id, c.title); }
}

function notice(text) {   // a toast without an app icon
  const t = document.createElement("div");
  t.className = "toast glass";
  t.innerHTML = `<div class="note-main"><div class="who">${esc(text)}</div></div>`;
  t.onclick = () => t.remove();
  $("toasts").appendChild(t);
  setTimeout(() => t.classList.add("out"), 6500);
  setTimeout(() => t.remove(), 7200);
}

// ---------- On-screen keyboard (the panel has no keyboard) ----------
function openKeyboard(initial, onDone, opts = {}) {
  closeKeyboard();
  let text = initial || "", caps = false;
  const k = document.createElement("div");
  k.id = "osk";
  k.className = "glass";
  const rows = ["1234567890", "qwertyuiop", "asdfghjkl'", "zxcvbnm,.-"];
  k.innerHTML = `<div class="osk-top"><div class="osk-text"></div><button class="btn osk-x">Cancel</button></div>
    ${rows.map(r => `<div class="osk-row">${[...r].map(c => `<button class="key" data-k="${esc(c)}">${esc(c)}</button>`).join("")}</div>`).join("")}
    <div class="osk-row"><button class="key wide" data-k="shift">⇧</button><button class="key space" data-k=" ">space</button>
      <button class="key wide" data-k="back">⌫</button><button class="key go" data-k="go">${esc(opts.go || "Search")}</button></div>`;
  document.body.appendChild(k);
  const show = () => { const t = k.querySelector(".osk-text");
    t.textContent = text || opts.placeholder || " "; t.classList.toggle("ph", !text && !!opts.placeholder);
    k.querySelectorAll(".key[data-k]").forEach(b => { if (b.dataset.k.length === 1 && b.dataset.k !== " ") b.textContent = caps ? b.dataset.k.toUpperCase() : b.dataset.k; });
    k.querySelector('[data-k="shift"]').classList.toggle("on", caps); };
  show();
  if (opts.caps) caps = true, show();
  k.querySelector(".osk-x").onclick = closeKeyboard;
  k.querySelectorAll(".key").forEach(b => b.onpointerdown = e => {
    e.preventDefault();
    const c = b.dataset.k;
    if (c === "shift") caps = !caps;
    else if (c === "back") text = text.slice(0, -1);
    else if (c === "go") { closeKeyboard(); onDone(text.trim()); return; }
    else { text += caps ? c.toUpperCase() : c; caps = !!opts.caps; }
    show();
  });
}
function closeKeyboard() { const k = $("osk"); if (k) k.remove(); }

// ---------- Stocks page: watchlist/holdings, today's line, news ----------
let stockPage = null;
const stk = { sel: "", data: null, sig: "" };
const money = (v, sign) => v === null || v === undefined ? "–"
  : (sign && v > 0 ? "+" : v < 0 ? "−" : "") + "$" + Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const pctTxt = v => v === null || v === undefined ? "–" : (v > 0 ? "+" : v < 0 ? "−" : "") + Math.abs(v).toFixed(2) + "%";
const updown = v => v > 0 ? "up" : v < 0 ? "down" : "flat";
const MARKET = { open: "Market open", pre: "Pre-market", after: "After hours", closed: "Market closed" };

function buildStocksPage() {
  const el = document.createElement("div");
  el.className = "page";
  el.innerHTML = `<div class="stocks">
    <div class="glass stk-left">
      <div class="stk-head"><div class="stk-total"><span class="tv">Watchlist</span><span class="tc"></span></div>
        <span class="mkt"></span><button class="btn stk-add">+ Add</button></div>
      <div class="stk-list mail-items"><div class="mail-empty">Loading…</div></div>
    </div>
    <div class="glass stk-news"><div class="stk-news-head"><b class="nt">Market news</b><button class="btn stk-all off">All news</button></div>
      <div class="news-list mail-items"></div></div></div>`;
  netPage.el.after(el);
  stockPage = { key: "stocks", label: "Stocks", el, badge: 0, onShow: () => loadStocks() };
  pages.splice(pages.indexOf(netPage) + 1, 0, stockPage);
  el.querySelector(".stk-add").onclick = addStockFlow;
  el.querySelector(".stk-all").onclick = () => { stk.sel = ""; loadStocks(); };
}

function sparkline(points, prev) {
  if (!points || points.length < 2) return '<svg class="spark" viewBox="0 0 100 30"></svg>';
  const vals = prev ? [...points, prev] : points, lo = Math.min(...vals), hi = Math.max(...vals), span = hi - lo || 1;
  const y = v => 28 - (v - lo) / span * 26;
  const d = points.map((v, i) => `${i ? "L" : "M"}${(i / (points.length - 1) * 100).toFixed(1)},${y(v).toFixed(1)}`).join("");
  const base = prev ? `<line x1="0" x2="100" y1="${y(prev).toFixed(1)}" y2="${y(prev).toFixed(1)}" class="base"/>` : "";
  return `<svg class="spark ${updown(points[points.length - 1] - (prev || points[0]))}" viewBox="0 0 100 30" preserveAspectRatio="none">${base}<path d="${d}"/></svg>`;
}

async function loadStocks() {
  let d;
  try { d = await api("/api/stocks?symbol=" + encodeURIComponent(stk.sel)); }
  catch { d = { ok: false, error: "Dashboard server unreachable" }; }
  const e = stockPage.el;
  if (!d.ok) { e.querySelector(".stk-list").innerHTML = `<div class="mail-empty">${esc(d.error || "Stocks unavailable")}</div>`; return; }
  stk.data = d;
  if (!d.configured) {
    e.querySelector(".stk-list").innerHTML = '<div class="mail-empty">Add FINNHUB_API_KEY to mac/.env to turn on stocks.</div>';
    return;
  }
  e.querySelector(".mkt").textContent = MARKET[d.market] || "";
  e.querySelector(".mkt").className = "mkt m-" + d.market;
  const t = d.total;
  e.querySelector(".tv").textContent = t ? money(t.value) : `Watchlist · ${d.holdings.length}`;
  e.querySelector(".tc").innerHTML = t
    ? `<span class="${updown(t.day_change)}">${money(t.day_change, true)} (${pctTxt(t.day_pct)}) today</span>`
      + (t.gain !== null ? ` <span class="${updown(t.gain)}">· ${money(t.gain, true)} (${pctTxt(t.gain_pct)}) total</span>` : "")
    : (d.error ? esc(d.error) : "Add shares to see your portfolio value");
  const list = e.querySelector(".stk-list");
  const sig = JSON.stringify([stk.sel, d.holdings.map(h => [h.symbol, h.price, h.line.length])]);
  if (sig !== stk.sig) {
    stk.sig = sig;
    list.innerHTML = d.holdings.map((h, i) => `<div class="stk-row ${h.symbol === stk.sel ? "sel" : ""}" style="--i:${i}" data-s="${esc(h.symbol)}">
        <div class="sym"><b>${esc(h.symbol)}</b><span>${esc(h.name || "")}</span></div>
        ${sparkline(h.line, h.prev)}
        <div class="px"><b>${h.price ? h.price.toFixed(2) : "–"}</b>
          ${h.shares ? `<span>${h.shares} sh · ${money(h.value)}</span>` : ""}</div>
        <div class="chg ${updown(h.pct)}">${pctTxt(h.pct)}</div>
        ${h.symbol === stk.sel ? '<button class="stk-del" aria-label="Remove">Remove</button>' : ""}</div>`).join("")
      || '<div class="mail-empty">No stocks yet. Tap + Add.</div>';
    list.querySelectorAll(".stk-row").forEach(r => r.onclick = ev => {
      if (ev.target.classList.contains("stk-del")) return;
      stk.sel = stk.sel === r.dataset.s ? "" : r.dataset.s;
      loadStocks();
    });
    list.querySelectorAll(".stk-del").forEach(b => b.onclick = async () => {
      const s = b.closest(".stk-row").dataset.s;
      await fetch("/api/stocks/remove", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ symbol: s }) });
      stk.sel = ""; loadStocks();
    });
  }
  e.querySelector(".nt").textContent = stk.sel ? `${stk.sel} news` : "Market news";
  e.querySelector(".stk-all").classList.toggle("off", !stk.sel);
  const news = d.news || [];
  e.querySelector(".news-list").innerHTML = news.map((n, i) => `<button class="news" data-i="${i}">
      ${n.image ? `<img src="${esc(n.image)}" alt="" loading="lazy" onerror="this.remove()">` : ""}
      <span class="nh">${esc(n.headline)}</span>
      <span class="nm">${esc(n.source)} · ${agoText(n.t)}${n.related ? ` · <i>${esc(n.related.split(",")[0])}</i>` : ""}</span></button>`).join("")
    || '<div class="mail-empty">No news right now.</div>';
  e.querySelectorAll(".news").forEach(b => b.onclick = () => openArticle(news[+b.dataset.i]));
}

function openArticle(n) {
  const r = document.createElement("div");
  r.id = "reader";
  r.className = "glass";
  r.innerHTML = `<button class="btn r-close">Close</button>
    ${n.image ? `<img src="${esc(n.image)}" alt="" onerror="this.remove()">` : ""}
    <h2>${esc(n.headline)}</h2><div class="r-meta">${esc(n.source)} · ${agoText(n.t)}${n.related ? " · " + esc(n.related) : ""}</div>
    <p>${esc(n.summary || "No summary available.")}</p>
    <div class="r-meta">Full article on ${esc(n.source || "the publisher's site")}.</div>`;
  document.body.appendChild(r);
  r.querySelector(".r-close").onclick = () => r.remove();
}

function addStockFlow() {
  openKeyboard("", sym => {
    if (!sym) return;
    openKeyboard("", shares => {
      const done = cost => fetch("/api/stocks/add", { method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ symbol: sym, shares: parseFloat(shares) || null, cost: parseFloat(cost) || null }) })
        .then(r => r.json()).then(r => { if (!r.ok) notice(r.error || "Couldn't add " + sym); stk.sel = ""; stk.sig = ""; loadStocks(); })
        .catch(() => notice("Couldn't reach the Mac"));
      if (!parseFloat(shares)) return done(null);
      openKeyboard("", done, { placeholder: "Average cost per share (optional)", go: "Save" });
    }, { placeholder: `Shares of ${sym} you own (optional)`, go: "Next" });
  }, { placeholder: "Ticker, e.g. AAPL", go: "Next", caps: true });
}

// ---------- Network page: internet speed, health, Wi-Fi, devices ----------
let netPage = null;
const netState = { hours: 24, data: null, testing: false };
const STATUS_TEXT = { good: "Online", unstable: "Unstable", down: "Internet down", router: "Router unreachable", starting: "Measuring…" };

function buildNetworkPage() {
  const el = document.createElement("div");
  el.className = "page";
  el.innerHTML = `<div class="net">
    <div class="net-main">
      <div class="net-hero glass">
        <div class="net-top"><span class="net-status"><i></i><b>Measuring…</b></span><span class="net-when"></span>
          <button class="btn net-test">Run speed test</button></div>
        <div class="net-stats">
          <div class="stat"><span class="v" data-k="down">–</span><span class="u">Mbps</span><span class="l">Download</span></div>
          <div class="stat"><span class="v" data-k="up">–</span><span class="u">Mbps</span><span class="l">Upload</span></div>
          <div class="stat"><span class="v" data-k="ping">–</span><span class="u">ms</span><span class="l">Ping now</span></div>
          <div class="stat"><span class="v" data-k="loss">–</span><span class="u">%</span><span class="l">Loss (1 h)</span></div>
        </div>
      </div>
      <div class="net-chart glass">
        <div class="net-top"><b class="chart-title">Ping, last 24 hours</b>
          <span class="legend"><i class="li"></i>Internet <i class="lr"></i>Router <i class="ll"></i>Loss</span>
          <div class="seg net-range"><button data-h="1">1 h</button><button data-h="24" class="on">24 h</button></div></div>
        <svg class="chart" viewBox="0 0 600 200" preserveAspectRatio="none"></svg>
        <div class="axis"></div>
        <div class="net-speeds"></div>
      </div>
    </div>
    <div class="net-side">
      <div class="glass side-card net-wifi"><b>Wi-Fi</b><div class="links"></div></div>
      <div class="glass side-card net-out"><b>Outages, 24 h</b><div class="list"></div></div>
      <div class="glass side-card net-dev"><b class="dev-title">Devices</b><div class="list dev-list"></div></div>
    </div></div>`;
  contentPage.el.after(el);
  netPage = { key: "network", label: "Network", el, badge: 0, onShow: () => loadNetwork(), onHide: ackNewDevices };
  pages.splice(pages.indexOf(contentPage) + 1, 0, netPage);
  el.querySelector(".net-test").onclick = runSpeedTest;
  el.querySelectorAll(".net-range button").forEach(b => b.onclick = () => {
    netState.hours = +b.dataset.h;
    el.querySelectorAll(".net-range button").forEach(x => x.classList.toggle("on", x === b));
    loadNetwork();
  });
}

const agoText = ts => { const m = Math.round((Date.now() / 1000 - ts) / 60);
  return m < 1 ? "just now" : m < 60 ? `${m} min ago` : `${Math.round(m / 60)} h ago`; };
const fmtNum = v => v === null || v === undefined ? "–" : v >= 100 ? Math.round(v) : (+v).toFixed(v < 10 ? 1 : 0);

async function loadNetwork() {
  let d;
  try { d = await api("/api/network?hours=" + netState.hours); } catch { return; }
  if (!d.ok) { netPage.el.querySelector(".net-status b").textContent = d.error || "Network data unavailable"; return; }
  netState.data = d;
  const e = netPage.el, now = d.now || {}, sp = d.speed;
  const st = e.querySelector(".net-status");
  st.className = "net-status s-" + d.status;
  st.querySelector("b").textContent = STATUS_TEXT[d.status] || d.status;
  const running = now.speed_running || netState.testing;
  e.querySelector(".net-test").textContent = running ? "Testing…" : "Run speed test";
  e.querySelector(".net-test").disabled = running;
  e.querySelector(".net-when").textContent = sp ? "Speed tested " + agoText(sp.t) : "No speed test yet";
  const set = (k, v) => e.querySelector(`.v[data-k="${k}"]`).textContent = fmtNum(v);
  set("down", sp && sp.down); set("up", sp && sp.up); set("ping", now.internet_ms); set("loss", d.hour && d.hour.loss);
  e.querySelector(".chart-title").textContent = `Ping, last ${netState.hours === 1 ? "hour" : "24 hours"}`;
  drawNetChart(d);
  // speed history
  const speeds = (d.speeds || []).slice(-24), top = Math.max(1, ...speeds.map(s => s.down));
  e.querySelector(".net-speeds").innerHTML = speeds.length
    ? `<span class="sp-l">Download, last ${speeds.length} tests</span><div class="bars">${speeds.map(s =>
        `<i style="height:${Math.max(4, 100 * s.down / top)}%" title="${fmtNum(s.down)} Mbps"></i>`).join("")}</div>`
    : "";
  // Wi-Fi links
  const link = (name, w) => {
    if (!w) return `<div class="link"><span class="ln">${name}</span><span class="lq muted">No data</span></div>`;
    if (!w.connected) return `<div class="link"><span class="ln">${name}</span><span class="lq bad">Disconnected</span></div>`;
    if (w.kind === "ethernet") return `<div class="link"><span class="ln">${name}</span><span class="lq good">Ethernet</span></div>`;
    const bars = [-80, -70, -60, -50].map((t, i) => `<i class="${w.signal !== null && w.signal >= t ? "on" : ""}" style="height:${(i + 1) * 25}%"></i>`).join("");
    const extra = [w.band, w.rate ? `${Math.round(w.rate)} Mbps link` : "", w.channel ? `ch ${w.channel}` : ""].filter(Boolean).join(" · ");
    return `<div class="link"><span class="ln">${name}</span><span class="sig">${bars}</span>
      <span class="lq q-${w.quality}">${w.signal !== null && w.signal !== undefined ? w.signal + " dBm" : ""} ${esc(w.quality || "")}</span>
      <span class="lx">${esc(extra)}${w.snr ? ` · SNR ${w.snr} dB` : ""}</span></div>`;
  };
  e.querySelector(".net-wifi .links").innerHTML = link("Mac mini", now.wifi) + link("JARVIS Pi", d.pi);
  // outages
  const outs = (d.outages || []).slice().reverse();
  e.querySelector(".net-out .list").innerHTML = (now.outage_since ? `<div class="o bad">Down now, since ${fmtTime(new Date(now.outage_since * 1000))}</div>` : "")
    + (outs.map(o => `<div class="o"><b>${fmtTime(new Date(o.start * 1000))}</b> ${o.secs < 90 ? o.secs + " s" : Math.round(o.secs / 60) + " min"}
        <span class="muted">${o.cause === "router" ? "Wi-Fi/router" : "Internet"}</span></div>`).join("")
       || (now.outage_since ? "" : '<div class="o muted">None. Solid.</div>'));
  // devices: new first, then online, then recently seen
  const devs = d.devices || [], online = devs.filter(v => v.online).length;
  netState.hasNew = devs.some(v => v.is_new);
  e.querySelector(".dev-title").textContent = `Devices · ${online} online` + (devs.length > online ? ` · ${devs.length - online} away` : "");
  e.querySelector(".dev-list").innerHTML = devs.map(v => `<div class="dev ${v.online ? "" : "away"}">
      <span class="dot ${v.online ? "on" : ""}"></span>
      <span class="dn"><span class="nm"><b>${esc(v.name || "Unknown")}</b>${v.is_new ? '<span class="new">NEW</span>' : ""}</span>
        <span class="muted">${esc(v.ip)}${v.vendor && !v.name.startsWith(v.vendor) ? " · " + esc(v.vendor) : ""}${v.online ? "" : " · " + agoText(v.last_seen)}</span></span></div>`).join("")
    || '<div class="o muted">Scanning… (first scan takes about a minute)</div>';
}

function drawNetChart(d) {
  const svg = netPage.el.querySelector(".chart"), W = 600, H = 200;
  const mins = d.minutes || [];
  const end = Date.now() / 1000, start = end - netState.hours * 3600;
  const x = t => (t - start) / (end - start) * W;
  const vals = mins.flatMap(m => [m.i, m.r]).filter(v => v !== null);
  const top = Math.max(50, Math.ceil((Math.max(0, ...vals) * 1.15) / 25) * 25);
  const y = v => H - (v / top) * (H - 8);
  const line = key => {
    let p = "", gap = true;
    for (const m of mins) {
      if (m[key] === null) { gap = true; continue; }
      p += `${gap ? "M" : "L"}${x(m.t).toFixed(1)},${y(m[key]).toFixed(1)}`; gap = false;
    }
    return p;
  };
  const bw = Math.max(1, W / (netState.hours * 60));
  const loss = mins.filter(m => m.loss).map(m => `<rect class="loss" x="${x(m.t).toFixed(1)}" y="${H - Math.min(100, m.loss) / 100 * H}" width="${bw}" height="${Math.min(100, m.loss) / 100 * H}"/>`).join("");
  const outs = (d.outages || []).map(o => `<rect class="out" x="${x(Math.max(o.start, start)).toFixed(1)}" y="0" width="${Math.max(2, x(o.end) - x(Math.max(o.start, start))).toFixed(1)}" height="${H}"/>`).join("");
  const grid = [0.25, 0.5, 0.75].map(f => `<line class="grid" x1="0" x2="${W}" y1="${y(top * f)}" y2="${y(top * f)}"/>`).join("");
  svg.innerHTML = grid + outs + loss + `<path class="lr" d="${line("r")}"/><path class="li" d="${line("i")}"/>`
    + `<text x="4" y="14" class="tick">${top} ms</text>`;
  const ticks = netState.hours === 1 ? [60, 45, 30, 15, 0] : [24, 18, 12, 6, 0];
  netPage.el.querySelector(".axis").innerHTML = ticks.map(t => `<span>${t === 0 ? "now" : netState.hours === 1 ? `-${t} min` : `-${t} h`}</span>`).join("");
}

function ackNewDevices() {   // leaving the Network tab after seeing new devices marks them as known
  if (!netState.hasNew) return;
  netState.hasNew = false;
  fetch("/api/network/devices/ack", { method: "POST" }).then(() => pollToday()).catch(() => {});
}

async function runSpeedTest() {
  netState.testing = true;
  netPage.el.querySelector(".net-test").textContent = "Testing…";
  netPage.el.querySelector(".net-test").disabled = true;
  try { await api("/api/network/speedtest", { method: "POST" }); } catch {}
  const before = netState.data && netState.data.speed ? netState.data.speed.t : 0;
  for (let i = 0; i < 20; i++) {          // a test takes ~20 s
    await new Promise(r => setTimeout(r, 3000));
    await loadNetwork();
    if (netState.data && netState.data.speed && netState.data.speed.t > before) break;
  }
  netState.testing = false;
  loadNetwork();
}

// ---------- Messages page (iMessage + SMS from the Mac) ----------
const msgState = { open: null, convs: [], seen: {} };
let msgPage = null;

function buildMessagesPage() {
  const el = document.createElement("div");
  el.className = "page";
  el.innerHTML = `<div class="mail msgs">
    <div class="mail-list glass"><div class="mail-head"><h2>Messages</h2><span class="count"></span></div>
      <div class="mail-items conv-items"><div class="mail-empty">Loading…</div></div></div>
    <div class="mail-read glass thread"><div class="mail-empty">Tap a conversation.</div></div></div>`;
  $("page-home").after(el);
  msgPage = { key: "messages", label: "Messages", el, badge: 0,
              onShow: () => { refreshConversations(true); if (msgState.open) markThreadSeen(msgState.open, msgState.lastId); } };
  pages.push(msgPage);
}

async function refreshConversations(render) {
  let r;
  try { r = await api("/api/messages/conversations?limit=30"); } catch { return; }
  const box = msgPage.el.querySelector(".conv-items");
  if (!r.ok) { box.innerHTML = `<div class="mail-empty">${esc(r.error || "Messages unavailable")}</div>`; setBadge(msgPage, 0); return; }
  msgState.convs = r.conversations;
  setBadge(msgPage, r.unread || 0);
  msgPage.el.querySelector(".count").textContent = r.unread ? `${r.unread} unread` : "All read";
  if (!render) return;
  const sig = JSON.stringify(r.conversations), firstRender = !box.querySelector(".conv");
  if (sig === msgState.sig && !firstRender) return;   // nothing changed: leave the list (and its scroll) alone
  msgState.sig = sig;
  box.classList.toggle("stagger", firstRender);
  box.innerHTML = r.conversations.map((c, i) => `<button class="mail-item conv ${c.unread ? "unread" : ""} ${c.id === msgState.open ? "sel" : ""}" style="--i:${Math.min(i, 12)}" data-id="${c.id}">
      <div class="top"><span class="who">${esc(c.name)}</span><span class="when">${esc(c.when)}</span></div>
      <div class="snip">${c.last_from_me ? "You: " : ""}${esc(c.last || "")}</div>
      ${c.unread > 1 ? `<span class="unread-n">${c.unread}</span>` : ""}</button>`).join("") || '<div class="mail-empty">No conversations.</div>';
  box.querySelectorAll(".conv").forEach(b => b.onclick = () => openThread(+b.dataset.id));
  if (!msgState.open && r.conversations.length) openThread(r.conversations[0].id);
}

async function openThread(id, quiet) {
  const first = msgState.open !== id;
  msgState.open = id;
  msgPage.el.querySelectorAll(".conv").forEach(b => b.classList.toggle("sel", +b.dataset.id === id));
  const pane = msgPage.el.querySelector(".thread");
  if (!quiet) pane.innerHTML = '<div class="mail-empty">Opening…</div>';
  let t;
  try { t = await api(`/api/messages/thread?id=${id}&limit=60`); } catch { t = { ok: false, error: "Dashboard server unreachable" }; }
  if (msgState.open !== id) return;
  if (!t.ok) { if (!quiet) pane.innerHTML = `<div class="mail-empty">${esc(t.error || "Couldn't open it")}</div>`; return; }
  const tsig = id + JSON.stringify(t.messages.map(m => [m.from_me, m.text, m.when, m.photos.length, m.files.length, (m.videos || []).length]));
  if (quiet && (tsig === msgState.threadSig || videoPlaying())) return;    // nothing new, or a video is playing
  const prevCount = quiet && !first ? (msgState.threadCount || 0) : Infinity;
  msgState.threadSig = tsig; msgState.threadCount = t.messages.length;
  const old = pane.querySelector(".bubbles");
  const atBottom = !old || old.scrollHeight - old.scrollTop - old.clientHeight < 40;
  pane.innerHTML = `<div class="read-head"><div class="read-title"><h3></h3></div></div><div class="bubbles"></div>`;
  pane.querySelector("h3").textContent = t.name;
  const list = pane.querySelector(".bubbles");
  let lastSender = null;
  if (!quiet) list.classList.add("fade-in");
  t.messages.forEach((m, idx) => {
    const row = document.createElement("div");
    row.className = "bub-row " + (m.from_me ? "me" : "them") + (idx >= prevCount ? " pop" : "");
    if (t.group && !m.from_me && m.sender !== lastSender) {
      const who = document.createElement("div"); who.className = "bub-who"; who.textContent = m.sender; row.appendChild(who);
    }
    lastSender = m.from_me ? null : m.sender;
    for (const src of m.photos) { const img = document.createElement("img"); img.className = "bub-photo"; img.src = src; row.appendChild(img); }
    for (const v of m.videos || []) row.appendChild(videoTile(v));
    const text = [m.text, ...m.files.map(f => `[${f}]`)].filter(Boolean).join("\n");
    if (text) { const b = document.createElement("div"); b.className = "bub"; b.textContent = text; row.appendChild(b); }
    const w = document.createElement("div"); w.className = "bub-when"; w.textContent = m.when; row.appendChild(w);
    list.appendChild(row);
  });
  msgState.lastId = t.last_id;
  markThreadSeen(id, t.last_id);
  if (first || atBottom) {   // jump to the newest message, then again once photos have sized themselves
    list.scrollTop = list.scrollHeight;
    list.querySelectorAll("img").forEach(img => img.onload = () => { list.scrollTop = list.scrollHeight; });
  }
}

// Badges count only unread mail you haven't seen in the list yet; looking at an inbox clears its badge.
// (Bold "unread" on each email still clears only when you open it.)
const glanced = (() => { try { return new Set(JSON.parse(localStorage.getItem("jarvisMailGlanced") || "[]")); } catch { return new Set(); } })();
const freshCount = (mp, a) => (mp.ids[a] || []).filter(id => !glanced.has(a + "|" + id)).length;
const groupUnread = m => m.accounts.reduce((t, a) => t + freshCount(m, a), 0);
function glanceMail(mp) {
  if (!mp || pages[pageIndex] !== emailPage || mp.group !== emailState.group) return;
  (mp.ids[mp.account] || []).forEach(id => glanced.add(mp.account + "|" + id));
  try { localStorage.setItem("jarvisMailGlanced", JSON.stringify([...glanced].slice(-2000))); } catch {}
  mailPages.forEach(showCounts);
}

function showCounts(mp) {
  setBadge(emailPage, mailPages.reduce((t, m) => t + groupUnread(m), 0));
  mp.el.querySelectorAll(".gseg button").forEach(b => {
    const g = mailPages.find(m => m.group === b.dataset.group);
    const n = g ? groupUnread(g) : 0;
    b.classList.toggle("on", b.dataset.group === emailState.group);
    b.querySelector(".n").textContent = n ? n : "";
  });
  mp.el.querySelectorAll(".seg button").forEach(b => {
    const n = freshCount(mp, b.dataset.acct);
    b.classList.toggle("on", b.dataset.acct === mp.account);
    b.querySelector(".n").textContent = n ? n : "";
  });
  const here = mp.unread[mp.account] || 0;
  mp.el.querySelector(".count").textContent = here ? `${here} unread` : "All read";
}

async function refreshCounts(mp) {   // unread counts for every account on the page, for the badges
  await Promise.all(mp.accounts.map(async a => {
    try {
      const r = await api("/api/mail?account=" + encodeURIComponent(a) + "&limit=20");
      if (r.ok) { const u = (r.messages || []).filter(m => m.unread); mp.unread[a] = u.length; mp.ids[a] = u.map(m => m.id); }
    } catch {}
  }));
  showCounts(mp);
}

async function loadMailList(mp) {
  mp.loadedAt = Date.now();
  const account = mp.account;
  let res;
  try { res = await api("/api/mail?account=" + encodeURIComponent(account) + "&limit=20"); }
  catch { res = { ok: false, error: "Dashboard server unreachable" }; }
  if (mp.account !== account) return;   // switched sub-tab meanwhile
  const box = mp.el.querySelector(".mail-items");
  if (!res.ok) { box.innerHTML = `<div class="mail-empty">${esc(res.error || "Couldn't load mail")}</div>`; showCounts(mp); return; }
  const msgs = res.messages || [];
  mp.unread[account] = msgs.filter(m => m.unread).length;
  mp.ids[account] = msgs.filter(m => m.unread).map(m => m.id);
  showCounts(mp);
  glanceMail(mp);
  if (!msgs.length) { box.innerHTML = '<div class="mail-empty">Inbox is empty.</div>'; mp.sig = ""; return; }
  const sig = account + JSON.stringify(msgs.map(m => [m.id, m.unread]));
  if (sig === mp.sig && box.querySelector(".mail-item")) return;   // unchanged: keep scroll position
  const fresh = !mp.sig || !mp.sig.startsWith(account + "[");
  mp.sig = sig;
  box.classList.toggle("stagger", fresh);
  box.innerHTML = msgs.map((m, i) => `<button class="mail-item ${m.unread ? "unread" : ""} ${m.id === mp.selected ? "sel" : ""}" style="--i:${Math.min(i, 12)}" data-id="${esc(m.id)}">
      <div class="top"><span class="who">${esc(m.from || "(unknown)")}</span><span class="when">${esc(shortWhen(m.received))}</span></div>
      <div class="subj">${esc(m.subject)}</div><div class="snip">${esc(m.snippet || "")}</div></button>`).join("");
  box.scrollTop = 0;
  box.querySelectorAll(".mail-item").forEach(b => b.onclick = () => openMessage(mp, b.dataset.id));
  if (!mp.selected) openMessage(mp, msgs[0].id);
}

function shortWhen(r) {   // "9:41 PM today" -> "9:41 PM", "Friday Nov 13, 9:41 PM" -> "Fri Nov 13"
  if (!r) return "";
  if (r.endsWith(" today")) return r.slice(0, -6);
  const words = r.split(",")[0].split(" ");
  return words[0].slice(0, 3) + " " + words.slice(1).join(" ");
}

async function openMessage(mp, id) {
  mp.selected = id;
  mp.el.querySelectorAll(".mail-item").forEach(b => b.classList.toggle("sel", b.dataset.id === id));
  const pane = mp.el.querySelector(".mail-read");
  pane.innerHTML = '<div class="mail-empty">Opening…</div>';
  let m;
  const account = mp.account;
  try { m = await api(`/api/mail/message?account=${encodeURIComponent(account)}&id=${encodeURIComponent(id)}`); }
  catch { m = { ok: false, error: "Dashboard server unreachable" }; }
  if (mp.selected !== id || mp.account !== account) return;   // tapped another email or sub-tab meanwhile
  if (!m.ok) { pane.innerHTML = `<div class="mail-empty">${esc(m.error || "Couldn't open it")}</div>`; return; }
  mp.current = m;
  renderMessage(mp);
  markMailSeen(mp, id);
}

function renderMessage(mp) {
  const m = mp.current, pane = mp.el.querySelector(".mail-read");
  pane.innerHTML = `<div class="read-head"><div class="read-title"><h3></h3><div class="meta"></div></div>
    <button class="btn img-btn"></button></div><div class="body"></div>`;
  pane.querySelector("h3").textContent = m.subject;
  pane.querySelector(".meta").textContent = `${m.from}${m.from_address && m.from_address !== m.from ? " <" + m.from_address + ">" : ""} · ${m.received}`;
  const btn = pane.querySelector(".img-btn");
  btn.textContent = prefs.mail_images ? "Images on" : "Images off";
  btn.classList.toggle("off", !prefs.mail_images);
  btn.style.display = m.html ? "" : "none";   // only matters for designed emails
  btn.onclick = () => { savePrefs({ mail_images: !prefs.mail_images }); renderMessage(mp); };
  const body = pane.querySelector(".body");
  if (m.html) { body.classList.add("html"); body.appendChild(emailFrame(m.html, m.photos || [])); return; }
  body.textContent = m.body || "(empty message)";
  for (const ph of m.photos || []) {   // photos attached to a plain-text email
    const img = document.createElement("img");
    img.className = "photo"; img.alt = ph.name; img.src = ph.src;
    body.appendChild(img);
  }
}

// Designed (HTML) emails render inside a locked-down frame:
//  - sandbox without allow-scripts: nothing in the email can run
//  - links are removed, so a tap can't navigate anywhere
//  - CSP allows images only from data: (photos sent with the email) unless "Images on",
//    and never remote stylesheets or fonts (another tracking route)
function emailFrame(html, photos) {
  const doc = new DOMParser().parseFromString(html, "text/html");   // inert: nothing loads or runs here
  doc.querySelectorAll("script,iframe,object,embed,form,base,link,meta").forEach(n => n.remove());
  doc.querySelectorAll("a[href]").forEach(a => { a.removeAttribute("href"); a.style.cursor = "default"; });
  doc.querySelectorAll("*").forEach(n => [...n.attributes].forEach(a => { if (/^on/i.test(a.name)) n.removeAttribute(a.name); }));
  const strip = photos.map(p => `<img class="jarvis-photo" alt="" src="${esc(p.src)}">`).join("");
  const csp = `default-src 'none'; img-src data:${prefs.mail_images ? " https: http:" : ""}; style-src 'unsafe-inline'; font-src data:`;
  const frame = document.createElement("iframe");
  frame.setAttribute("sandbox", "allow-same-origin");   // same-origin lets the dashboard measure it; scripts stay off
  frame.srcdoc = `<!doctype html><html><head><meta charset="utf-8">
    <meta http-equiv="Content-Security-Policy" content="${csp}">
    <style>html,body{margin:0;background:#fff;color:#222}body{padding:14px;font:15px/1.45 system-ui,sans-serif;overflow-wrap:anywhere}
    img{max-width:100%;height:auto}.jarvis-photo{display:block;margin:12px 0;border-radius:10px}</style>
    </head><body>${doc.body.innerHTML}${strip}</body></html>`;
  // The frame never scrolls itself: it grows to the email's full height and the pane around it scrolls,
  // so swipe-to-scroll works over the email too (the frame ignores touches; its links are removed anyway).
  const fit = () => {
    try {
      const d = frame.contentDocument, room = frame.clientWidth;
      if (!d.body.style.zoom) {                     // shrink wide newsletter layouts to fit the pane
        const w = d.documentElement.scrollWidth;
        if (w > room + 4) d.body.style.zoom = (room / w).toFixed(3);
      }
      const z = parseFloat(d.body.style.zoom) || 1;
      frame.style.height = Math.ceil(d.body.scrollHeight * z + 30) + "px";
    } catch {}
  };
  frame.onload = () => { fit(); [400, 1200, 3000, 6000].forEach(t => setTimeout(fit, t)); };   // images resize it
  return frame;
}

// Many HDMI touch panels report themselves as a mouse, and Chromium only drag-scrolls for real touch.
// This makes a press-and-drag scroll any list, thread or email, with a flick that keeps gliding.
// Real touch input is left to the browser's own scrolling.
const SCROLLERS = ".mail-items, .bubbles, .mail-read .body, #exchange, .yt-items, .dev-list, .news-list, #reader";
let dragScrolled = false;

function bindDragScroll() {
  let st = null, glide = null;
  const stopGlide = () => { if (glide) cancelAnimationFrame(glide); glide = null; };
  addEventListener("pointerdown", e => {
    if (e.pointerType === "touch" || e.button > 0) return;
    const sc = e.target.closest(SCROLLERS);
    stopGlide();
    if (!sc || sc.scrollHeight <= sc.clientHeight) return;
    st = { sc, x: e.clientX, y: e.clientY, top: sc.scrollTop, moved: false, v: 0, lastY: e.clientY, t: performance.now() };
  }, true);
  addEventListener("pointermove", e => {
    if (!st) return;
    const dx = e.clientX - st.x, dy = e.clientY - st.y;
    if (!st.moved) {
      if (Math.abs(dx) > 14 && Math.abs(dx) > Math.abs(dy)) { st = null; return; }   // horizontal: a page swipe
      if (Math.abs(dy) < 7) return;
      st.moved = true;
    }
    st.sc.scrollTop = st.top - dy;
    const now = performance.now(), dt = Math.max(1, now - st.t);
    st.v = 0.8 * ((e.clientY - st.lastY) / dt) + 0.2 * st.v;      // px per ms, smoothed
    st.lastY = e.clientY; st.t = now;
  }, true);
  addEventListener("pointerup", () => {
    if (!st) return;
    const { sc, moved } = st;
    let v = performance.now() - st.t > 80 ? 0 : st.v;              // finger held still before release: no glide
    st = null;
    if (!moved) return;
    dragScrolled = true; setTimeout(() => { dragScrolled = false; }, 60);
    let last = performance.now();
    const step = now => {                                         // momentum with friction
      const dt = now - last; last = now;
      sc.scrollTop -= v * dt;
      v *= Math.pow(0.995, dt);
      glide = Math.abs(v) > 0.02 ? requestAnimationFrame(step) : null;
    };
    if (Math.abs(v) > 0.05) glide = requestAnimationFrame(step);
  }, true);
  addEventListener("pointercancel", () => { st = null; }, true);
  // a drag isn't a tap: don't open whatever was under the finger
  addEventListener("click", e => { if (dragScrolled) { e.stopPropagation(); e.preventDefault(); } }, true);
}

function bindSwipe() {
  let x0 = null, y0 = 0;
  addEventListener("pointerdown", e => { lastTouch = Date.now(); x0 = e.clientX; y0 = e.clientY; }, { passive: true });
  addEventListener("pointerup", e => {
    if (x0 === null) return;
    const dx = e.clientX - x0, dy = e.clientY - y0;
    x0 = null;
    if (e.target.closest("#bar")) return;
    if (Math.abs(dx) > 80 && Math.abs(dx) > Math.abs(dy) * 1.5) goPage(pageIndex + (dx < 0 ? 1 : -1));
  }, { passive: true });
  // Return to Home after a while untouched, so email isn't left on display
  setInterval(() => { if (pageIndex && Date.now() - lastTouch > IDLE_HOME_MS && !videoPlaying() && !yt.playing && !$("osk")) goPage(0); }, 5000);
}

// ---------- JARVIS state ----------
const STATUS = {
  idle: "Say “Hey JARVIS”", listening: "Listening…", thinking: "Thinking…",
  speaking: "Speaking", error: "Couldn’t reach the Mac", offline: "Voice offline",
};

async function pollState() {
  let s;
  try { s = await api("/api/state"); } catch { s = { state: "offline" }; }
  // A state file older than 2 minutes while not idle means the voice client died mid-request
  if (s.ts && s.state !== "idle" && Date.now() / 1000 - s.ts > 120) s = { state: "offline" };
  if (s.state === "listening" && pageIndex !== 0) goPage(0);
  $("bloom").className = "state-" + (STATUS[s.state] ? s.state : "idle");
  $("status").textContent = STATUS[s.state] || STATUS.idle;

  if (s.state === "speaking" && s.transcript) lastExchange = { you: s.transcript, reply: s.reply, at: Date.now() };
  const ex = $("exchange");
  if (lastExchange && Date.now() - lastExchange.at < 45000) {
    $("you").textContent = "“" + lastExchange.you + "”";
    $("reply").textContent = lastExchange.reply;
    ex.classList.remove("hidden");
  } else {
    ex.classList.add("hidden");
  }
}

// ---------- system bar ----------
async function pollSystem() {
  try {
    const s = await api("/api/system");
    $("chip-mic").classList.toggle("ok", !!s.mic.ok);
    $("chip-mic").lastChild.textContent = s.mic.ok ? "Mic" : s.mic.present ? "Mic off" : "No mic";
    const spk = s.speaker;
    $("chip-spk").classList.toggle("ok", !!spk.ok && !spk.muted);
    $("chip-spk").lastChild.textContent = !spk.ok ? "Vol ?" : spk.muted ? "Muted" : `Vol ${spk.volume}%`;
    $("chip-pi").textContent = "Pi " + (s.temp != null ? `${Math.round(s.temp)}°C` : s.cpu != null ? `${Math.round(s.cpu)}%` : "--");
    $("chip-pi").title = `CPU ${s.cpu ?? "?"}% · RAM ${s.mem ?? "?"}%`;
  } catch { /* dashboard server restarting */ }
}

// ---------- prefs, brightness, mode ----------
function applyBrightness() {
  const b = theme === "night" ? prefs.night_brightness : prefs.brightness;
  $("dimmer").style.opacity = (1 - b / 100) * 0.85;
  $("bright-val").textContent = b + "%";
  $("mode-btn").textContent = { auto: "Auto", day: "Day", night: "Night" }[prefs.mode];
}

async function savePrefs(update) {
  Object.assign(prefs, update);
  updateSky(); applyBrightness();
  try { Object.assign(prefs, await api("/api/prefs", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(update) })); } catch {}
}

function bindControls() {
  $("mode-btn").onclick = () => savePrefs({ mode: { auto: "day", day: "night", night: "auto" }[prefs.mode] });
  let settingsTimer = 0;
  const closeSettings = () => $("settings").classList.remove("open");
  const keepOpen = () => { clearTimeout(settingsTimer); settingsTimer = setTimeout(closeSettings, 8000); };
  $("settings-btn").onclick = ev => { ev.stopPropagation(); $("settings").classList.toggle("open"); keepOpen(); };
  $("settings").addEventListener("click", ev => { ev.stopPropagation(); keepOpen(); });
  document.addEventListener("click", closeSettings);
  const step = dir => {
    const key = theme === "night" ? "night_brightness" : "brightness";
    savePrefs({ [key]: Math.max(20, Math.min(100, prefs[key] + dir * 10)) });
  };
  $("dim-down").onclick = () => step(-1);
  $("dim-up").onclick = () => step(1);
  $("bloom").onclick = () => fetch("/api/wake", { method: "POST" }).catch(() => {});
}

// ---------- start ----------
async function start() {
  buildScene();
  bindControls();
  bindSwipe();
  bindDragScroll();
  pages.push({ key: "home", label: "Home", el: $("page-home"), badge: 0 });
  buildMessagesPage();
  buildContentsPage();
  buildNetworkPage();
  buildStocksPage();
  renderTabs();
  skyLife();
  try { Object.assign(prefs, await api("/api/prefs")); } catch {}
  updateClock(); updateSky(); applyBrightness();
  setClouds(3, false);
  fetchWeather();
  pollState(); pollSystem(); pollToday(); setupAccounts(); refreshConversations(false);
  setInterval(updateClock, 1000);
  setInterval(updateSky, 30000);
  setInterval(pollState, 500);
  setInterval(pollSystem, 5000);
  setInterval(pollToday, 60000);
  setInterval(setupAccounts, 10 * 60000);
  setInterval(() => { if (pages[pageIndex] === emailPage) { const mp = activeMail(); if (mp) loadMailList(mp); } }, 120000);
  setInterval(() => refreshConversations(pages[pageIndex] === msgPage), 15000);
  setInterval(pollMedia, 3000);
  setInterval(() => { if (pages[pageIndex] === netPage && !netState.testing) loadNetwork(); }, 15000);
  setInterval(() => { if (pages[pageIndex] === stockPage && !$("osk")) loadStocks(); }, 30000);
  setInterval(() => { if (pages[pageIndex] === msgPage && msgState.open) openThread(msgState.open, true); }, 10000);
  setInterval(fetchWeather, 15 * 60000);
  // Reload when a deploy changes the page files
  let version = null;
  setInterval(async () => {
    try {
      const v = (await api("/api/version")).version;
      if (version !== null && v !== version) location.reload();
      version = v;
    } catch {}
  }, 10000);
  // Reload once a day at 3:30 AM to clear any long-running browser buildup
  setInterval(() => { const d = new Date(); if (d.getHours() === 3 && d.getMinutes() === 30) location.reload(); }, 60000);
}
start();
