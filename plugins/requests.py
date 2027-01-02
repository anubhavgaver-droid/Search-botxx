"""Story requests: users ask for a missing story (bot or Mini App), the admin marks it added or removes it."""
import html, time
from pyrogram import Client, filters
import config as C, core as K
from core import B, IK, db, rid
from ui import T, panel

RQ = db.requests            # {_id, key, name, users: [uid], n, at}
LAST = {}                   # uid -> last search that found nothing
MAX_OPEN = 5

async def add(uid, name):
    """'ok' | 'dup' | 'limit' | 'bad'"""
    name = " ".join(str(name).split())[:80]
    if len(name) < 2: return "bad"
    key = name.casefold(); x = await RQ.find_one({"key": key})
    if x and uid in x["users"]: return "dup"
    if await RQ.count_documents({"users": uid}) >= MAX_OPEN: return "limit"
    if x: await RQ.update_one({"_id": x["_id"]}, {"$push": {"users": uid}, "$inc": {"n": 1}})
    else: await RQ.insert_one({"_id": rid(), "key": key, "name": name, "users": [uid], "n": 1, "at": time.time()})
    try: await K.bot.send_message(C.OWNER_ID, panel("📝 Story Request", f"<b>{html.escape(name)}</b>\n" + T("Requested by <b>{n}</b> user(s)", n=(x["n"] + 1) if x else 1)),
                                  reply_markup=IK([[B("📝 All Requests", "sq:list")]]))
    except Exception: pass
    return "ok"

def reply_text(r):
    return T({"ok": "✅ Request sent. You will get a message when it is added.", "dup": "You have already requested this story.",
              "limit": "You already have 5 open requests. Please wait for them.", "bad": "Write it like: <code>/request Story Name</code>"}[r])

def button(uid, text):
    LAST[uid] = text
    return IK([[B("📝 Request This Story", "sq:new")]])

async def screen():
    rows, lines = [], []
    async for x in RQ.find({}).sort([("n", -1), ("at", 1)]).limit(10):
        lines.append(f"{len(lines) + 1}. <b>{html.escape(x['name'])}</b> — {x['n']} 👤")
        rows.append([B(f"✅ Added #{len(lines)}", "sq:ok:" + x["_id"]), B(f"🗑 Remove #{len(lines)}", "sq:del:" + x["_id"])])
    return panel("📝 Story Requests", "\n".join(lines) or T("No open requests.")), IK(rows + [[B("⬅️ Back", "adm2")]])

@Client.on_message(filters.command("request") & filters.private)
async def request_cmd(c, m):
    await m.reply(reply_text(await add(m.from_user.id, " ".join(m.command[1:]))))

@Client.on_message(filters.command("requests") & filters.private & K.owner)
async def requests_cmd(c, m):
    txt, kb = await screen(); await m.reply(txt, reply_markup=kb)

@Client.on_callback_query(filters.regex(r"^sq:"))
async def cb(c, q):
    uid, p = q.from_user.id, q.data.split(":")
    if p[1] == "new":
        name = LAST.pop(uid, None)
        if not name: return await q.answer(T("Search the story again."), show_alert=True)
        await q.answer(); return await q.message.edit_text(reply_text(await add(uid, name)))
    if uid != C.OWNER_ID: return await q.answer(T("Admin only"), show_alert=True)
    if p[1] in ("ok", "del"):
        x = await RQ.find_one_and_delete({"_id": p[2]})
        if x and p[1] == "ok":
            for u in x["users"]:
                await K.tg("sendMessage", chat_id=u, parse_mode="HTML", text=T("✅ Your requested story <b>{n}</b> is added. Type its name to open it.", n=html.escape(x["name"])))
    await q.answer()
    txt, kb = await screen(); await q.message.edit_text(txt, reply_markup=kb)
