const tg = Telegram.WebApp; tg.ready(); tg.expand();
const $ = s => document.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const api = async (p, o = {}) => {
  const r = await fetch("/api/" + p, { ...o, headers: { "X-Init": tg.initData, "Content-Type": "application/json" } });
  const j = await r.json().catch(() => ({}));
  if (!r.ok && r.status !== 401) throw new Error(j.error || "Server error " + r.status);
  return j;
};
const img = id => `/photo/${id}`;

const T = {
  en: { hi: "Hello", sub: "What do you want to listen to today?", latest: "Latest", trend: "Trending", fresh: "New & Ongoing",
    none: "No stories yet", search: "Search stories…", nf: "Nothing found", ongoing: "Ongoing", done: "Completed", ep: "ep",
    home: "Home", library: "My Library", explore: "Explore", profile: "Profile", theme: "Theme", lang: "Language", joined: "Joined",
    share: "Share this Mini App", shareS: "Share story", listen: "Click here to listen complete story",
    more: "Load more", getEp: "Get Episodes", buy: "Buy Story", sendAll: "Send All", range: "Select Range", owned: "Story unlocked", err: "Something went wrong", retry: "Retry", views: "views", dark: "Dark", light: "Light", pink: "Pink",
    all: "All Stories", seeAll: "See all", ongoingS: "Ongoing", doneS: "Completed", filter: "Showing", clear: "Clear",
    tgLatest: "Latest", tgTrending: "Trending", tgOngoing: "Ongoing", tgCompleted: "Completed",
    pTitle: "Premium", pOn: "Premium Active", pLeft: "days left", pValid: "Valid till", pOff: "Go Premium",
    pDesc: "No verification, streaming player, forwarding allowed and more.", pBtn: "Get Premium",
    opened: "Stories opened", follow: "Follow", following: "Following", fnote: "Get a Telegram alert for every new episode", member: "Member since", days: "Days with us", appear: "Appearance", openBot: "Open Bot", free: "Free member" },
  hi: { hi: "नमस्ते", sub: "आज क्या सुनना है?", latest: "नई कहानी", trend: "ट्रेंडिंग", fresh: "नई और जारी कहानियाँ",
    none: "अभी कोई कहानी नहीं है", search: "कहानी खोजें…", nf: "कुछ नहीं मिला", ongoing: "जारी", done: "पूरी", ep: "एपिसोड",
    home: "होम", library: "लाइब्रेरी", explore: "खोजें", profile: "प्रोफ़ाइल", theme: "थीम", lang: "भाषा", joined: "जुड़े",
    share: "Mini App शेयर करें", shareS: "कहानी शेयर करें", listen: "पूरी कहानी सुनने के लिए यहाँ क्लिक करें",
    more: "और दिखाएँ", getEp: "एपिसोड पाएँ", buy: "स्टोरी खरीदें", sendAll: "सब भेजें", range: "रेंज चुनें", owned: "स्टोरी अनलॉक है", err: "कुछ गड़बड़ हो गई", retry: "फिर कोशिश करें", views: "व्यूज़", dark: "डार्क", light: "लाइट", pink: "पिंक",
    all: "सभी कहानियाँ", seeAll: "सब देखें", ongoingS: "जारी", doneS: "पूरी", filter: "फ़िल्टर", clear: "हटाएँ",
    tgLatest: "नई", tgTrending: "ट्रेंडिंग", tgOngoing: "जारी", tgCompleted: "पूरी",
    pTitle: "प्रीमियम", pOn: "प्रीमियम चालू", pLeft: "दिन बाकी", pValid: "वैधता", pOff: "प्रीमियम लें",
    pDesc: "वेरिफिकेशन नहीं, स्ट्रीमिंग प्लेयर, फ़ॉरवर्डिंग की अनुमति और बहुत कुछ।", pBtn: "प्रीमियम लें",
    opened: "सुनी कहानियाँ", follow: "फ़ॉलो करें", following: "फ़ॉलो किया ✓", fnote: "हर नए एपिसोड पर Telegram अलर्ट पाएँ", member: "सदस्य बने", days: "साथ के दिन", appear: "रूप-रंग", openBot: "बोट खोलें", free: "फ्री सदस्य" }
};
let L = "en", me = {}, tab = "home", timer;
try { L = localStorage.getItem("lang") || "en"; } catch (e) {}
const t = k => T[L][k];

