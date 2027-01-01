"""Growth tools: likes, offers (combos + weekly premium), refer & earn, story of the day, conversion stats, admin screen."""
import asyncio, datetime, html, random, time
from pyrogram import Client, filters
from pyrogram.errors import FloodWait
import config as C, core as K
from core import B, IK, CFG, S, U, st, rid, db
from ui import T, bq, panel, sc
from plugins.verify import prompt

GT_STEPS = {"gtref", "gtsod", "gtcombo"}
G = lambda: CFG["growth"]
money = lambda x: f"{float(x):g}"
REF = db.refs

# =============================================================== Like
@Client.on_callback_query(filters.regex(r"^lv:"))
async def like_cb(c, q):
    uid, code = q.from_user.id, q.data[3:]; key = f"{uid}:{code}"
    if not await S.find_one({"_id": code}, {"_id": 1}): return await q.answer(T("Story not found"), show_alert=True)
    if await K.LIKES.find_one({"_id": key}): await K.LIKES.delete_one({"_id": key}); inc = -1
    else: await K.LIKES.insert_one({"_id": key, "uid": uid, "code": code, "at": time.time()}); inc = 1
    await S.update_one({"_id": code}, {"$inc": {"likes": inc}})
    s = await S.find_one({"_id": code}, {"photo": 0})
    await q.answer(T("❤️ Liked · {n} likes", n=s.get("likes", 0)) if inc > 0 else T("💔 Like removed"))
    try: await q.message.edit_caption(K.cap(s, await K.FOL.count_documents({"code": code})), reply_markup=await K.card_kb(s, uid))      # the numbers on the card move
    except Exception: pass

# =============================================================== Offers: combos + premium plans
async def offers_screen():
    combos = [x async for x in K.COMBO.find({"on": True})]
    plans = CFG["premium"]["plans"] if CFG["premium"]["on"] else []
    if not combos and not plans: return panel("🎁 Offers", T("No offers right now. Please check again soon.")), IK([[B("⬅️ Back", "home")]])
    lines, rows = [], []
    for x in combos:
        names = []; worth = 0
        for code in x["codes"]:
            s = await S.find_one({"_id": code}, {"name": 1, "pay": 1})
            if s: names.append(html.escape(s["name"])); worth += K.story_price(s)
        save = f"  ({T('save ₹{x}', x=money(worth - x['price']))})" if worth > x["price"] else ""
        lines.append(f"🎁 <b>{html.escape(x['name'])}</b> — ₹{money(x['price'])}{save}\n" + bq("\n".join("• " + n for n in names)))
        rows.append([B(f"🎁 {x['name']} • ₹{money(x['price'])}", "bs:c:" + x["id"] if "id" in x else "bs:c:" + x["_id"], style="success", raw=True)])
    for p in plans:
        lines.append(f"💎 <b>{html.escape(p['name'])}</b> — {p['days']} days — ₹{money(p['price'])}")
        rows.append([B(f"💎 {p['name']} • {p['days']}d • ₹{money(p['price'])}", "bs:p:" + p["id"], style="primary", raw=True)])
    foot = T("Combos unlock every story inside for good. Premium skips verification and keeps your files.")
    return panel("🎁 Offers", "\n\n".join(lines), foot), IK(rows + [[B("⬅️ Back", "home")]])

@Client.on_message(filters.command("offers") & filters.private)
async def offers_cmd(c, m): txt, kb = await offers_screen(); await m.reply(txt, reply_markup=kb)

@Client.on_callback_query(filters.regex(r"^of:menu$"))
async def offers_cb(c, q): txt, kb = await offers_screen(); await q.answer(); await q.message.edit_text(txt, reply_markup=kb)

