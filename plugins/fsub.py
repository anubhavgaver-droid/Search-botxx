"""Force subscribe: 8 channel slots. Each one is "normal" (user must join) or "request" (sending a join request is enough).
The bot must be an admin (with "invite users") in every channel."""
import asyncio, html, time
from pyrogram import Client, filters
import config as C, core as K
from core import B, IK, CFG, st, db
from ui import T, panel, sc
from plugins.verify import prompt

FJ_STEPS = {"fjid"}
REQ = db.joinreq                 # _id "uid:chat" = this user sent a join request
PEND = {}                        # uid -> (code, idx, rng): what to deliver after joining
SIZE = 8

def SLOTS():
    ch = CFG["fsub"]["ch"]; ch.extend([None] * (SIZE - len(ch)))      # settings saved with 4 slots grow to 8
    return ch

async def not_joined(uid):
    """channels the user still has to join (all checked at the same time, so the button answers quickly)"""
    chs = [ch for ch in SLOTS() if ch]
    ok = await asyncio.gather(*(joined(uid, ch) for ch in chs))
    return [ch for ch, y in zip(chs, ok) if not y]

async def joined(uid, ch):
    r = await K.tg("getChatMember", chat_id=ch["id"], user_id=uid)
    if r.get("ok"):
        m = r["result"]
        if m["status"] in ("creator", "administrator", "member") or (m["status"] == "restricted" and m.get("is_member")): return True
    else:
        d = str(r.get("description", "")).lower()
        if not any(x in d for x in ("user not found", "participant", "user_not_participant")):
            await K.log(f"#error\nForce subscribe: cannot check {ch['title']}: {d}")      # bot removed / not admin: never lock everybody out
            return True
    return ch["mode"] == "request" and bool(await REQ.find_one({"_id": f"{uid}:{ch['id']}"}))

async def gate(uid, code, idx, rng=None):
    """True = go on. False = the join message was sent instead"""
    if uid == C.OWNER_ID: return True
    missing = await not_joined(uid)
    if not missing: return True
    PEND[uid] = (code, idx, rng)
    rows = [[B(("📨 Request: " if ch["mode"] == "request" else "📢 Join: ") + ch["title"][:30], u=ch["link"], raw=True)] for ch in missing]
    await K.bot.send_message(uid, panel("📢 Join Required", T("Join the channel(s) below, then tap <b>I Have Joined</b>.")),
                             reply_markup=IK(rows + [[B("✅ I Have Joined", "fjc")]]))
    return False

@Client.on_chat_join_request()
async def join_request(c, r):
    if any(ch and ch["id"] == r.chat.id for ch in SLOTS()):
        await REQ.update_one({"_id": f"{r.from_user.id}:{r.chat.id}"}, {"$set": {"at": time.time()}}, upsert=True)

@Client.on_callback_query(filters.regex(r"^fjc$"))
async def check(c, q):
    uid = q.from_user.id; p = PEND.get(uid)
    if not p: return await q.answer(T("Open the story again and tap the button."), show_alert=True)
    if await not_joined(uid): return await q.answer(T("You have not joined all the channels yet."), show_alert=True)
    PEND.pop(uid, None); await q.answer()
    try: await q.message.delete()
    except Exception: pass
    from plugins.files import request
    await request(uid, p[0], p[1], rng=p[2])

# ---------------------------------------------------------------- admin panel
def screen():
    lines, rows = [], []
    for i, ch in enumerate(SLOTS()):
        lines.append(f"<b>{i + 1}.</b> " + (f"{html.escape(ch['title'])} — {sc(ch['mode'].title())}" if ch else sc("Empty")))
        rows.append([B(f"{i + 1}. " + (ch["title"][:25] if ch else "➕ Add Channel"), f"fj:s:{i}", raw=True)])
    return panel("📢 Force Subscribe", "\n".join(lines), T("Tap a slot to add, change or remove it.")), IK(rows + [[B("⬅️ Back", "adm2")]])

def slot(i):
    ch = SLOTS()[i]
    if not ch:
        return panel(f"Channel {i + 1}", T("Choose how users join.")), IK([[B("📢 Normal Join", f"fj:a:{i}:normal"), B("📨 Join Request", f"fj:a:{i}:request")], [B("⬅️ Back", "fj:menu")]])
    tick = lambda mode: "✅ " if ch["mode"] == mode else ""
    return panel(f"Channel {i + 1}", f"{html.escape(ch['title'])}\n<code>{ch['id']}</code>"), IK([
        [B(tick("normal") + "Normal", f"fj:m:{i}:normal", raw=True), B(tick("request") + "Request", f"fj:m:{i}:request", raw=True)],
        [B("🗑 Remove", f"fj:r:{i}")], [B("⬅️ Back", "fj:menu")]])

async def make_link(chat, mode):
    return await K.tg("createChatInviteLink", chat_id=chat, creates_join_request=mode == "request")

@Client.on_message(filters.command("fsub") & filters.private & K.owner)
async def fsub_cmd(c, m): txt, kb = screen(); await m.reply(txt, reply_markup=kb)

@Client.on_callback_query(filters.regex(r"^fj:"))
async def admin(c, q):
    if q.from_user.id != C.OWNER_ID: return await q.answer(T("Admin only"), show_alert=True)
    p = q.data.split(":"); m = q.message
    if p[1] == "menu": txt, kb = screen(); return await m.edit_text(txt, reply_markup=kb)
    i = int(p[2])
    if p[1] == "a":
        await q.answer()
        return await prompt(q.from_user.id, "fjid", T("Send the channel ID (-100...) or @username. The bot must be an admin there."), slot=i, mode=p[3])
    if p[1] == "r": SLOTS()[i] = None; await K.save_cfg("fsub")
    if p[1] == "m":
        ch = SLOTS()[i]
        if ch["mode"] == p[3]: return await q.answer()
        r = await make_link(ch["id"], p[3])
        if not r.get("ok"): return await q.answer(str(r.get("description"))[:190], show_alert=True)
        ch["mode"], ch["link"] = p[3], r["result"]["invite_link"]; await K.save_cfg("fsub")
    txt, kb = slot(i); await m.edit_text(txt, reply_markup=kb)

async def fj_input(m, s):
    uid, t = m.from_user.id, m.text.strip()
    chat = int(t) if t.lstrip("-").isdigit() else "@" + t.split("/")[-1].lstrip("@")
    r = await K.tg("getChat", chat_id=chat)
    if not r.get("ok"): return await m.reply(T("❌ Chat not found. Add the bot there as an admin, then send the ID again."))
    info = r["result"]; link = await make_link(info["id"], s["mode"])
    if not link.get("ok"): return await m.reply(T("❌ Could not create an invite link. Give the bot the 'invite users' admin right."))
    st.pop(uid, None)
    SLOTS()[s["slot"]] = {"id": info["id"], "title": info.get("title") or str(chat), "link": link["result"]["invite_link"], "mode": s["mode"]}
    await K.save_cfg("fsub")
    txt, kb = screen(); await m.reply(txt, reply_markup=kb)
