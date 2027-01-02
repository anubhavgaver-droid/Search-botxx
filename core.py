import asyncio, datetime, html, logging, random, re, string, time
import aiohttp
from motor.motor_asyncio import AsyncIOMotorClient
from pymongo import ReturnDocument
from pyrogram import filters
from pyrogram.enums import ParseMode
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup, WebAppInfo
from rapidfuzz import fuzz, process, utils
import config as C
from ui import sc, T, bq, panel

db = AsyncIOMotorClient(C.MONGO_URI)[C.MONGO_DB]
S, U, V, SET, DEL = db.stories, db.users, db.views, db.settings, db.dels
LIKES, PROG, COMBO = db.likes, db.progress, db.combos      # likes, where each user stopped in each story, combo offers
FREEG = db.freegot                                 # free episodes a user already took: _id = "uid:code"
BUY = db.buys                                     # story purchases: _id = "uid:code"
VER, ST, IDX, PAY, STR, FOL = db.verify, db.stats, db.idxm, db.pay, db.stream, db.follows   # verification tokens, daily stats, media seen in the index channel
bot = None                      # set by bot.py
st, sr = {}, {}                 # admin flow state, private search state
KB = {}                         # uid -> parts keyboard state
PW = {}                         # uid -> user who is about to send a payment screenshot
PENDING = {}                    # uid -> until when a verification is running (private search pauses)
CACHE = {}                      # short-lived API cache
CFG = {"autodel": 86400,        # SECONDS after which search results are deleted (0 = off)
       "verify": {"on": False, "domain": "", "key": "", "steps": 1, "valid_s": 86400, "gaps": [0, 0], "tut": "", "hide": True},      # ONGOING stories
       "verify2": {"on": False, "domain": "", "key": "", "steps": 1, "valid_s": 43200, "gaps": [0, 0], "tut": "", "hide": True},    # COMPLETED stories (own shortener, steps, gaps, validity)
       #   steps   = how many shortener verifications (1, 2 or 3)
       #   gaps    = seconds of free access after step 1 and after step 2, before the next step is asked (0 = ask at once)
       #   valid_s = seconds of free access after the LAST step
       "files": {"db": 0, "protect": False, "ttl_s": 1800},   # DB/index channel id, protect content, delete-after SECONDS (0 = never)
       "premium": {"on": False, "plans": [], "upi": "", "qr": "",          # plans: [{"id","name","days","price"}]
                   "remind": True,
                   "details": "⏭ No verification links, ever\n📤 Forwarding and saving allowed\n♾ Files stay in your chat (no auto-delete)\n🎬 Streaming player with speed control and sleep timer",
                   "perks": {"skipver": True, "fwd": True, "nodel": False, "stream": True}},
       "spay": {"on": True, "upi": "", "name": "",            # per-story one-time payment (own UPI, separate from Premium)
                "paid_mode": False, "free_n": 5, "free_ttl_s": 300,      # verification OFF + paid mode ON: N free episodes per story, then buy
                "imap": {"on": False, "email": "", "pw": "", "sender": "", "unique": True, "expire_m": 10}},      # expire_m = minutes after the order in which the payment mail is accepted
       "growth": {"refer": {"on": False, "hours": 12, "max": 30}, "sod": {"on": False, "hour": 20, "last": "", "code": ""}},     # refer & earn, story of the day
       "fsub": {"ch": [None, None, None, None]},          # 4 force-subscribe slots: {"id","title","link","mode": "normal"|"request"}
       "autorefresh": True}                                  # edit old group/channel posts when a story changes

async def save_cfg(key): await SET.update_one({"_id": key}, {"$set": {"v": CFG[key]}}, upsert=True)
LOG = {"chat": None}            # log channel id (kept in memory = no DB hit per log)
rid = lambda: "".join(random.choices(string.ascii_letters + string.digits, k=6))

# ---------- India time (Asia/Kolkata, UTC+5:30, no daylight saving) ----------
IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30), "IST")
def ist(ts=None): return datetime.datetime.fromtimestamp(ts if ts is not None else time.time(), IST)
def today(): return ist().strftime("%Y-%m-%d")
def fmt_ist(ts): return ist(ts).strftime("%d %b, %I:%M %p").lstrip("0") + " IST"

# ---------- custom durations: "45m", "2h", "1d", "1d 12h", "90 min", "off" ----------
_U = {"s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1, "m": 60, "min": 60, "mins": 60, "minute": 60, "minutes": 60,
      "h": 3600, "hr": 3600, "hrs": 3600, "hour": 3600, "hours": 3600, "ghanta": 3600, "ghante": 3600,
      "d": 86400, "day": 86400, "days": 86400, "din": 86400}
_P = re.compile(r"(\d+(?:\.\d+)?)\s*([a-z]+)")

def parse_dur(text, default="m"):
    """text -> seconds (int), or None when it cannot be understood. A bare number uses the `default` unit."""
    t = (text or "").strip().lower().replace(",", " ")
    if t in ("off", "no", "never", "instant", "now"): return 0
    if re.fullmatch(r"\d+(?:\.\d+)?", t): return int(float(t) * _U[default])
    left = _P.sub("", t).replace("and", "").replace("aur", "").strip()
    parts = _P.findall(t)
    if left or not parts or any(u not in _U for _, u in parts): return None
    return int(sum(float(n) * _U[u] for n, u in parts))

def fmt_dur(sec):
    sec = int(sec or 0)
    if sec <= 0: return "0"
    d, r = divmod(sec, 86400); h, r = divmod(r, 3600); m, s = divmod(r, 60)
    out = [f"{d}d" if d else "", f"{h}h" if h else "", f"{m}m" if m else "", f"{s}s" if s and not (d or h) else ""]
    return " ".join(x for x in out if x)

_tasks = set()
def bg(coro):
    """fire-and-forget that keeps a reference (Python may otherwise drop a running task)"""
    t = asyncio.ensure_future(coro); _tasks.add(t); t.add_done_callback(_tasks.discard); return t      # ensure_future accepts coroutines AND Motor's Future results

async def _flow(_, __, m): return bool(m.from_user) and m.from_user.id in st
async def _owner(_, __, m): return bool(m.from_user) and m.from_user.id == C.OWNER_ID
flow, owner = filters.create(_flow), filters.create(_owner)