# =============================================================== Refer & earn
async def refer_screen(uid):
    r = G()["refer"]; link = f"https://t.me/{C.BOT_USERNAME}?start=r_{uid}"
    n = await REF.count_documents({"by": uid})
    body = T("🤝 Friends joined: <b>{n}</b>\n⏳ Reward: <b>{h} hours</b> of Premium for every new friend", n=n, h=r["hours"])
    share = f"https://t.me/share/url?url={link}&text=" + "Listen%20to%20audio%20stories%20here"
    return (panel("🤝 Refer & Earn", body + "\n\n" + T("Your link:") + f"\n<code>{link}</code>", T("Premium skips verification and keeps your files. Share your link!")),
            IK([[B("📤 Share My Link", u=share, style="success")], [B("⬅️ Back", "home")]]))

@Client.on_message(filters.command("refer") & filters.private)
async def refer_cmd(c, m):
    if not G()["refer"]["on"]: return await m.reply(T("Referrals are not available right now."))
    txt, kb = await refer_screen(m.from_user.id); await m.reply(txt, reply_markup=kb)

@Client.on_callback_query(filters.regex(r"^rl:menu$"))
async def refer_cb(c, q):
    if not G()["refer"]["on"]: return await q.answer(T("Referrals are not available right now."), show_alert=True)
    txt, kb = await refer_screen(q.from_user.id); await q.answer(); await q.message.edit_text(txt, reply_markup=kb)

async def reward_referrer(u, ref):
    """called for a brand-new user who started the bot with someone's link"""
    r = G()["refer"]
    if not r["on"] or not str(ref).isdigit() or int(ref) == u.id: return
    ref = int(ref)
    if not await U.find_one({"_id": ref}, {"_id": 1}): return
    if await REF.count_documents({"by": ref}) >= r["max"]: return
    try: await REF.insert_one({"_id": u.id, "by": ref, "at": time.time()})
    except Exception: return
    until = await K.grant(ref, r["hours"] * 3600)
    try: await K.bot.send_message(ref, panel("🎉 New Friend Joined", T("👤 {n} joined with your link.\n💎 +{h} hours of Premium (till {u})", n=html.escape(u.first_name or "-"), h=r["hours"], u=K.fmt_ist(until))))
    except Exception: pass

# =============================================================== Story of the Day
async def sod_loop():
    while True:
        try:
            g = G()["sod"]; now = K.ist()
            if g["on"] and now.hour >= g["hour"] and g["last"] != K.today(): await post_sod()
        except Exception: pass
        await asyncio.sleep(600)

async def post_sod():
    g = G()["sod"]; tgs = await K.targets()
    pool = [x async for x in S.find({"_id": {"$type": "string"}, "buttons.0": {"$exists": True}}, {"name": 1, "views": 1}).sort("views", -1).limit(8) if x["_id"] != g.get("code")]
    if not pool or not tgs: return
    code = random.choice(pool)["_id"]; s = await S.find_one({"_id": code})
    cap = "🌟 <b>" + T("Story of the Day") + "</b>\n\n" + K.cap(s, await K.FOL.count_documents({"code": code}))
    b, a = K.links(code); kb = {"inline_keyboard": [[{"text": sc("📱 Open in Mini App"), "style": "primary", "url": a}, {"text": sc("🤖 Open in Bot"), "style": "success", "url": b}]]}
    for t in tgs:
        r = await K.tg("sendPhoto", chat_id=t["id"], photo=s["photo"], caption=cap, parse_mode="HTML", reply_markup=kb)
        if r.get("error_code") == 429: await asyncio.sleep(r.get("parameters", {}).get("retry_after", 3) + 1)
        await asyncio.sleep(0.2)
    g["last"], g["code"] = K.today(), code; await K.save_cfg("growth")
    await K.log(f"#story_of_the_day\n📖 {s['name']}\n📤 {len(tgs)} chats")

