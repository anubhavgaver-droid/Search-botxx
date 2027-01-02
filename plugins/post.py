"""Batch posting to a channel:  /post -100xxxx 50 Story Name
Each button = one batch of episodes, 10 buttons per post. Buttons open the bot, so join / verification / payment all apply."""
import asyncio, html
from pyrogram import Client, filters
import config as C, core as K
from core import S, SET, db, owner
from ui import T, sc

PER_POST = 10
USE = "Use: <code>/post -100xxxxxxxxxx 50 Story Name</code>  (optional at the end: <code>from 501</code>)"
BP = db.bposts              # _id "chat:code" = {size, start, ids}: what was already posted where

def batches(s, size):
    """[(from, to)] of the public episodes; the last one may be smaller. Batches with no episode are skipped."""
    nums = sorted(K._nums(K.public(s)["buttons"]))
    if not nums: return []
    first, last, have = nums[0], nums[-1], set(nums)
    start = ((first - 1) // size) * size + 1
    out = []
    for x in range(start, last + 1, size):
        a, b = max(x, first), min(x + size - 1, last)
        if have & set(range(a, b + 1)): out.append((a, b))
    return out

def pages(s, size, howto="", start=1):
    """[(caption, keyboard)] one per post"""
    link = lambda a, b: f"https://t.me/{C.BOT_USERNAME}?start=gx_{s['_id']}_{a}-{b}"
    L = [(max(a, start), b) for a, b in batches(s, size) if b >= start]; out = []
    for i in range(0, len(L), PER_POST):
        part = L[i:i + PER_POST]
        pr, fl = K.story_price(s), K.free_last(s)
        btns = [{"text": ("🔒 " if pr and a > fl else "") + (f"EP {a} – {b}" if a != b else f"EP {a}"), "url": link(a, b), "style": "primary"} for a, b in part]
        rows = [btns[j:j + 2] for j in range(0, len(btns), 2)]
        xa, xb, xn = K.ep_info(K.extras(s))
        if xn and i + PER_POST >= len(L): rows.append([{"text": f"💎 Extra EP {xa} – {xb}", "url": link(xa, xb), "style": "success"}])
        if pr: rows.append([{"text": f"🔓 Unlock All · ₹{pr:g}", "url": f"https://t.me/{C.BOT_USERNAME}?start=buy_{s['_id']}", "style": "success"}])
        if howto: rows.append([{"text": sc("📖 How To Open Episodes"), "url": howto, "style": "success"}])
        cap = f"🎧 <b>{html.escape(s['name'])}</b>\n\n<blockquote>📚 {sc('Episodes')} {part[0][0]} – {part[-1][1]}\n👇 {sc('Choose your episodes below')}</blockquote>"
        out.append((cap, {"inline_keyboard": rows}))
    return out

@Client.on_message(filters.command("howto") & filters.private & owner)
async def howto_cmd(c, m):
    v = m.command[1] if len(m.command) > 1 else ""
    if v.lower() != "off" and not v.startswith("https://"): return await m.reply(T("Use: <code>/howto https://t.me/...</code> or <code>/howto off</code>"))
    await SET.update_one({"_id": "howto"}, {"$set": {"v": "" if v.lower() == "off" else v}}, upsert=True)
    await m.reply(T("✅ Saved."))

def rich(s, cap, kb):
    img = f'<img src="{C.BASE_URL}/photo/{s["_id"]}"/>' if C.BASE_URL else ""
    return {"html": img + cap.replace("\n\n", "").replace("\n", "<br>") + K.rich_buttons(kb)}

async def send(chat, s, cap, kb):
    r = await K.tg("sendRichMessage", chat_id=chat, rich_message=rich(s, cap, kb))
    if r.get("ok") or r.get("error_code") in (429, 599): return r
    return await K.tg("sendPhoto", chat_id=chat, photo=s["photo"], caption=cap, parse_mode="HTML", reply_markup=kb)

async def edit(chat, mid, s, cap, kb):
    """-> 'ok' | 'gone' | error text"""
    r = await K.tg("editMessageText", chat_id=chat, message_id=mid, rich_message=rich(s, cap, kb))
    if not r.get("ok") and "no text" in str(r.get("description", "")).lower():      # it was sent as a photo
        r = await K.tg("editMessageCaption", chat_id=chat, message_id=mid, caption=cap, parse_mode="HTML", reply_markup=kb)
    d = str(r.get("description", "")).lower()
    if r.get("ok") or "not modified" in d: return "ok"
    return "gone" if "not found" in d or "message_id_invalid" in d else d

@Client.on_message(filters.command("post") & filters.private & owner)
async def post_cmd(c, m):
    a = list(m.command[1:]); start = None
    if len(a) > 3 and a[-2].lower() == "from" and a[-1].isdigit(): start = int(a[-1]); a = a[:-2]
    if len(a) < 2: return await m.reply(T(USE))
    chat = int(a[0]) if a[0].lstrip("-").isdigit() else a[0]
    size, words = (int(a[1]), a[2:]) if a[1].isdigit() else (None, a[1:])
    q = " ".join(words).strip()
    if not q or (size is not None and not 1 <= size <= 500): return await m.reply(T(USE))
    names = await K.names(); code = next((k for k, v in names.items() if v.casefold() == q.casefold()), None)
    if not code:
        r = await K.find(q, 1, 85); code = r[0][2] if r else None
    if not code: return await m.reply(T("❌ Story not found."))
    s = await S.find_one({"_id": code}); howto = (await SET.find_one({"_id": "howto"}) or {}).get("v", "")
    key = f"{chat}:{code}"; old = await BP.find_one({"_id": key}) or {}
    size = size or old.get("size", 50)
    ids = [] if start is not None else list(old.get("ids", []))       # "from N" starts a fresh set of posts
    start = start if start is not None else old.get("start", 1)
    P = pages(s, size, howto, start)
    if not P: return await m.reply(T("📭 No parts are available for this story yet."))
    note = await m.reply(T("📤 Working…"))
    new = updated = 0
    for i, (cap, kb) in enumerate(P):
        state = await edit(chat, ids[i], s, cap, kb) if i < len(ids) else "gone"
        if state == "ok": updated += 1
        elif state == "gone":
            r = await send(chat, s, cap, kb)
            if not r.get("ok"):
                return await note.edit_text(T("❌ Stopped: {e}. Run the command again to continue.", e=html.escape(str(r.get("description")))))
            mid = r["result"]["message_id"]; new += 1
            if i < len(ids): ids[i] = mid
            else: ids.append(mid)
        else: return await note.edit_text(T("❌ Stopped: {e}. Run the command again to continue.", e=html.escape(state)))
        await BP.update_one({"_id": key}, {"$set": {"size": size, "start": start, "ids": ids}}, upsert=True)
        await asyncio.sleep(3)
    await note.edit_text(T("✅ New posts: {n}. Old posts checked/updated: {u}.", n=new, u=updated))