const status = s => s.status === "completed" ? `<span class=done>${t("done")}</span>` : `<span class=on>${t("ongoing")}</span>`;
const row = s => `<div class=row onclick="openStory('${s.id}')"><img loading=lazy src="${img(s.id)}">
  <div><b>${esc(s.name)}</b>${tag(s)}<small>${esc(s.platform)} · ${esc(s.lang)}</small><br>${status(s)} <small>${cnt(s)} ${t("ep")}</small>${bar(s)}</div></div>`;
const tag = s => s.price ? ` <span class=lk>🔒 ₹${s.price}</span>` : "";       // paid stories
const skeleton = `<div class=sk></div>`.repeat(5);
const setTheme = x => {
  document.documentElement.dataset.t = x;
  const bg = { light: "#ffffff", dark: "#0d0a1f", pink: "#2a0f22" }[x];
  try { tg.setHeaderColor(bg); tg.setBackgroundColor(bg); } catch (e) {}        // Telegram's own bars match the app
};
// latest added / updated stories as round banners; a colourful ring = changed in the last 3 days
const circles = l => `<div class=circles>${l.slice(0, 15).map(s => `<button onclick="openStory('${s.id}')"><span class="ci ${Date.now() / 1000 - s.updated < 259200 ? "new" : ""}"><img loading=lazy src="${img(s.id)}" alt=""></span><span class=nm>${esc(s.name)}</span></button>`).join("")}</div>`;
const surprise = () => { const l = HD.all; openStory(l[Math.floor(Math.random() * l.length)].id); };
// decorative symbols around a Telegram name are removed (letters, marks and digits of every language are kept)
const cleanName = n => (String(n || "").replace(/[^\p{L}\p{M}\p{N}\s]/gu, "").replace(/\s+/g, " ").trim()) || String(n || "");
const L_ = (en, hi) => L === "hi" ? hi : en;
const head = () => `<div class=top><div><h1 style="font-size:19px">${t("hi")} ${esc(cleanName(me.name))}</h1></div>
  <button class=lg onclick="setLang(L==='en'?'hi':'en')">${L === "en" ? "हिंदी" : "EN"}</button></div>
  <div class=banner><p class=wl>Welcome to</p><div class=brand>KC Stories</div><p class=sub>${t("sub")}</p></div>`;
const cnt = s => `${s.released}`;                 // only the total number of episodes
const bar = s => `<div class="bar ${s.status === "completed" ? "" : "live"}"><i></i></div>`;      // completed = full, ongoing = moving

function applyNav() { document.querySelectorAll("nav button").forEach(b => b.lastChild.textContent = t(b.dataset.tab)); }
function setLang(x) {
  L = x; try { localStorage.setItem("lang", x); } catch (e) {}
  applyNav();
  if (tab === "explore") $("#view").innerHTML = "";
  ({ home, library, explore: () => explore(), profile })[tab]();
}

/* ---------------- Home ---------------- */
let HD = null, heroTimer = null, heroI = 0, touching = false, F = {};
const TAGS = { latest: "tgLatest", trending: "tgTrending", ongoing: "tgOngoing", completed: "tgCompleted" };

const slide = s => `<div class=slide onclick="openStory('${s.id}')"><img src="${img(s.id)}"><div><span class=tag>${t(TAGS[s.tag] || "tgLatest")}</span><br><b>${esc(s.name)}</b>
  <small>${cnt(s)} ${t("ep")}</small></div></div>`;
const dots = n => Array.from({ length: n }, (_, i) => `<i class="${i === 0 ? "a" : ""}"></i>`).join("");
const hero = list => `<div class=hero><div id=slider class=slider>${list.map(slide).join("")}</div><div id=dots class=dots>${dots(list.length)}</div></div>`;
const rail = (list, rank) => `<div class=rail>${list.map((s, i) => rank
  ? `<div class=tr onclick="openStory('${s.id}')"><span class=rk>${i + 1}</span><img loading=lazy src="${img(s.id)}"></div>`
  : `<div class=pc onclick="openStory('${s.id}')"><img loading=lazy src="${img(s.id)}"><b>${esc(s.name)}</b>${bar(s)}${tag(s)}<small>${cnt(s)} ${t("ep")}</small></div>`).join("")}</div>`;