try: from pyrogram.enums import ButtonStyle          # coloured inline buttons (Kurigram / Bot API 9.4+)
except ImportError: ButtonStyle = None

_RED = ("cancel", "delete", "remove", "stop", "clear", "reject")
_GREEN = ("get ", "verify", "done", "send", "save", "confirm", "episodes", "regenerate", "refresh")

def auto_style(t, raw=False):
    """primary (blue) by default, danger (red) for destructive / OFF buttons, success (green) for confirm / ON buttons"""
    l = t.lower()
    if raw: return "danger" if t.startswith("❌") else "success" if t.startswith("✅") else "primary"
    if "❌" in t or any(w in l for w in _RED): return "danger"
    if "✅" in t or t.startswith("📥") or any(w in l for w in _GREEN): return "success"
    return "primary"

def B(t, d=None, u=None, w=None, raw=False, style=None):
    """inline button; small-caps label unless raw=True (story / part names stay as they are); coloured automatically"""
    kw = dict(callback_data=d, url=u, web_app=WebAppInfo(url=w) if w else None)
    if ButtonStyle:
        kw["style"] = getattr(ButtonStyle, (style or auto_style(t, raw)).upper(), None)
    try: return InlineKeyboardButton(t if raw else sc(t), **kw)
    except TypeError: kw.pop("style", None); return InlineKeyboardButton(t if raw else sc(t), **kw)   # older library: no colours

def IK(rows): return InlineKeyboardMarkup(rows)

def links(c):
    return (f"https://t.me/{C.BOT_USERNAME}?start=s_{c}",
            f"https://t.me/{C.BOT_USERNAME}/{C.APP_SHORT}?startapp={c}")

_CLEAN = re.compile(r"(?i)\b(?:\d{3,4}p|\d{3,4}x\d{3,4}|x26[45]|h\.?26[45]|hevc|aac\d?|mp3|mp4|mkv|\d{2,3}\s?kbps|\d+(?:\.\d+)?\s?(?:mb|gb))\b")
_PRE = r"(?:episodes?|ep|e|part|pt|chapter|ch|एपिसोड|भाग)"
_SEP = r"(?:to|-|–|—|&|se|tak|तक|से)"
_R1 = re.compile(r"(?i)(?<![a-z])" + _PRE + r"[\s._\-#:]*0*(\d{1,4})\s*" + _SEP + r"\s*(?:" + _PRE + r"[\s._\-#:]*)?0*(\d{1,4})(?!\d)")
_R2 = re.compile(r"(?<![\d-])0*(\d{1,4})\s*(?:to|-|–|—)\s*0*(\d{1,4})\s*$", re.I)
_S1 = re.compile(r"(?i)(?<![a-z])" + _PRE + r"[\s._\-#:]*0*(\d{1,4})(?!\d)")

def ep_span(name, caption=""):
    """(first, last) episode numbers a file covers: EP 12 -> (12, 12); 'EP 1 to 10', 'Ep 1-10', '1 - 10' -> (1, 10); nothing found -> None"""
    t = re.sub(r"\.[A-Za-z0-9]{2,4}$", "", name or "")
    for src in (t, (caption or "").split("\n")[0]):
        src = _CLEAN.sub(" ", src)
        for rx in (_R1, _R2):
            m = rx.search(src)
            if m and 0 < int(m.group(1)) < int(m.group(2)) <= int(m.group(1)) + 999: return int(m.group(1)), int(m.group(2))
        m = _S1.search(src)
        if m: return int(m.group(1)), int(m.group(1))
    t = _CLEAN.sub(" ", t + " " + (caption or "").split("\n")[0])
    nums = [x for x in re.findall(r"(?<!\d)0*(\d{1,4})(?!\d)", t) if not 1900 <= int(x) <= 2100]       # years are not episodes
    return (int(nums[-1]), int(nums[-1])) if nums else None

def ep_number(name, caption=""):
    x = ep_span(name, caption); return x[0] if x else None

def number_files(parsed, lo=None, hi=None, start=0):
    """parsed = (first, last) per file in upload order, or None. Returns (first, last) for every file.
    - "EP lo to hi" header and ONE file: that file covers the whole range
    - header range with exactly as many files as episodes and unreadable names: numbered in order lo..hi
    - otherwise unreadable names continue after the last episode"""
    if lo is not None and hi is not None and hi > lo:
        if len(parsed) == 1 and (parsed[0] is None or parsed[0][0] == parsed[0][1]): return [(lo, hi)]
        singles = all(x is None or x[0] == x[1] for x in parsed)
        if singles and len(parsed) == hi - lo + 1 and (None in parsed or len({x for x in parsed}) < len(parsed) or any(not lo <= x[0] <= hi for x in parsed)):
            return [(n, n) for n in range(lo, hi + 1)]
    out, last = [], (lo - 1 if lo else start)
    for x in parsed:
        if x: out.append(x); last = x[1]
        else: last += 1; out.append((last, last))
    return out

def ep_label(a, b): return f"EP {a}" if a == b else f"EP {a} to {b}"

def public(s): return {**s, "buttons": [b for b in s.get("buttons", []) if not b.get("x")]}
def extras(s): return {**s, "buttons": [b for b in s.get("buttons", []) if b.get("x")]}

def _nums(buttons):
    out = set()
    for b in buttons:
        if "f" in b and b.get("n") is not None: out.update(range(b["n"], (b.get("e") or b["n"]) + 1))
    return out

def ep_count(buttons): return len(_nums(b for b in buttons if not b.get("x")))     # public episodes only

def merge_extra(buttons, items):
    """files from an Extra topic: locked (x=True). An episode that is already public stays public. -> (buttons, new labels)"""
    pub = _nums(b for b in buttons if not b.get("x")); out = list(buttons); fresh = []
    have = {(b.get("n"), b.get("e") or b.get("n")): b for b in out if b.get("x")}
    for a, z, fid, *sr in items:
        if pub & set(range(a, z + 1)): continue
        b = have.get((a, z))
        if b is None:
            b = have[(a, z)] = {"t": ep_label(a, z), "n": a, "f": [fid], "x": True}
            if z > a: b["e"] = z
            out.append(b); fresh.append(b["t"])
        else: b["f"] = [fid]
        if sr and sr[0]: b["c"] = sr[0]
    return sorted(out, key=lambda b: b.get("n") or 0), fresh

