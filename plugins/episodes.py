"""Send All / Select Range for a story whose episodes are single files (EP 1 ... EP N)."""
import re, time
from pyrogram import Client, filters
from pyrogram.enums import ChatType, ParseMode
import config as C
import core as K
from core import B, IK, S, flow, ep_info
from ui import T, panel
from plugins.files import request, FULL

RW = {}            # uid -> (story code, time): waiting for a typed range like "5-12"
CHUNK, PER_PAGE = 10, 12

async def _story(code):
    s = await S.find_one({"_id": code}, {"photo": 0}); return s

async def range_menu(target, code, page=0, edit=False, card=False):
    """card = True: only the buttons under the story card change, the card itself stays"""
    s = await _story(code)
    if not s or not ep_info(K.public(s))[2]:
        return await (K.bot.send_message(target, T("📭 No parts are available for this story yet.")) if isinstance(target, int) else target.reply(T("📭 No parts are available for this story yet.")))
    a, b, n = ep_info(K.public(s)); starts = list(range(a, b + 1, CHUNK)); pages = (len(starts) + PER_PAGE - 1) // PER_PAGE
    page = max(0, min(page, pages - 1)); cur = starts[page * PER_PAGE:(page + 1) * PER_PAGE]
    uid = target if isinstance(target, int) else target.chat.id
    shut = K.story_price(s) and not await K.bought(uid, code) and not await K.perk(uid, "skipver"); fl = K.free_last(s)
    rows, row = [], []
    for x in cur:
        y = min(x + CHUNK - 1, b); row.append(B(("🔒 " if shut and x > fl else "") + (f"{x}-{y}" if y != x else str(x)), f"gx:{code}:{x}-{y}", raw=True))
        if len(row) == 2: rows.append(row); row = []
    if row: rows.append(row)
    c = ":c" if card else ""
    nav = ([B("◀️ Prev", f"gr:{code}:{page - 1}{c}")] if page else []) + ([B("Next ▶️", f"gr:{code}:{page + 1}{c}")] if page + 1 < pages else [])
    if nav: rows.append(nav)
    rows.append([B("✍️ Type My Range", "gc:" + code, style="primary")]); rows.append([B("📦 Send All", "ga:" + code, style="success")])
    rows.append([B("⬅️ Back", "gb:" + code + c)] + ([] if card else [B("❌ Close", "gz:x", style="danger")]))
    if card: return await K.set_card_buttons(target.chat.id, target.id, s, IK(rows))
    txt = panel("🎯 " + s["name"][:40], T("🎞 Total episodes: <b>{n}</b>", n=K.ep_count(s["buttons"])), T("Pick a range 👇"))
    if isinstance(target, int): return await K.bot.send_message(target, txt, parse_mode=ParseMode.HTML, reply_markup=IK(rows))      # from a group: the menu goes to the user's private chat
    return await (target.edit_text(txt, reply_markup=IK(rows)) if edit else target.reply(txt, reply_markup=IK(rows)))

@Client.on_callback_query(filters.regex(r"^(ga|gr|gx|gc|gb|gz):"))
async def cb(c, q):
    uid, p = q.from_user.id, q.data.split(":"); act, code = p[0], p[1]
    if act == "gz":                                          # Close: remove the menu
        await q.answer()
        try: return await q.message.delete()
        except Exception: return
    s = await _story(code)
    if not s: return await q.answer(T("Story not found"), show_alert=True)
    if act == "gb":                                          # Back: Send All / Select Range
        a, b, n = ep_info(s); await q.answer()
        if len(p) > 2 and q.message:                          # on the story card: put the two buttons back
            return await K.set_card_buttons(q.message.chat.id, q.message.id, s, K.story_kb(s))
        return await q.message.edit_text(panel("📖 " + s["name"][:50], T("🎞 Total episodes: <b>{n}</b>", n=K.ep_count(s["buttons"])), T("Choose 👇")),
                                         reply_markup=IK([[B(f"📦 Send All ({n})", "ga:" + code, style="success")], [B("🎯 Select Range", "gr:" + code, style="primary")], [B("❌ Close", "gz:x", style="danger")]]))
    if q.message and q.message.chat and q.message.chat.type not in (ChatType.PRIVATE, ChatType.BOT) and act in ("ga", "gr"):
        # tapped in a GROUP: everybody keeps seeing only the search card; the files / the range menu go to this user's private chat
        r = await K.tg("sendChatAction", chat_id=uid, action="typing")
        if not r.get("ok"): return await q.answer(url=f"https://t.me/{C.BOT_USERNAME}?start={act}_{code}")       # never started the bot: open it, it continues there
        await q.answer(T("📩 Sent to your private chat"))
        return await (request(uid, code, FULL) if act == "ga" else range_menu(uid, code))
    if act == "ga": await q.answer(); return await request(uid, code, FULL)
    if act == "gr":
        await q.answer()
        page = int(p[2]) if len(p) > 2 and p[2] != "new" else 0
        card = len(p) > 2 and (p[2] == "new" or p[-1] == "c")
        return await range_menu(q.message or uid, code, page, edit=True, card=card and bool(q.message))
    if act == "gx":
        a, b = map(int, p[2].split("-")); await q.answer(); return await request(uid, code, FULL, rng=(a, b))
    if act == "gc":
        a, b, n = ep_info(s); RW[uid] = (code, time.time()); await q.answer()
        return await q.message.reply(panel("✍️ " + T("Type Your Range"), T("Send the episode range, like <code>1-10</code> or <code>1 to 10</code>.\nOne number sends only that episode."),
                                           T("Available: {a} to {b}", a=a, b=b)))

async def _waiting(_, __, m): return bool(m.from_user) and m.from_user.id in RW and time.time() - RW[m.from_user.id][1] < 600
RANGE = re.compile(r"^\s*(\d{1,4})\s*(?:-|–|—|to|se|tak|तक|से)?\s*(\d{1,4})?\s*$", re.I)

@Client.on_message(filters.private & filters.text & filters.create(_waiting) & ~flow & ~filters.regex(r"^/"))
async def typed_range(c, m):
    uid = m.from_user.id; code = RW[uid][0]; s = await _story(code)
    r = RANGE.match(m.text)
    if not r: return await m.reply(T("❌ Send it like <code>1-10</code> or <code>1 to 10</code>."))
    a = int(r.group(1)); b = int(r.group(2) or a)
    if a > b: a, b = b, a
    lo, hi, n = ep_info(s)
    if b < lo or a > hi: return await m.reply(T("❌ Available episodes are {a} to {b}. Send a range inside it.", a=lo, b=hi))
    RW.pop(uid, None)
    await request(uid, code, FULL, rng=(max(a, lo), min(b, hi)))