const section = (title, body, type, val) => `<div class=sh><h2>${title}</h2><a class=cat data-k="${type}" data-v="${val}">${t("seeAll")} ›</a></div>${body}`;
const chips = c => {
  const all = [["status", "ongoing", `🔄 ${t("ongoingS")} · ${c.ongoing}`], ["status", "completed", `✅ ${t("doneS")} · ${c.completed}`],
    ...(c.paid ? [["paid", "1", `🔒 ${L_("Paid", "पेड")} · ${c.paid}`]] : []),
    ...c.platform.map(([n, k]) => ["platform", n, `📺 ${n} · ${k}`])];
  return `<div class=cats>${all.map(([k, v, l]) => `<button class=cat data-k="${k}" data-v="${esc(v)}">${esc(l)}</button>`).join("")}</div>`;
};

function startHero() {
  clearInterval(heroTimer);
  const sl = $("#slider"); if (!sl) return;
  heroI = 0;
  sl.onscroll = () => { heroI = Math.round(sl.scrollLeft / sl.clientWidth); document.querySelectorAll("#dots i").forEach((d, i) => d.classList.toggle("a", i === heroI)); };
  sl.ontouchstart = () => touching = true; sl.ontouchend = () => setTimeout(() => touching = false, 3500);
  if (sl.children.length < 2) return;
  heroTimer = setInterval(() => {                                   // the cards slide on their own
    if (tab !== "home" || touching || $("#sheet").classList.contains("o")) return;
    heroI = (heroI + 1) % sl.children.length; sl.scrollTo({ left: heroI * sl.clientWidth, behavior: "smooth" });
  }, 4000);
}
async function refreshHero() {                                      // new / exchanged cards without redrawing the page
  if (tab !== "home" || $("#sheet").classList.contains("o") || !$("#slider")) return;
  try {
    const d = await api("home"); if (!d.featured || !d.featured.length) return;
    const ids = x => x.map(s => s.id).join(); if (ids(d.featured) === ids(HD.featured)) return;
    HD = d; $("#slider").innerHTML = d.featured.map(slide).join(""); $("#dots").innerHTML = dots(d.featured.length); $("#slider").scrollTo({ left: 0 }); startHero();
  } catch (e) {}
}
setInterval(refreshHero, 45000);

async function home() {
  $("#view").innerHTML = head() + skeleton;
  const d = HD = await api("home");
  if (!d.all.length) return $("#view").innerHTML = head() + `<h2>${t("none")}</h2>`;
  $("#view").innerHTML = head() + circles(d.all) + hero(d.featured) + chips(d.cats)
    + `<button class=surprise onclick="surprise()">🎲 ${L_("Surprise me with a story", "कोई भी कहानी सुनाओ")}</button>`
    + section(t("trend"), rail(d.trending, true), "sort", "trending")
    + (d.ongoing.length ? section(t("ongoingS"), rail(d.ongoing), "status", "ongoing") : "")
    + (d.completed.length ? section(t("doneS"), rail(d.completed), "status", "completed") : "")
    + `<div class=sh><h2>${t("all")}</h2></div><div id=allx>${d.all.map(row).join("")}</div>`
    + (d.all.length === 50 ? `<button class="go more" style="width:calc(100% - 32px);margin:8px 16px" onclick="moreAll(50,this)">${t("more")}</button>` : "");
  startHero();
}
async function moreAll(skip, btn) {
  const l = await api(`stories?sort=new&skip=${skip}`);
  $("#allx").insertAdjacentHTML("beforeend", l.map(row).join(""));
  if (l.length === 50) btn.setAttribute("onclick", `moreAll(${skip + 50},this)`); else btn.remove();
}

/* ---------------- Explore (search + category filters) ---------------- */
function openCat(k, v) {
  F = k === "sort" ? { sort: v } : { [k]: v };
  document.querySelectorAll("nav button").forEach(x => x.classList.toggle("a", x.dataset.tab === "explore"));
  closeStory(); tab = "explore"; $("#view").innerHTML = ""; explore();
}
const clearF = () => { F = {}; explore($("#q") ? $("#q").value : ""); };
document.addEventListener("click", e => { const c = e.target.closest(".cat"); if (c) openCat(c.dataset.k, c.dataset.v); });