async def has_extra(uid, code):
    return await bought(uid, code) or bool(await BUY.find_one({"_id": f"{uid}:x:{code}"}, {"_id": 1}))

def extra_label(s):
    a, b, n = ep_info(extras(s))
    return (f"EP {a}" if a == b else f"EP {a} – {b}") if n else ""

async def extra_prompt(uid, s):
    p = float(s.get("extra_price") or 0)
    body = T("🎧 <b>{n}</b>\n🔒 Extra episodes: <b>{r}</b>\n💰 Price: <b>₹{p}</b>", n=html.escape(s["name"]), r=extra_label(s), p=f"{p:g}")
    await bot.send_message(uid, panel("💎 Extra Episodes", body, T("Early access. These episodes may become free later.")),
                           reply_markup=IK([[B(f"💳 Unlock ₹{p:g}", "bs:x:" + s["_id"], style="success")]]) if p else None)

def merge_eps(buttons, items):
    """items = [(first, last, message_id)] -> (buttons, number of replaced files, [labels of new episodes]). Same first/last = same episode: the new file replaces the old one"""
    coming = set()
    for a, z, *_ in items: coming.update(range(a, z + 1))
    buttons = [b for b in buttons if not (b.get("x") and coming & _nums([b]))]       # added as public: the lock goes away
    have = {(b.get("n"), b.get("e") or b.get("n")): b for b in buttons if "f" in b and b.get("n") is not None}
    others = [b for b in buttons if not ("f" in b and b.get("n") is not None)]
    touched, replaced, fresh = set(), 0, []
    for a, z, fid, *sr in items:
        src = sr[0] if sr else None; k = (a, z); b = have.get(k)
        if b is None:
            b = have[k] = {"t": ep_label(a, z), "n": a, "f": [fid]}
            if z > a: b["e"] = z
            if src: b["c"] = src
            fresh.append(b["t"]); touched.add(k)
        elif k in touched: b["f"] = sorted(set(b["f"]) | {fid})        # two files for the same episode: both are sent
        else:
            b["f"] = [fid]; touched.add(k); replaced += 1
            if src: b["c"] = src
            else: b.pop("c", None)
    return others + sorted(have.values(), key=lambda b: (b.get("n", 0), b.get("e") or b.get("n", 0))), replaced, fresh

def ep_gaps(buttons, cap=20):
    got = set()
    for b in buttons:
        if "f" in b and b.get("n") is not None: got.update(range(b["n"], (b.get("e") or b["n"]) + 1))
    if not got: return []
    return [n for n in range(min(got), max(got) + 1) if n not in got][:cap]

def ep_info(s):
    """(first, last, number of files) of the episode files of a story"""
    bs = [b for b in s.get("buttons", []) if "f" in b and b.get("n") is not None]
    return (min(b["n"] for b in bs), max(b.get("e") or b["n"] for b in bs), len(bs)) if bs else (0, 0, 0)

def compact(n):
    n = int(n or 0)
    return f"{n / 1000:.1f}k".replace(".0k", "k") if n >= 1000 else str(n)

