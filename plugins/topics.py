"""A forum group (Topics) as the file database: one topic = one story.
   In a topic the admin writes  /link Story Name  once. From then on every file the admin posts in that topic becomes an episode:
   the bot reads the episode number(s) from the file name / caption, keeps the counts (first, last, files) and tells the followers.
   /scan reads the files that were already in the topic, /unlink stops it. Files are sent to users straight from the group."""
import asyncio, html, time
from pyrogram import Client, filters
import config as C, core as K
from core import B, IK, S, db, bust
from ui import T, panel

TP = db.topics                                # _id "chat:thread" -> {"chat", "thread", "code"}
MEDIA = filters.document | filters.video | filters.audio | filters.voice | filters.animation
LINKS = {}                                    # cache: "chat:thread" -> story code (or None)
LOCK = asyncio.Lock()
PEND = {}                                     # story code -> new episodes waiting for ONE alert (many files arrive together)

def thread_of(m): return getattr(m, "message_thread_id", None) or getattr(m, "reply_to_top_message_id", None)
def is_admin(m): return bool(m.from_user and m.from_user.id == C.OWNER_ID) or bool(getattr(m, "sender_chat", None) and m.sender_chat.id == m.chat.id)
def fname(m):
    fo = m.document or m.video or m.audio or m.voice or m.animation
    return (getattr(fo, "file_name", None) or getattr(fo, "title", None) or "") if fo else ""

async def code_of(chat, thread):
    key = f"{chat}:{thread}"
    if key not in LINKS:
        x = await TP.find_one({"_id": key}); LINKS[key] = (x["code"], bool(x.get("extra"))) if x else None
    return LINKS[key]

async def add_files(code, chat, msgs, extra=False):
    """episodes from these messages (upload order) -> story. returns (new labels, first, last, files)"""
    async with LOCK:
        s = await S.find_one({"_id": code})
        if not s: return [], 0, 0, 0
        parsed = [K.ep_span(fname(x), x.caption or "") for x in msgs]
        start = max([(b.get("e") or b.get("n") or 0) for b in s["buttons"]] + [0])
        spans = K.number_files(parsed, None, None, start)                       # no number in a name: continues after the last episode
        items = [(a, z, x.id, chat) for (a, z), x in zip(spans, msgs)]
        if extra: btns, fresh = K.merge_extra(s["buttons"], items)
        else: btns, replaced, fresh = K.merge_eps(s["buttons"], items)
        a, z, cnt = K.ep_info({"buttons": btns})
        pub = K.ep_info(K.public({"buttons": btns}))[1]
        await S.update_one({"_id": code}, {"$set": {"buttons": btns, "released": K.ep_count(btns), "total": K.new_total(s["status"], s["total"], pub), "updated": time.time()}})
        K.touch(code); bust()
        return fresh, (min(a_ for a_, z_ in spans), max(z_ for a_, z_ in spans)), z, cnt

async def flush(key):
    """25 seconds after the last file: ONE alert to followers and ONE note to the admin for the whole batch"""
    await asyncio.sleep(25)
    p = PEND.pop(key, None); code, extra = key
    if not p or not p["fresh"]: return
    s = await S.find_one({"_id": code}, {"photo": 0})
    lab = p["fresh"][0] if len(p["fresh"]) == 1 else f"{p['fresh'][0]} … {p['fresh'][-1]}"
    if extra: lab = "💎 Extra " + lab
    await S.update_one({"_id": code}, {"$set": {"new_at": time.time(), "new_label": lab}}); K.touch(code)
    K.bg(K.notify_followers(code, [lab], p["rng"]))
    a, z, cnt = K.ep_info(s)
    try: await K.bot.send_message(C.OWNER_ID, panel("🗂 " + s["name"][:40], T("🆕 New episodes: <b>{n}</b>\n🎞 Total files: <b>{c}</b>\n🏁 Last episode: <b>EP {z}</b>", n=len(p["fresh"]), c=cnt, z=z)))
    except Exception: pass

# --------------------------------------------------------------------------- live: a file posted in a linked topic
@Client.on_message(filters.group & MEDIA)
async def live(c, m):
    th = thread_of(m)
    if not th or not is_admin(m): return
    link = await code_of(m.chat.id, th)
    if not link: return
    code, extra = link
    fresh, rng, last, cnt = await add_files(code, m.chat.id, [m], extra)
    p = PEND.get(link)
    if p and p.get("task"): p["task"].cancel()
    p = PEND.setdefault(link, {"fresh": [], "rng": rng})
    p["fresh"] += fresh; p["rng"] = (min(p["rng"][0], rng[0]), max(p["rng"][1], rng[1]))
    p["task"] = asyncio.create_task(flush(link))