async function explore(q = "", skip = 0) {
  if (!$("#q")) $("#view").innerHTML = `<input class=s id=q placeholder="${t("search")}" oninput="clearTimeout(timer);timer=setTimeout(()=>explore(this.value),300)"><div id=fb></div><div id=res></div>`;
  const key = (F.paid ? L_("Paid", "पेड") : "") || F.status || F.platform || F.lang || (F.sort ? t("trend") : "");
  $("#fb").innerHTML = key ? `<div class=fb>${t("filter")}: <b>${esc(F.status ? t(F.status === "ongoing" ? "ongoingS" : "doneS") : key)}</b><button onclick="clearF()">✕ ${t("clear")}</button></div>` : "";
  const res = $("#res");
  if (!skip) res.innerHTML = skeleton;
  const qs = new URLSearchParams({ sort: F.sort || "new", skip, q, ...(F.status && { status: F.status }), ...(F.platform && { platform: F.platform }), ...(F.lang && { lang: F.lang }), ...(F.paid && { paid: F.paid }) });
  const l = await api("stories?" + qs);
  const html = l.map(row).join("");
  if (!skip) res.innerHTML = l.length ? html : `<h2>${t("nf")}</h2>${q.trim() ? requestBox(q) : ""}`;
  else { const old = res.querySelector(".more"); if (old) old.remove(); res.insertAdjacentHTML("beforeend", html); }
  if (!q && l.length === 50) res.insertAdjacentHTML("beforeend", `<button class="go more" style="width:calc(100% - 32px);margin:8px 16px" onclick="explore('', ${skip + 50})">${t("more")}</button>`);
}

/* ---------------- My Library + Story Request ---------------- */
const requestBox = (q = "") => `<div class=about><b>${L_("Story not here? Request it", "कहानी नहीं मिली? रिक्वेस्ट करें")}</b>
  <input class=s id=rq maxlength=80 style="width:100%;margin:10px 0;background:var(--bg)" placeholder="${L_("Story name", "कहानी का नाम")}" value="${esc(q)}">
  <button class=go onclick="sendRequest()">${L_("Send request", "रिक्वेस्ट भेजें")}</button></div>`;
async function sendRequest() {
  const name = $("#rq").value.trim(); if (name.length < 2) return tg.showAlert(L_("Write the story name.", "कहानी का नाम लिखें।"));
  try {
    const { r } = await api("request", { method: "POST", body: JSON.stringify({ name }) });
    const msg = { ok: L_("Request sent.", "रिक्वेस्ट भेज दी गई।"), dup: L_("You already requested this.", "आप पहले ही रिक्वेस्ट कर चुके हैं।"), limit: L_("You already have 5 open requests.", "आपकी 5 रिक्वेस्ट पहले से बाकी हैं।") };
    if (r === "ok") $("#rq").value = "";
    tg.showAlert(msg[r] || t("err"));
  } catch (e) { tg.showAlert(t("err")); }
}
async function library() {
  $("#view").innerHTML = `<h2>${t("library")}</h2>` + skeleton;
  try {
    const l = await api("library"); if (tab !== "library") return;
    $("#view").innerHTML = `<h2>${t("library")}</h2>` + (Array.isArray(l) && l.length ? l.map(row).join("")
      : `<p class=about>${L_("Open a story and tap Add to My Library. You will get an alert for every new episode.", "कोई कहानी खोलें और लाइब्रेरी में जोड़ें दबाएँ। हर नए एपिसोड का अलर्ट मिलेगा।")}</p>`) + requestBox();
  } catch (e) { $("#view").innerHTML = `<div class=pad><button class=go onclick="library()">${t("retry")}</button></div>`; }
}

