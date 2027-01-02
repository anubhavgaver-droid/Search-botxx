"""Batch posting to a channel:  /post -100xxxx 50 Story Name
Each button = one batch of episodes, 10 buttons per post. Buttons open the bot, so join / verification / payment all apply."""
import asyncio, html
from pyrogram import Client, filters
import config as C, core as K
from core import S, SET, owner
from ui import T, sc

PER_POST = 10
USE = "Use: <code>/post -100xxxxxxxxxx 50 Story Name</code>"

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

def pages(s, size, howto=""):
    """[(caption, keyboard)] one per post"""
    link = lambda a, b: f"https://t.me/{C.BOT_USERNAME}?start=gx_{s['_id']}_{a}-{b}"
    L = batches(s, size); out = []
    for i in range(0, len(L), PER_POST):
        part = L[i:i + PER_POST]
        btns = [{"text": f"EP {a} – {b}" if a != b else f"EP {a}", "url": link(a, b), "style": "primary"} for a, b in part]
        rows = [btns[j:j + 2] for j in range(0, len(btns), 2)]
        xa, xb, xn = K.ep_info(K.extras(s))
        if xn and i + PER_POST >= len(L): rows.append([{"text": f"💎 Extra EP {xa} – {xb}", "url": link(xa, xb), "style": "success"}])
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

@Client.on_message(filters.command("post") & filters.private & owner)
async def post_cmd(c, m):
    a = m.command[1:]
    if len(a) < 2: return await m.reply(T(USE))
    chat = int(a[0]) if a[0].lstrip("-").isdigit() else a[0]
    size, words = (int(a[1]), a[2:]) if a[1].isdigit() else (50, a[1:])
    q = " ".join(words).strip()
    if not q or not 1 <= size <= 500: return await m.reply(T(USE))
    names = await K.names(); code = next((k for k, v in names.items() if v.casefold() == q.casefold()), None)
    if not code:
        r = await K.find(q, 1, 85); code = r[0][2] if r else None
    if not code: return await m.reply(T("❌ Story not found."))
    s = await S.find_one({"_id": code}); howto = (await SET.find_one({"_id": "howto"}) or {}).get("v", "")
    P = pages(s, size, howto)
    if not P: return await m.reply(T("📭 No parts are available for this story yet."))
    note = await m.reply(T("📤 Posting {n} post(s)…", n=len(P)))
    for i, (cap, kb) in enumerate(P):
        r = await K.tg("sendPhoto", chat_id=chat, photo=s["photo"], caption=cap, parse_mode="HTML", reply_markup=kb)
        if not r.get("ok"):
            return await note.edit_text(T("❌ Stopped after {a} of {b} posts: {e}", a=i, b=len(P), e=html.escape(str(r.get("description")))))
        await asyncio.sleep(3)                          # channels allow about 20 posts a minute
    await note.edit_text(T("✅ {n} post(s) sent.", n=len(P)))