# --------------------------------------------------------------------------- commands inside the group (admin only)
@Client.on_message(filters.group & filters.command(["link", "extra", "unlink", "scan"]))
async def cmd(c, m):
    if not is_admin(m): return
    th = thread_of(m); key = f"{m.chat.id}:{th}"; name = m.command[0].lower()
    if not th: return await m.reply(T("⚠️ Write this inside a story's topic (not in General)."))
    if name == "unlink":
        await TP.delete_one({"_id": key}); LINKS.pop(key, None); return await m.reply(T("✅ This topic is not linked any more."))
    if name in ("link", "extra"):
        words = m.command[1:]; price = 0.0
        if name == "extra":
            try: price = float(words[-1].replace("₹", "")); words = words[:-1]; assert 0 < price <= 100000
            except Exception: return await m.reply(T("Write it like: <code>/extra Story Name 100</code>"))
        q = " ".join(words).strip()
        if not q: return await m.reply(T("Write it like: <code>/link Story Name</code>"))
        names = await K.names(); code = next((k for k, v in names.items() if v.casefold() == q.casefold()), None)
        if not code:
            r = await K.find(q, 1, 85); code = r[0][2] if r else None
        if not code: return await m.reply(T("❌ No story named <b>{n}</b>. Add it first in the bot: ➕ Add / Update Story → ⏭ Skip.", n=html.escape(q)))
        await TP.update_one({"_id": key}, {"$set": {"chat": m.chat.id, "thread": th, "code": code, "extra": name == "extra", "at": time.time()}}, upsert=True); LINKS[key] = (code, name == "extra")
        if name == "extra":
            await S.update_one({"_id": code}, {"$set": {"extra_price": price}})
            return await m.reply(T("✅ Extra topic of <b>{n}</b>, price ₹{p}. Files posted here are locked. Write /scan to read the files already here.", n=html.escape(names[code]), p=f"{price:g}"))
        return await m.reply(T("✅ This topic now feeds <b>{n}</b>. Every file you post here becomes an episode. Write /scan to read the files already here.", n=html.escape(names[code])))
    link = await code_of(m.chat.id, th); code, extra = link or (None, False)          # /scan
    if not code: return await m.reply(T("Link this topic first: <code>/link Story Name</code>"))
    note = await m.reply(T("🔎 Reading the topic…")); found, ok = [], True
    ids = list(range(th + 1, m.id))
    for i in range(0, len(ids), 150):
        try: msgs = await K.bot.get_messages(m.chat.id, ids[i:i + 150])
        except Exception: ok = False; continue
        found += [x for x in msgs if x and not getattr(x, "empty", False) and thread_of(x) == th and is_admin(x) and (x.document or x.video or x.audio or x.voice or x.animation)]
    if not found: return await note.edit_text(T("No files found in this topic."))
    fresh, rng, last, cnt = await add_files(code, m.chat.id, found, extra)
    s = await S.find_one({"_id": code}, {"photo": 0}); a, z, n = K.ep_info(s); gaps = K.ep_gaps(s["buttons"])
    lines = [T("📁 Files read: <b>{n}</b>", n=len(found)), T("🎞 Total files: <b>{n}</b>", n=n), T("▶️ First episode: <b>EP {a}</b>", a=a), T("🏁 Last episode: <b>EP {z}</b>", z=z)]
    if gaps: lines.append(T("⚠️ Missing numbers: {m}", m=", ".join(map(str, gaps)) + (" …" if len(gaps) == 20 else "")))
    if not ok: lines.append(T("⚠️ Part of the topic could not be read. Write /scan again."))
    await note.edit_text(panel("✅ " + s["name"][:40], "\n".join(lines)))

# --------------------------------------------------------------------------- admin screen in the bot
@Client.on_callback_query(filters.regex(r"^tp:"))
async def admin(c, q):
    if q.from_user.id != C.OWNER_ID: return await q.answer(T("Admin only"), show_alert=True)
    p = q.data.split(":", 2)
    if p[1] == "d": await TP.delete_one({"_id": p[2]}); LINKS.pop(p[2], None)
    rows, lines = [], []
    async for x in TP.find({}):
        s = await S.find_one({"_id": x["code"]}, {"name": 1, "buttons": 1})
        if not s: continue
        lines.append(f"• <b>{html.escape(s['name'])}</b> — {K.ep_info(s)[2]} " + T("files"))
        rows.append([B("🗑 " + T("Unlink") + " " + s["name"][:24], f"tp:d:{x['_id']}", raw=True)])
    how = T("1️⃣ Make a group with <b>Topics</b> and add this bot as admin.\n2️⃣ One topic per story.\n3️⃣ In the topic write <code>/link Story Name</code>.\n4️⃣ Post the files from your own account: each one becomes an episode by itself.\n5️⃣ <code>/scan</code> reads files that were already there.")
    await q.answer(); await q.message.edit_text(panel("🗂 " + T("Topic Database"), ("\n".join(lines) + "\n\n" if lines else "") + how), reply_markup=IK(rows + [[B("⬅️ Back", "adm2")]]))