/* ---------------- Profile ---------------- */
function profile() {
  const name = cleanName(me.name) || "U", now = Date.now() / 1000;
  const fmtD = ts => new Date(ts * 1000).toLocaleDateString(L === "hi" ? "hi-IN" : "en-IN", { day: "numeric", month: "short", year: "numeric" });
  const active = me.pu > now, left = Math.max(0, Math.ceil((me.pu - now) / 86400));
  const av = me.photo ? `<img src="${esc(me.photo)}">` : `<div class=av>${esc([...name][0])}</div>`;
  const sw = (k, a, b) => `<button class="sw ${document.documentElement.dataset.t === k ? "a" : ""}" style="background:linear-gradient(135deg,${a},${b})" onclick="pick('${k}')"><span>${t(k)}</span></button>`;
  const seg = (k, label) => `<button class="${L === k ? "a" : ""}" onclick="setLang('${k}')">${label}</button>`;
  const prem = !me.prem ? "" : active
    ? `<div class="prem on"><div class=ph><b>💎 ${t("pOn")}</b><span>${left} ${t("pLeft")}</span></div><div class=bar><i style="width:${Math.min(100, left / 30 * 100)}%"></i></div><small>${t("pValid")} ${fmtD(me.pu)}</small></div>`
    : `<div class=prem><b>💎 ${t("pOff")}</b><p>${t("pDesc")}</p><button class=go onclick="getPremium()">${t("pBtn")}</button></div>`;
  $("#view").innerHTML = `<div class=pban></div><div class=pf>
    <div class="ring ${active ? "gold" : ""}">${av}${active ? "<em>👑</em>" : ""}</div>
    <h1>${esc(name)}</h1>
    <div class=pid>${me.username ? "@" + esc(me.username) + " · " : ""}ID ${me.id ?? "-"}</div>
    <span class="badge ${active ? "gold" : ""}">${active ? "💎 " + t("pTitle") : t("free")}</span>
    <div class=stats><div><b>${me.views ?? 0}</b><small>${t("opened")}</small></div><div><b>${me.joined ? fmtD(me.joined) : "-"}</b><small>${t("member")}</small></div>
      <div><b>${me.joined ? Math.floor((now - me.joined) / 86400) + 1 : 1}</b><small>${t("days")}</small></div></div>
    ${prem}
    <div class=box><h3>${t("appear")}</h3><div class=sws>${sw("dark", "#1a1440", "#ff3d81")}${sw("light", "#ffffff", "#6a3df0")}${sw("pink", "#401733", "#ff5ea8")}</div>
      <h3>${t("lang")}</h3><div class=seg>${seg("en", "English")}${seg("hi", "हिंदी")}</div></div>
    <button class=go onclick="share()">${t("share")}</button>
    <button class="go alt" onclick="tg.openTelegramLink(me.bot)">🤖 ${t("openBot")}</button></div>`;
}
const getPremium = () => { tg.openTelegramLink(me.bot + "?start=premium"); setTimeout(() => tg.close(), 250); };

async function pick(x) { setTheme(x); me.theme = x; profile(); api("theme", { method: "POST", body: JSON.stringify({ theme: x }) }); }
const share = (code = "") => tg.openTelegramLink("https://t.me/share/url?url=" + encodeURIComponent((me.base || "") + (code ? "?startapp=" + code : "")));