def ago(ts):
    d = max(0, time.time() - ts)
    return T("just now") if d < 120 else T("{n} min ago", n=int(d // 60)) if d < 3600 else T("{n}h ago", n=int(d // 3600)) if d < 86400 else T("{n}d ago", n=int(d // 86400))

def cap(s, followers=0):
    """the story card: title, badges, progress, stats, details and the description"""
    h = html.escape; a, b, n = ep_info(s); done = s["status"] == "completed"
    badges = [T("✅ Completed") if done else T("🔥 Ongoing")]
    if s.get("new_at") and s.get("new_label") and time.time() - s["new_at"] < 3 * 86400: badges.append(T("🆕 New: {l} · {t}", l=h(s["new_label"]), t=ago(s["new_at"])))
    out = [f"🎧 <b>{h(s['name'])}</b>", "  •  ".join(badges)]
    t = s.get("total", 0); r = b if n else s.get("released", 0)
    if done and t > r > 0:
        k = max(1, round(10 * r / t)); out.append("▰" * k + "▱" * (10 - k) + f"  {r}/{t}")
    stats = [f"👁 {compact(s.get('views', 0))}", f"❤️ {compact(s.get('likes', 0))}", f"🔔 {compact(followers)}"]
    if s.get("platform"): stats.append("📺 " + h(s["platform"]))
    if s.get("lang"): stats.append("🌐 " + h(s["lang"]))
    out.append("  ".join(stats))
    L = []; total = ep_count(s.get("buttons", []))
    if total: L.append(T("🎞 <b>Episodes:</b> {n}", n=total))
    if extra_label(s): L.append(T("💎 <b>Extra:</b> {r}", r=extra_label(s)))
    pr = story_price(s)
    if pr and paid_mode():
        L.append(T("🎁 <b>First {n} free</b> · Full story ₹{p}", n=free_limit(s), p=f"{pr:g}") if paid_mode() else T("💳 <b>Full story unlock:</b> ₹{p}", p=f"{pr:g}"))
    txt = "\n".join(out) + ("\n\n" + bq("\n".join(L)) if L else "")
    d = s.get("desc") or ""; d = d if len(d) < 600 else d[:600] + "…"
    return txt + (f"\n\n{bq('📖 ' + h(d), True)}" if d else "")

def story_kb(s, *_):
    """Send All + Select Range, and one more button when the story has extra (paid) episodes"""
    code = s["_id"]; rows = []
    if ep_count(s.get("buttons", [])): rows.append([B("📦 Send All", "ga:" + code, style="success"), B("🎯 Select Range", f"gr:{code}:new", style="primary")])
    pr = story_price(s)
    if pr: rows.append([B(f"🔓 Unlock All Episodes · ₹{pr:g}", "bs:" + code, style="success")])
    lab = extra_label(s)
    if lab:
        p = float(s.get("extra_price") or 0)
        rows.append([B(f"💎 Extra {lab}" + (f" · ₹{p:g}" if p else ""), "ex:" + code, style="primary")])
    return IK(rows) if rows else None

async def card_kb(s, uid=None, following=None): return story_kb(s)

def rich_card(s, head=None):
    """the story card as a Telegram Rich Message (Bot API 10.1): poster, one table row per detail, folded description"""
    h = html.escape; a, b, n = ep_info(s)
    out = [f'<img src="{C.BASE_URL}/photo/{s["_id"]}"/>'] if C.BASE_URL and s.get("photo", True) else []
    if head: out.append(f"<h4>{head}</h4>")
    out.append(f"<h2>🎧 {h(s['name'])}</h2>")
    rows = []
    if s.get("platform"): rows.append(("📺 Platform", h(s["platform"])))
    if s.get("lang"): rows.append(("🌐 Language", h(s["lang"])))
    rows.append(("📊 Status", sc("✅ Completed" if s["status"] == "completed" else "🔥 Ongoing")))
    total = ep_count(s.get("buttons", [])) or s.get("released", 0)
    if total: rows.append(("🎞 Episodes", str(total)))
    if extra_label(s): rows.append(("💎 Extra", extra_label(s) + (f" · ₹{float(s['extra_price']):g}" if s.get("extra_price") else "")))
    pr = story_price(s)
    if pr:
        fl = free_last(s)
        rows.append(("🔒 Price", f"₹{pr:g}" + (f" · EP {ep_info(public(s))[0]}–{fl} {sc('free')}" if fl else "")))
    rows.append(("👁 Views", compact(s.get("views", 0))))
    out.append("<table bordered striped>" + "".join(f"<tr><th align=\"left\">{sc(k)}</th><td>{v}</td></tr>" for k, v in rows) + "</table>")
    d = s.get("desc") or ""
    if d: out.append(f"<details><summary>📖 {sc('Story Description')}</summary>{h(d[:3000]).replace(chr(10), '<br>')}</details>")
    return "".join(out)

def _markup(kb):
    """pyrogram keyboard -> Bot API dict"""
    if kb is None or isinstance(kb, dict): return kb
    rows = []
    for row in kb.inline_keyboard:
        out = []
        for x in row:
            d = {"text": x.text}
            if x.callback_data: d["callback_data"] = x.callback_data
            elif x.url: d["url"] = x.url
            elif x.web_app: d["web_app"] = {"url": x.web_app.url}
            st_ = getattr(x, "style", None)
            name = str(getattr(st_, "name", "")).lower()
            if name in ("primary", "success", "danger"): d["style"] = name
            out.append(d)
        rows.append(out)
    return {"inline_keyboard": rows}

def rich_buttons(kb):
    """a keyboard as buttons INSIDE a rich message (Bot API 10.3)"""
    out = []
    for row in (_markup(kb) or {}).get("inline_keyboard", []):
        cells = []
        for d in row:
            if "callback_data" in d: attr = f'type="callback_data" data="{html.escape(d["callback_data"])}"'
            elif "web_app" in d: attr = f'type="web_app" url="{html.escape(d["web_app"]["url"])}"'
            else: attr = f'type="url" url="{html.escape(d["url"])}"'
            style = f' style="{d["style"]}"' if d.get("style") else ""
            cells.append(f"<tg-button {attr}{style}>{html.escape(d['text'])}</tg-button>")
        if cells: out.append("<tg-button-row>" + "".join(cells) + "</tg-button-row>")
    return "".join(out)

async def set_card_buttons(chat, mid, s, kb):
    """swap the buttons of a story card in place; old photo cards only take an inline keyboard"""
    r = await tg("editMessageText", chat_id=chat, message_id=mid, rich_message={"html": rich_card(s) + rich_buttons(kb)})
    if not r.get("ok") and "not modified" not in str(r.get("description", "")).lower():
        r = await tg("editMessageReplyMarkup", chat_id=chat, message_id=mid, reply_markup=_markup(kb) or {"inline_keyboard": []})
    return r

async def send_card(chat, s, kb=None, head=None, **extra):
    """send the rich card; if Telegram refuses it (e.g. the poster URL is unreachable) fall back to the old photo + caption"""
    mk = _markup(kb)
    r = await tg("sendRichMessage", chat_id=chat, rich_message={"html": rich_card(s, head) + rich_buttons(mk)}, **extra)
    if r.get("ok"): r["rich"] = True; return r
    if r.get("error_code") == 429: return r
    logging.warning("sendRichMessage failed: %s", r.get("description"))
    if mk: extra["reply_markup"] = mk
    return await tg("sendPhoto", chat_id=chat, photo=s["photo"], caption=((head + "\n\n") if head else "") + cap(s), parse_mode="HTML", **extra)

def group_kb(s):
    b, a = links(s["_id"])
    return IK([[B("📱 Open in Mini App", u=a, style="primary"), B("🤖 Open in Bot", u=b, style="success")]])


# ---------- parts keyboard (custom reply keyboard, 2 x 2 grid, stays until closed) ----------
NAV_PREV, NAV_NEXT, NAV_ALL, NAV_PAGES, NAV_CLOSE, SEP = "◀️", "▶️", "👁 VIEW ALL", "↩️ PAGES", "❌", " · "
NAV_FULL = "📦 GET FULL EPISODES"        # sends every part, first to latest, in one go
PER, PER_ALL = 10, 60            # parts per page / per page in "view all" (a reply keyboard can hold ~100 buttons)

def part_label(s, b): return f"{b['t']}{SEP}{s['name']}"

def n_pages(s, all_=False): return max(1, -(-len(s["buttons"]) // (PER_ALL if all_ else PER)))

def parts_text(s, note=None):
    f = CFG["files"]
    life = T("⏳ Files auto-delete after <b>{t}</b>", t=fmt_dur(f["ttl_s"])) if f["ttl_s"] else T("⏳ Auto-delete: <b>off</b>")
    prot = T("🛡 Protection: <b>{p}</b>", p=sc("ON" if f["protect"] else "OFF"))
    body = T("Choose the part you want from the keyboard below.") + f"\n\n{life}\n{prot}"
    return (f"📂 <b>{sc('Select Files')}</b>\n🎧 <b>{html.escape(s['name'])}</b>\n\n" + (note + "\n\n" if note else "") + bq(body))

def parts_markup(s, page=0, all_=False):
    """returns (keyboard, {button text -> part index})"""
    items = list(enumerate(s["buttons"]))[::-1]                      # latest part first
    per = PER_ALL if all_ else PER; page = max(0, min(page, n_pages(s, all_) - 1))
    sl = items[page * per:(page + 1) * per]
    seen, mp, btns = set(), {}, []
    for i, b in sl:
        lab = part_label(s, b)
        if lab in seen: lab += f" #{i + 1}"                           # two parts with the same name stay separate
        seen.add(lab); mp[lab] = i; btns.append(KeyboardButton(lab))
    rows = [btns[i:i + 2] for i in range(0, len(btns), 2)]
    nav = ([KeyboardButton(NAV_PREV)] if page > 0 else []) + ([KeyboardButton(NAV_NEXT)] if (page + 1) * per < len(items) else [])
    if nav: rows.append(nav)
    if all_: rows.append([KeyboardButton(NAV_PAGES)])
    elif len(items) > PER: rows.append([KeyboardButton(NAV_ALL)])
    rows.append([KeyboardButton(NAV_FULL)])
    rows.append([KeyboardButton(NAV_CLOSE)])
    return ReplyKeyboardMarkup(rows, resize_keyboard=True), mp

async def send_parts(m, s, page=0, all_=False, note=None):
    a, b, n = ep_info(s)
    if not n: return await m.reply(T("📭 No parts are available for this story yet."), parse_mode=ParseMode.HTML)
    return await m.reply(panel("📖 " + s["name"][:50], T("🎞 Total episodes: <b>{n}</b>", n=ep_count(s["buttons"])), T("Choose 👇")), parse_mode=ParseMode.HTML,
                         reply_markup=IK([[B(f"📦 Send All ({n})", "ga:" + s["_id"], style="success")], [B("🎯 Select Range", "gr:" + s["_id"], style="primary")], [B("❌ Close", "gz:x", style="danger")]]))

async def _old_send_parts(m, s, page=0, all_=False, note=None):
    uid = m.chat.id; sr.pop(uid, None)
    if not s["buttons"]: return await m.reply(T("📭 No parts are available for this story yet."), parse_mode=ParseMode.HTML)
    page = max(0, min(page, n_pages(s, all_) - 1))
    kb, mp = parts_markup(s, page, all_)
    KB[uid] = {"code": s["_id"], "page": page, "all": all_, "map": mp}
    if note is None and n_pages(s, all_) > 1: note = T("📃 {w} {a}/{b}", w="All Parts" if all_ else "Page", a=page + 1, b=n_pages(s, all_))
    return await m.reply(parts_text(s, note), parse_mode=ParseMode.HTML, reply_markup=kb)


# ---------- fuzzy search ----------
_names = {"t": 0, "d": {}}
async def names():
    if time.time() - _names["t"] > 60:
        _names["d"] = {x["_id"]: x["name"] async for x in S.find({"_id": {"$type": "string"}, "name": {"$exists": True}}, {"name": 1})}
        _names["t"] = time.time()
    return _names["d"]

def bust(): _names["t"] = 0; _hs["t"] = 0; CACHE.clear()

async def find(q, limit=10, cutoff=75):
    """returns [(name, score, code)] - exact name with some extra words around still matches"""
    return process.extract(q, await names(), scorer=fuzz.WRatio, processor=utils.default_process,
                           score_cutoff=cutoff, limit=limit)


# ---------- Telegram Bot API over one shared HTTP session (fast, no peer cache problems) ----------
_http = None
async def tg(method, **kw):
    """never raises on a network problem: a dropped connection is retried, then returned as {"ok": False}"""
    global _http
    err = ""
    for attempt in range(4):
        if _http is None or _http.closed:      # idle connections are closed early, before Telegram resets them
            _http = aiohttp.ClientSession(connector=aiohttp.TCPConnector(keepalive_timeout=15), timeout=aiohttp.ClientTimeout(total=60))
        try:
            async with _http.post(f"https://api.telegram.org/bot{C.BOT_TOKEN}/{method}", json=kw) as r:
                j = await r.json()
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as e:
            err = type(e).__name__              # not the full text: it can contain the bot token
            await asyncio.sleep(1 + attempt * 2); continue
        if j.get("error_code") == 429 and attempt < 3:        # too many requests (bulk indexing): wait as told
            await asyncio.sleep(j.get("parameters", {}).get("retry_after", 3) + 1); continue
        return j
    logging.warning("Telegram %s failed after retries: %s", method, err)
    return {"ok": False, "error_code": 599, "description": "network error: " + err}

async def http_get(url, params=None):
    global _http
    if _http is None or _http.closed: _http = aiohttp.ClientSession()
    async with _http.get(url, params=params, timeout=aiohttp.ClientTimeout(total=15)) as r:
        return await r.text()

try:                                   # "no link preview" option: its name differs between Pyrogram / Kurigram versions
    from pyrogram.types import LinkPreviewOptions
    NOPREV = {"link_preview_options": LinkPreviewOptions(is_disabled=True)}
except ImportError:
    NOPREV = {"disable_web_page_preview": True}

async def tgsend(chat, text): return await tg("sendMessage", chat_id=chat, text=text[:4000], disable_web_page_preview=True)

async def init():
    await S.create_index("updated"); await S.create_index("views")
    await DEL.create_index("at")
    await IDX.create_index("at", expireAfterSeconds=172800)
    await STR.create_index("at", expireAfterSeconds=172800)
    x = await SET.find_one({"_id": "log"}); LOG["chat"] = x and x.get("chat")
    x = await SET.find_one({"_id": "autodel"})
    CFG["autodel"] = (x.get("s") if x.get("s") is not None else x.get("h", 24) * 3600) if x else 86400   # old docs stored hours
    for k in ("verify", "verify2", "files", "premium", "spay", "growth", "fsub"):
        x = await SET.find_one({"_id": k})
        if x: CFG[k].update(x["v"])
    await BUY.create_index("uid")
    for k, d in {"skipver": True, "fwd": True, "nodel": False, "stream": True}.items(): CFG["premium"]["perks"].setdefault(k, d)
    await U.create_index("pu"); await FOL.create_index("code"); await FOL.create_index("uid")
    v, f = CFG["verify"], CFG["files"]                  # old settings stored hours / minutes: convert once
    if "hours" in v: v["valid_s"] = int(v.pop("hours") * 3600)
    if "ttl" in f: f["ttl_s"] = int(f.pop("ttl") * 60)
    for v in (CFG["verify"], CFG["verify2"]):
        v["steps"] = min(3, max(1, int(v.get("steps", 1)))); v["gaps"] = (list(v.get("gaps", [])) + [0, 0])[:2]
    await VER.create_index("at", expireAfterSeconds=86400)
    x = await SET.find_one({"_id": "autorefresh"}); CFG["autorefresh"] = x["v"] if x else True

# ---------- follow story ----------
async def is_following(uid, code): return bool(await FOL.find_one({"_id": f"{uid}:{code}"}, {"_id": 1}))

async def set_follow(uid, code, on):
    if on: await FOL.update_one({"_id": f"{uid}:{code}"}, {"$set": {"uid": uid, "code": code, "at": time.time()}}, upsert=True)
    else: await FOL.delete_one({"_id": f"{uid}:{code}"})

async def notify_followers(code, labels, rng=None):
    """DM everyone who follows the story: new part(s) were added"""
    s = await S.find_one({"_id": code}, {"photo": 0})
    if not s or not labels: return
    names = "\n".join(T("🆕 <b>{l}</b>", l=html.escape(x)) for x in labels[:6]) + (T("\n… and {n} more", n=len(labels) - 6) if len(labels) > 6 else "")
    text = panel("🔔 New Episode Added", f"🎧 <b>{html.escape(s['name'])}</b>\n{names}\n" + T("🎞 Total episodes: {n}", n=s["released"]),
                 T("You get this because you follow this story."))
    kb = {"inline_keyboard": ([[{"text": sc("▶️ Play " + (labels[0] if len(labels) == 1 else "New Episodes")), "style": "success", "url": f"https://t.me/{C.BOT_USERNAME}?start=gx_{code}_{rng[0]}-{rng[1]}"}]] if rng else [])
                              + [[{"text": sc("📖 Open Story"), "style": "primary", "callback_data": "st:" + code}],
                                 [{"text": sc("🔕 Unfollow"), "style": "danger", "callback_data": f"uf:{code}:n"}]]}
    sent = gone = 0
    async for f in FOL.find({"code": code}, {"uid": 1}):
        for _ in range(2):
            r = await tg("sendMessage", chat_id=f["uid"], text=text, parse_mode="HTML", reply_markup=kb)
            if r.get("error_code") == 429: await asyncio.sleep(r.get("parameters", {}).get("retry_after", 3) + 1); continue
            break
        if r.get("ok"): sent += 1
        elif r.get("error_code") in (400, 403): await FOL.delete_one({"_id": f["_id"]}); gone += 1     # blocked the bot / deleted account
        await asyncio.sleep(0.05)
    await log(f"#follow_alert\n📖 {s['name']}\n🆕 {', '.join(labels)}\n📤 Sent: {sent}   🚫 Removed (blocked): {gone}")

# ---------- premium expiry reminders ----------
async def _remind(flt, flag, kind):
    now = time.time()
    async for u in U.find({**flt, "$expr": {"$ne": ["$" + flag, "$pu"]}}, {"pu": 1}).limit(500):
        until = u["pu"]; days = max(1, -(-int(until - now) // 86400))
        if kind == "soon":
            txt = panel("⏳ Premium Expiring Soon", T("Your premium ends in <b>{n}</b> day(s).\n🕒 <b>Ends:</b> {u}", n=days, u=fmt_ist(until)),
                        T("Renew now to keep skipping verification, streaming and your other perks."))
        else:
            txt = panel("⌛ Premium Expired", T("Your premium plan ended on {u}.", u=fmt_ist(until)), T("Renew to get your perks back."))
        mark = {flag: until, **({"pr3": until} if flag == "pr1" else {})}
        await U.update_one({"_id": u["_id"]}, {"$set": mark})         # marked first: never reminded twice for the same expiry
        try: await bot.send_message(u["_id"], txt, reply_markup=IK([[B("💎 Renew Premium", "pu:new", style="success")]]))
        except Exception: pass
        await asyncio.sleep(0.05)

async def premium_reminders():
    while True:
        try:
            p = CFG["premium"]
            if p["on"] and p.get("remind", True):
                now = time.time()
                await _remind({"pu": {"$gt": now, "$lte": now + 86400}}, "pr1", "soon")             # last day
                await _remind({"pu": {"$gt": now + 86400, "$lte": now + 3 * 86400}}, "pr3", "soon")  # 3 days before
                await _remind({"pu": {"$gt": now - 86400, "$lte": now}}, "pre", "expired")          # just expired
        except Exception: logging.exception("premium_reminders")
        await asyncio.sleep(1800)

# ---------- premium ----------
async def is_premium(uid):
    if not CFG["premium"]["on"]: return False
    u = await U.find_one({"_id": uid}, {"pu": 1})
    return bool(u) and u.get("pu", 0) > time.time()

async def perk(uid, name):
    """True when premium is ON, the user is premium and this perk is switched on"""
    return bool(CFG["premium"]["perks"].get(name)) and await is_premium(uid)

def verify_active():
    v = CFG["verify"]; return bool(v["on"] and v["domain"] and v["key"])

def paid_mode():
    """Story Payments ON: a PRICED story opens its first free episodes, the rest is locked. Stories without a price work as before"""
    return bool(CFG["spay"]["on"])

def story_price(s):
    p = s.get("pay") or {}; return float(p["price"]) if CFG["spay"]["on"] and p.get("on") and p.get("price") else 0.0

def free_limit(s):
    p = s.get("pay") or {}; return int(p["free"]) if p.get("free") is not None else int(CFG["spay"].get("free_n", 2))

def free_last(s):
    """number of the last free episode of a priced story (0 = none is free)"""
    nums = sorted(_nums(b for b in s.get("buttons", []) if not b.get("x"))); n = free_limit(s)
    return nums[:n][-1] if n > 0 and nums else 0

def locked(s, b):
    return bool(story_price(s) and not b.get("x") and (b.get("n") or 0) > free_last(s))

def new_total(status, old, last):
    """ongoing = endless (total stays 0, shown as ∞); completed = the typed total, at least the last episode"""
    return max(old, last) if status == "completed" else 0

async def bought(uid, code):
    """True when this user paid for this story (unlocked forever, new episodes included)"""
    return bool(await BUY.find_one({"_id": f"{uid}:{code}"}, {"_id": 1}))

async def grant(uid, secs):
    """adds `secs` of premium (extends an active plan); returns the new expiry timestamp"""
    u = await U.find_one({"_id": uid}, {"pu": 1}) or {}
    until = max(time.time(), u.get("pu", 0)) + secs
    await U.update_one({"_id": uid}, {"$set": {"pu": until}}, upsert=True)
    return until

async def set_autodel(secs):
    CFG["autodel"] = int(secs)
    await SET.update_one({"_id": "autodel"}, {"$set": {"s": int(secs)}}, upsert=True)

_hs = {"t": 0, "d": None}
async def home_stats():
    """(ongoing, completed, latest story) for the home page, cached for a minute"""
    if time.time() - _hs["t"] > 60 or _hs["d"] is None:
        f = {"_id": {"$type": "string"}, "name": {"$exists": True}}
        on, dn = await S.count_documents({**f, "status": "ongoing"}), await S.count_documents({**f, "status": "completed"})
        last = await S.find_one({**f, "buttons.0": {"$exists": True}}, {"name": 1, "buttons": 1}, sort=[("updated", -1)])
        _hs["d"], _hs["t"] = (on, dn, last), time.time()
    return _hs["d"]

async def targets():
    x = await SET.find_one({"_id": "targets"}); return (x or {}).get("list", [])


# ---------- log channel (fire-and-forget: never slows the user) ----------
_sending = False
async def _log(text):
    global _sending
    _sending = True
    try: await tgsend(LOG["chat"], text)
    except Exception: pass
    finally: _sending = False

async def log(text):
    if LOG["chat"]: asyncio.create_task(_log(text))

class LogH(logging.Handler):       # forwards every ERROR in the bot to the log channel
    GONE = ("UserIsBlocked", "InputUserDeactivated", "UserDeactivated", "UserDeactivatedBan", "PeerIdInvalid", "UserIsBot")    # the user blocked the bot / left Telegram: nothing to fix

    def emit(self, r):
        if r.exc_info and type(r.exc_info[1]).__name__ in self.GONE: return
        if any(g.lower() in str(r.getMessage()).lower() or ("USER_IS_BLOCKED" in str(r.exc_text or "")) for g in self.GONE): return      # same error logged as plain text
        if r.levelno >= logging.ERROR and not _sending and LOG["chat"]:
            try: asyncio.get_event_loop().create_task(_log(f"#error\n{r.name}\n{self.format(r)[-900:]}"))
            except Exception: pass


# ---------- auto-delete (stored in MongoDB, so restarts don't lose the schedule) ----------
async def _schedule(chat, msg):
    sec = CFG["autodel"]
    if sec: await DEL.insert_one({"chat": chat, "msg": msg, "at": time.time() + sec})

async def schedule_after(chat, msg, secs):
    await DEL.insert_one({"chat": chat, "msg": msg, "at": time.time() + secs})

async def schedule_many(chat, msgs, secs):
    if msgs: await DEL.insert_many([{"chat": chat, "msg": i, "at": time.time() + secs} for i in msgs])

def keep(msg):
    if msg: bg(_schedule(msg.chat.id, msg.id))

async def schedule_regen(chat, code, idx, secs):
    await DEL.insert_one({"chat": chat, "msg": 0, "at": time.time() + secs, "regen": {"code": code, "idx": idx}})

async def _sweep_one(x, sem):
    async with sem:
        try:
            if x.get("regen"):
                g = x["regen"]
                return x["_id"], await tg("sendMessage", chat_id=x["chat"], text=panel("🗑 Files Deleted", T("Your files were removed automatically.\nTap below if you need them again."), "", False), parse_mode="HTML",
                                          reply_markup={"inline_keyboard": [[{"text": sc("♻️ Regenerate"), "style": "success", "callback_data": f"rg:{g['code']}:{g['idx']}"}]]})
            return x["_id"], await tg("deleteMessage", chat_id=x["chat"], message_id=x["msg"])
        except Exception:
            return x["_id"], {"error_code": 599}              # network problem: try again next round

async def sweeper():
    sem = asyncio.Semaphore(10)
    while True:
        busy = False
        try:
            due = [x async for x in DEL.find({"at": {"$lte": time.time()}}).sort("at", 1).limit(300)]
            busy = len(due) >= 300                        # backlog: do not wait before the next round
            res = await asyncio.gather(*[_sweep_one(x, sem) for x in due])
            done, wait = [], 0
            for i, r in res:
                ec = r.get("error_code")
                if ec == 429: wait = max(wait, r.get("parameters", {}).get("retry_after", 5))
                elif ec and ec >= 500: pass               # Telegram/network hiccup: keep it, retry next round
                else: done.append(i)                      # deleted, or already gone / not allowed: stop retrying
            if done: await DEL.delete_many({"_id": {"$in": done}})
            if wait: await asyncio.sleep(min(wait, 30))
        except Exception: logging.exception("sweeper")
        await asyncio.sleep(2 if busy else 20)


# ---------- story views: every view is counted per user ----------
async def track(u, s, where):
    if not u: return
    try:
        v = await V.find_one_and_update({"_id": f"{u.id}:{s['_id']}"},
            {"$inc": {"n": 1}, "$set": {"uid": u.id, "code": s["_id"], "t": time.time()}},
            upsert=True, return_document=ReturnDocument.AFTER)
        t = await U.find_one_and_update({"_id": u.id},
            {"$inc": {"views": 1}, "$setOnInsert": {"theme": "dark", "joined": time.time()}},
            upsert=True, return_document=ReturnDocument.AFTER)
        await log(f"#story_view\n👤 {u.first_name} ({u.id})\n📖 {s['name']}\n"
                  f"🔁 Opened this story: {v['n']} time(s)\n👁 User's total views: {t['views']}\n📍 {where}")
    except Exception: logging.exception("track")

async def _bump(code): await S.update_one({"_id": code}, {"$inc": {"views": 1}})

async def send_story(m, code, group=False, auto=False, user=None):
    s = await S.find_one({"_id": code})
    if not s:
        if not group: await m.reply(T("❌ Story not found."), parse_mode=ParseMode.HTML)
        return
    bg(_bump(code))
    u = user or m.from_user
    extra = {}
    if group:
        extra["reply_parameters"] = {"message_id": m.id, "allow_sending_without_reply": True}
        if getattr(m, "message_thread_id", None) and getattr(m.chat, "is_forum", False): extra["message_thread_id"] = m.message_thread_id
    r = await send_card(m.chat.id, s, group_kb(s) if group else story_kb(s), **extra)
    if not r.get("ok"): logging.error("story card not sent: %s", r.get("description"))
    elif auto: bg(_schedule(m.chat.id, r["result"]["message_id"]))
    if u and not u.is_bot:        # anonymous admins / channel posts in groups have no user to count
        bg(track(u, s, f"group {m.chat.title}" if group else "bot"))


# ---------- notifications to groups / channels ----------
def notice(s, kind):
    h = html.escape
    state = "🏁 Story Complete!" if s["status"] == "completed" else "🔄 Ongoing"
    d = s.get("desc") or ""; d = d if len(d) < 450 else d[:450] + "…"
    a, b, n = ep_info(s); L = []
    if s.get("platform"): L.append(T("📺 <b>Platform:</b> {p}", p=h(s["platform"])))
    if s.get("lang"): L.append(T("🌐 <b>Language:</b> {l}", l=h(s["lang"])))
    L.append(T("📊 <b>Status:</b> {s}", s=sc(state)))
    if ep_count(s["buttons"]): L.append(T("🎞 <b>Episodes:</b> {n}", n=ep_count(s["buttons"])))
    elif s["total"]: L.append(T("🎞 <b>Episodes:</b> {r}/{t}", r=s["released"], t=s["total"]))
    if kind != "new" and s["buttons"]: L.append(T("🆕 <b>Latest:</b> {x}", x=h(s["buttons"][-1]["t"])))
    head = sc("🆕 New Story Added!" if kind == "new" else "🔔 New Update!")
    return f"<b>{head}</b>\n\n🎧 <b>{h(s['name'])}</b>\n\n{bq(chr(10).join(L))}" + (f"\n\n{bq('📖 ' + h(d), True)}" if d else "")

def _head(kind): return sc("🆕 New Story Added!" if kind == "new" else "🔔 New Update!")

def _kb(code):
    b, a = links(code)
    return {"inline_keyboard": [[{"text": sc("📱 Open in Mini App"), "style": "primary", "url": a}], [{"text": sc("🤖 Open in Bot"), "style": "success", "url": b}]]}

async def _edit(s, p, kb):
    """Edit one old post in place. Returns 'ok', 'gone' (post deleted) or 'fail:<reason>'."""
    k = p["kind"] if len(s["buttons"]) == p["n"] else "update"
    if p.get("rich"):
        r = await tg("editMessageText", chat_id=p["c"], message_id=p["m"], rich_message={"html": rich_card(s, _head(k)) + rich_buttons(kb)})
    else:                                   # posts made before the rich card
        r = await tg("editMessageCaption", chat_id=p["c"], message_id=p["m"], caption=notice(s, k), parse_mode="HTML", reply_markup=kb)
    d = str(r.get("description", "")).lower()
    if r.get("ok") or "not modified" in d:
        p["kind"], p["n"] = k, len(s["buttons"]); return "ok"
    if r.get("error_code") == 429:
        await asyncio.sleep(r.get("parameters", {}).get("retry_after", 3)); return await _edit(s, p, kb)
    return "gone" if any(x in d for x in ("not found", "can't be edited", "message_id_invalid")) else "fail:" + d

async def refresh_posts(code):
    """Refresh every group/channel post of this story with the latest details. Returns (ok, failed, removed)."""
    s = await S.find_one({"_id": code})
    if not s or not s.get("posts"): return 0, 0, 0
    kb = _kb(code); ok = fail = gone = 0; keepers = []
    for p in s["posts"]:
        r = await _edit(s, p, kb)
        if r == "ok": ok += 1; keepers.append(p)
        elif r == "gone": gone += 1
        else: fail += 1; keepers.append(p)
        await asyncio.sleep(0.4)
    await S.update_one({"_id": code}, {"$set": {"posts": keepers}})
    return ok, fail, gone

_deb = {}
def touch(code):
    """Story changed: refresh its old posts shortly after (several quick edits = one refresh)."""
    if not CFG["autorefresh"]: return
    h = _deb.pop(code, None)
    if h: h.cancel()
    _deb[code] = asyncio.get_event_loop().call_later(5, lambda: asyncio.ensure_future(refresh_posts(code)))

async def notify(code, kind, tgs):
    """Post to the chosen chats. Where this story is already posted, the OLD post is refreshed instead of sending a new one."""
    s = await S.find_one({"_id": code}); kb = _kb(code)
    posts = s.get("posts", []); by = {p["c"]: p for p in posts}
    async def one(t):
        p = by.get(t["id"])
        if p:
            r = await _edit(s, p, kb)
            if r == "ok": return t, True, None
            if r != "gone": return t, False, r[5:]
            posts.remove(p)                                 # old post was deleted: send a fresh one
        r = await send_card(t["id"], s, kb, head=_head(kind))
        if r.get("ok"): posts.append({"c": t["id"], "m": r["result"]["message_id"], "kind": kind, "n": len(s["buttons"]), "rich": r.get("rich", False)})
        return t, bool(r.get("ok")), r.get("description")
    res = await asyncio.gather(*[one(t) for t in tgs])
    await S.update_one({"_id": code}, {"$set": {"notified": True, "posts": posts}})
    await log(f"#notification\n📖 {s['name']}\n📤 Sent to {sum(1 for x in res if x[1])}/{len(res)} chats")
    return res