# =============================================================== admin
async def screen():
    n = await K.COMBO.count_documents({})
    r, g = G()["refer"], G()["sod"]
    body = T("🤝 Refer & Earn: <b>{a}</b>  ({h}h per friend)\n🌟 Story of the Day: <b>{b}</b>  (at {t}:00 IST)\n🎁 Combo offers: <b>{c}</b>", a=sc("ON" if r["on"] else "OFF"), h=r["hours"], b=sc("ON" if g["on"] else "OFF"), t=g["hour"], c=n)
    rows = [[B("🤝 Refer - " + ("✅" if r["on"] else "❌"), "gt:rt"), B(f"⏳ Reward: {r['hours']}h", "gt:rh")],
            [B("🌟 Story of the Day - " + ("✅" if g["on"] else "❌"), "gt:st"), B(f"🕗 Time: {g['hour']}:00", "gt:sh")],
            [B("🎁 Combos", "gt:cb"), B("📈 Conversion", "gt:cv")], [B("« Back", "adm2")]]
    return panel("🚀 Growth Tools", body, T("Combos, weekly premium, referrals and daily posts.")), IK(rows)

async def combos_screen():
    L = [x async for x in K.COMBO.find({})]; rows = []; lines = []
    for x in L:
        lines.append(f"🎁 <b>{html.escape(x['name'])}</b> — ₹{money(x['price'])} — {len(x['codes'])} stories {'✅' if x.get('on', True) else '❌'}")
        rows.append([B(f"🗑 {x['name'][:24]}", "gt:cd:" + x["_id"], raw=True), B("On/Off", "gt:ct:" + x["_id"])])
    return (panel("🎁 Combo Offers", "\n".join(lines) or T("No combos yet."), T("Users see them under 🎁 Offers.")),
            IK(rows + [[B("➕ New Combo", "gt:cn")], [B("« Back", "gt:menu")]]))

async def conversion():
    free = {x["_id"]: x["n"] async for x in K.FREEG.aggregate([{"$group": {"_id": "$code", "n": {"$sum": 1}}}])}
    hit = {x["_id"]: x["n"] async for x in K.FREEG.aggregate([{"$match": {"hit": True}}, {"$group": {"_id": "$code", "n": {"$sum": 1}}}])}
    buy = {x["_id"]: (x["n"], x["t"]) async for x in K.BUY.aggregate([{"$group": {"_id": "$code", "n": {"$sum": 1}, "t": {"$sum": "$amt"}}}])}
    codes = sorted(set(free) | set(buy), key=lambda c: -buy.get(c, (0, 0))[1])[:10]
    names = {x["_id"]: x["name"] async for x in S.find({"_id": {"$in": codes}}, {"name": 1})}
    L = []
    for c in codes:
        n, t = buy.get(c, (0, 0)); h = hit.get(c, 0); pct = f"{min(100, round(100 * n / h))}%" if h else "-"
        L.append(f"<b>{html.escape(names.get(c, '?')[:26])}</b>\n   " + T("🎁 free {f} · 🚧 limit hit {h} · 💳 bought {n} ({p}) · ₹{t}", f=free.get(c, 0), h=h, n=n, p=pct, t=money(t)))
    paid = {x["_id"]: (x["n"], x["t"]) async for x in db.orders.aggregate([{"$match": {"status": "paid"}}, {"$group": {"_id": {"$substr": ["$code", 0, 2]}, "n": {"$sum": 1}, "t": {"$sum": "$price"}}}])}
    extra = T("🎁 Combos sold: <b>{n}</b> (₹{t})\n💎 Premium sold: <b>{m}</b> (₹{u})", n=paid.get("c:", (0, 0))[0], t=money(paid.get("c:", (0, 0))[1]), m=paid.get("p:", (0, 0))[0], u=money(paid.get("p:", (0, 0))[1]))
    return panel("📈 Which Stories Sell", "\n\n".join(L) or T("No data yet."), extra)