async function openStory(id) {
  const sh = $("#sheet"); sh.innerHTML = `<div class=sk style="margin-top:80px"></div>`; sh.classList.add("o"); sh.scrollTop = 0;
  tg.BackButton.show(); tg.BackButton.onClick(closeStory);
  let s;
  try { s = await api("story/" + id); } catch (e) { sh.innerHTML = `<div class=pad><h2>${t("err")}</h2><button class=go onclick="openStory('${id}')">${t("retry")}</button></div>`; return; }
  const tile = (label, value) => value ? `<div><small>${label}</small><b>${value}</b></div>` : "";
  const shut = s.payon && !s.owned;                         // priced and not bought yet
  const ranges = [];                                        // same groups of 10 as Select Range in the bot
  if (s.count) for (let a = s.first; a <= s.last; a += 10) { const b = Math.min(a + 9, s.last); ranges.push(`<button onclick="getRange('${id}',${a},${b})">${shut && a > s.freeLast ? "🔒 " : ""}${a === b ? a : a + " – " + b}</button>`); }
  sh.innerHTML = `<div class=cover><img src="${img(id)}" alt=""><div class=shade><span class=tag>${t(s.status === "completed" ? "done" : "ongoing")}</span><h1>${esc(s.name)}</h1></div></div>
    <div class=info>${tile("📺 " + L_("Platform", "प्लेटफ़ॉर्म"), esc(s.platform))}${tile("🌐 " + t("lang"), esc(s.lang))}${tile("📊 " + L_("Status", "स्थिति"), status(s))}
      ${tile("🎞 " + L_("Total episodes", "कुल एपिसोड"), s.eps || s.released)}${tile("👁 " + t("views"), s.views)}</div>
    <div style="margin:12px 16px 0">${bar(s)}</div>
    <div style="margin:12px 16px 0"><button id=fol class="fol ${s.following ? "a" : ""}" data-on="${s.following ? 1 : 0}" onclick="toggleFollow('${id}')">${folLabel(s.following)}</button></div>
    ${s.desc ? `<div class=about>${esc(s.desc)}</div>` : ""}
    ${shut ? `<div class=about><b>🔒 ${L_("Paid story", "पेड स्टोरी")}: ₹${s.price}</b><br><small>${s.freeLast ? `EP ${s.first} – ${s.freeLast} ${L_("free", "फ्री")}` : ""}</small>
      <button class=go onclick="buyStory('${id}')">🔓 ${L_("Unlock all episodes", "सारे एपिसोड खोलें")} · ₹${s.price}</button></div>` : ""}
    ${s.extra ? `<div class=about><b>💎 ${L_("Extra episodes", "एक्स्ट्रा एपिसोड")}: EP ${s.extra.first}${s.extra.last > s.extra.first ? " – " + s.extra.last : ""}</b>
      ${s.extra.owned ? `<button class=go onclick="getRange('${id}',${s.extra.first},${s.extra.last})">📥 ${L_("Get extra episodes", "एक्स्ट्रा एपिसोड पाएँ")}</button>`
      : s.extra.price ? `<button class=go onclick="buyExtra('${id}')">🔒 ${L_("Unlock for", "अनलॉक करें")} ₹${s.extra.price}</button>` : ""}</div>` : ""}
    ${ranges.length ? `<h2>${L_("Tap your range", "अपनी रेंज चुनें")}</h2><div class=ranges>${ranges.join("")}</div>
      <div class=getbar><button class=getep onclick="getEpisodes('${id}','ga')">📦 ${t("sendAll")}</button></div>` : ""}`;
}
function buyStory(id) { tg.openTelegramLink(`${me.bot}?start=buy_${id}`); setTimeout(() => tg.close(), 250); }
function buyExtra(id) { tg.openTelegramLink(`${me.bot}?start=buyx_${id}`); setTimeout(() => tg.close(), 250); }
function getRange(id, a, b) { tg.openTelegramLink(`${me.bot}?start=gx_${id}_${a}-${b}`); setTimeout(() => tg.close(), 250); }
const folLabel = on => on ? L_("✓ In My Library", "✓ लाइब्रेरी में है") : L_("➕ Add to My Library", "➕ लाइब्रेरी में जोड़ें");
async function toggleFollow(id) {
  const b = $("#fol"), on = b.dataset.on !== "1";
  b.dataset.on = on ? 1 : 0; b.classList.toggle("a", on); b.textContent = folLabel(on);            // instant feedback
  try { const r = await api("follow", { method: "POST", body: JSON.stringify({ code: id, on }) }); b.textContent = folLabel(r.following); tg.HapticFeedback && tg.HapticFeedback.impactOccurred("light"); }
  catch (e) { b.dataset.on = on ? 0 : 1; b.classList.toggle("a", !on); b.textContent = folLabel(!on); }
}
// opens the bot chat; the episode keyboard appears there only after this tap
function buyStory(id) { tg.openTelegramLink(`${me.bot}?start=buy_${id}`); setTimeout(() => tg.close(), 250); }
function getEpisodes(id, k = "ga") { tg.openTelegramLink(`${me.bot}?start=${k}_${id}`); setTimeout(() => tg.close(), 250); }
function closeStory() { if (tab === "library" && $("#sheet").classList.contains("o")) library(); $("#sheet").classList.remove("o"); tg.BackButton.hide(); tg.BackButton.offClick(closeStory); }

document.querySelectorAll("nav button").forEach(b => b.onclick = () => {
  document.querySelectorAll("nav button").forEach(x => x.classList.toggle("a", x === b));
  closeStory(); tab = b.dataset.tab; if (tab === "explore") F = {};
  ({ home, library, explore: () => explore(), profile })[tab]();
});

(async () => {
  setTheme("light");
  const t0 = Date.now();
  try {
    applyNav();
    me = await api("me");
    if (me.theme) setTheme(me.theme);
    await home();
    const deep = tg.initDataUnsafe.start_param || new URLSearchParams(location.search).get("s");
    if (deep) openStory(deep);
  } catch (e) {
    $("#view").innerHTML = `<div class=pad><h2 style="margin-left:0">${t("err")}</h2><p class=meta>${esc(e.message)}</p><button class=go onclick="location.reload()">${t("retry")}</button></div>`;
  } finally {
    setTimeout(() => $("#splash").classList.add("h"), Math.max(0, 900 - (Date.now() - t0)));
  }
})();