@Client.on_callback_query(filters.regex(r"^gt:"))
async def gt_cb(c, q):
    uid, d, m = q.from_user.id, q.data, q.message; p = d.split(":")
    if uid != C.OWNER_ID: return await q.answer(T("Admin only"), show_alert=True)
    sv = lambda: K.save_cfg("growth"); r, g = G()["refer"], G()["sod"]
    if d == "gt:menu": txt, kb = await screen(); return await m.edit_text(txt, reply_markup=kb)
    if p[1] == "rt": r["on"] = not r["on"]; await sv(); txt, kb = await screen(); return await m.edit_text(txt, reply_markup=kb)
    if p[1] == "st": g["on"] = not g["on"]; await sv(); txt, kb = await screen(); return await m.edit_text(txt, reply_markup=kb)
    if p[1] == "rh": await q.answer(); return await prompt(uid, "gtref", T("⏳ Send how many hours of Premium a user gets for each new friend (1 to 720)."))
    if p[1] == "sh": await q.answer(); return await prompt(uid, "gtsod", T("🕗 Send the hour (0 to 23, Kolkata time) when the Story of the Day is posted."))
    if p[1] == "cb": txt, kb = await combos_screen(); return await m.edit_text(txt, reply_markup=kb)
    if p[1] == "cn": await q.answer(); return await prompt(uid, "gtcombo", T("🎁 Send the combo like this:\n<code>Name | price | story 1, story 2, story 3</code>"))
    if p[1] == "cd": await K.COMBO.delete_one({"_id": p[2]}); txt, kb = await combos_screen(); return await m.edit_text(txt, reply_markup=kb)
    if p[1] == "ct":
        x = await K.COMBO.find_one({"_id": p[2]}); await K.COMBO.update_one({"_id": p[2]}, {"$set": {"on": not x.get("on", True)}}); txt, kb = await combos_screen(); return await m.edit_text(txt, reply_markup=kb)
    if p[1] == "cv": return await m.edit_text(await conversion(), reply_markup=IK([[B("« Back", "gt:menu")]]))

async def gt_input(m, s):
    uid, t, step = m.from_user.id, m.text.strip(), s["step"]; st.pop(uid, None); r, g = G()["refer"], G()["sod"]
    back = IK([[B("« Back", "gt:menu")]])
    if step == "gtref":
        if not t.isdigit() or not 1 <= int(t) <= 720: st[uid] = s; return await m.reply(T("❌ Send a number from 1 to 720."))
        r["hours"] = int(t); await K.save_cfg("growth"); return await m.reply(T("✅ Saved."), reply_markup=back)
    if step == "gtsod":
        if not t.isdigit() or int(t) > 23: st[uid] = s; return await m.reply(T("❌ Send a number from 0 to 23."))
        g["hour"] = int(t); await K.save_cfg("growth"); return await m.reply(T("✅ Saved."), reply_markup=back)
    if step == "gtcombo":
        parts = [x.strip() for x in t.split("|")]
        try: name, price, names = parts[0], float(parts[1].replace("₹", "")), [x.strip() for x in parts[2].split(",") if x.strip()]; assert name and price > 0 and len(names) >= 2
        except Exception: st[uid] = s; return await m.reply(T("❌ Use: <code>Name | price | story 1, story 2, story 3</code> (at least 2 stories)."))
        allnames = await K.names(); codes, bad = [], []
        for n in names:
            code = next((k for k, v in allnames.items() if v.casefold() == n.casefold()), None)
            if not code: r_ = await K.find(n, 1, 85); code = r_[0][2] if r_ else None
            (codes.append(code) if code else bad.append(n))
        if bad: st[uid] = s; return await m.reply(T("❌ Story not found: {n}", n=html.escape(", ".join(bad))))
        await K.COMBO.insert_one({"_id": rid(), "name": name, "price": price, "codes": list(dict.fromkeys(codes)), "on": True, "at": time.time()})
        return await m.reply(T("✅ Combo saved."), reply_markup=IK([[B("🎁 Combos", "gt:cb")]]))
