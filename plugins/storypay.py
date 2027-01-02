"""Per-story one-time payment.
 - admin: every story has its own price + ON/OFF; bulk price for all Ongoing / Completed stories; own UPI + Gmail (IMAP) auto-verify settings
 - user : "Buy Story" -> QR for the exact amount -> payment mail is read from Gmail -> story unlocked forever
          (no verification, forwarding / saving allowed, no auto-delete, new episodes included)
"""
import asyncio, calendar, datetime, email, email.utils, html, imaplib, io, logging, random, re, time, urllib.parse
from email.header import decode_header, make_header
from pyrogram import Client, filters
from pyrogram.enums import ParseMode
import config as C, core as K
from core import B, IK, CFG, S, U, st, rid, db
from ui import T, bq, panel, sc
from plugins.verify import prompt

try: import segno
except ImportError: segno = None

H = ParseMode.HTML
BUY, ORD, MAILS = db.buys, db.orders, db.mails           # buyers, orders, mails already read
SP = lambda: CFG["spay"]
IM = lambda: CFG["spay"]["imap"]
SP_STEPS = {"spprice", "spall", "spupi", "spname", "spmail", "sppw", "spsender", "spexp", "spfree", "spftl", "spsfree"}
money = lambda x: f"{float(x):g}"
SSF = {"_id": {"$type": "string"}, "name": {"$exists": True}}
SPW = {}                      # uid -> order waiting for a screenshot (manual mode)
LATE = 10800                  # an order's amount is not reused for 3 hours
SLACK = 60                    # seconds: mail delivery delay allowed after the check window

# =====================================================================================================
#  Gmail (IMAP) reader
# =====================================================================================================
CREDIT = ("credited", "received", "deposited", "credit alert", "paid you", "sent you")
AMT = [re.compile(r"(?:rs\.?|inr|₹)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)", re.I),
       re.compile(r"([0-9][0-9,]*(?:\.[0-9]{1,2})?)\s*(?:rs\b|inr\b|rupees)", re.I)]

def amounts(text):
    """credit amounts found in a bank / UPI alert mail (debit mails are ignored)"""
    low = text.lower()
    if not any(w in low for w in CREDIT): return []
    if "debited" in low and "credited" not in low: return []
    out = set()
    for rx in AMT:
        for x in rx.findall(text):
            try: out.add(round(float(x.replace(",", "")), 2))
            except ValueError: pass
    return sorted(out)

def _text(msg):
    subj = str(make_header(decode_header(msg.get("Subject", ""))))
    plain, htm = [], []
    for part in msg.walk():
        ct = part.get_content_type()
        if ct not in ("text/plain", "text/html"): continue
        try: body = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "ignore")
        except Exception: continue
        (plain if ct == "text/plain" else htm).append(body)
    body = "\n".join(plain) or re.sub(r"<[^>]+>", " ", "\n".join(htm))
    return subj + "\n" + html.unescape(re.sub(r"\s+", " ", body))

def _imap(known, test=False):
    """blocking: returns [(message-id, text)] for mails we have not read yet (runs in a thread)"""
    c = IM(); M = imaplib.IMAP4_SSL("imap.gmail.com", timeout=25)
    try:
        M.login(c["email"], c["pw"]); M.select("INBOX", readonly=True)
        since = (datetime.date.today() - datetime.timedelta(days=1)).strftime("%d-%b-%Y")
        crit = ["SINCE", since] + (["FROM", f'"{c["sender"]}"'] if c["sender"] else [])
        typ, data = M.search(None, *crit); nums = data[0].split()[-40:]
        if test: return len(nums)
        out = []
        for n in nums:
            typ, h = M.fetch(n, "(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)])")
            mid = (h[0][1].decode(errors="ignore").split(":", 1)[-1].strip() if h and h[0] else "") or f"n{n.decode()}"
            if mid in known: continue
            typ, d = M.fetch(n, "(INTERNALDATE BODY.PEEK[])")
            msg = email.message_from_bytes(d[0][1]); ts = 0.0
            try:
                raw = d[0][0].decode(errors="ignore"); m_ = re.search(r'INTERNALDATE "([^"]+)"', raw)
                if m_: ts = email.utils.mktime_tz(email.utils.parsedate_tz(m_.group(1)))               # when Gmail received the mail
            except Exception: pass
            if not ts:
                try: ts = email.utils.parsedate_to_datetime(msg["Date"]).timestamp()
                except Exception: ts = time.time()
            out.append((mid, _text(msg), ts))
        return out
    finally:
        try: M.logout()
        except Exception: pass

_lock, _last = asyncio.Lock(), {"t": 0}
async def poll_once(force=False):
    c = IM()
    if not (c["on"] and c["email"] and c["pw"]): return
    if time.time() - _last["t"] < (6 if force else 20): return
    async with _lock:
        _last["t"] = time.time()
        win = IM()["expire_m"] * 60 + SLACK
        pend = await ORD.count_documents({"status": {"$in": ["pending", "expired"]}, "at": {"$gt": time.time() - win - 600}})
        if not pend: return
        known = {x["_id"] async for x in MAILS.find({"at": {"$gt": time.time() - 2 * 86400}}, {"_id": 1})}
        try: mails = await asyncio.to_thread(_imap, known)
        except Exception as e:
            logging.warning("gmail poll: %s", e); return
        for mid, text, ts in mails:
            await MAILS.update_one({"_id": mid}, {"$set": {"at": time.time()}}, upsert=True)
            for a in amounts(text):
                # the mail must have arrived AFTER the order was made, and inside its check window (nothing from before the order counts)
                o = await ORD.find_one({"amt": a, "at": {"$lte": ts, "$gte": ts - win}, "status": {"$in": ["pending", "expired"]}}, sort=[("at", 1)])
                if o: await approve(o["_id"], "auto (Gmail)"); break

async def payment_watcher():
    await MAILS.create_index("at", expireAfterSeconds=259200)
    while True:
        try:
            exp = SP()["imap"]["expire_m"] * 60
            for o in await ORD.find({"status": "pending", "at": {"$lt": time.time() - exp}}).to_list(50):
                await ORD.update_one({"_id": o["_id"], "status": "pending"}, {"$set": {"status": "expired"}})
                if o.get("mid"): K.bg(K.tg("deleteMessage", chat_id=o["uid"], message_id=o["mid"]))       # the QR is no longer valid
            await poll_once()
        except Exception: logging.exception("payment_watcher")
        await asyncio.sleep(25)

# =====================================================================================================
#  Order, approval
# =====================================================================================================
async def item(arg):
    """what is being bought: a story, a combo ('c:id') or a premium plan ('p:id') -> (pseudo story with name / price, kind)"""
    if arg.startswith("c:"):
        x = await K.COMBO.find_one({"_id": arg[2:], "on": True})
        return ({"_id": arg, "name": "🎁 " + x["name"], "pay": {"on": True, "price": x["price"]}, "combo": x}, "combo") if x else (None, "combo")
    if arg.startswith("p:"):
        x = next((p for p in CFG["premium"]["plans"] if p["id"] == arg[2:]), None)
        return ({"_id": arg, "name": "💎 " + x["name"], "pay": {"on": True, "price": x["price"]}, "plan": x}, "plan") if x and CFG["premium"]["on"] else (None, "plan")
    if arg.startswith("x:"):
        x = await S.find_one({"_id": arg[2:]})
        return ({"_id": arg, "name": "💎 " + x["name"] + " (Extra)", "pay": {"on": True, "price": x["extra_price"]}}, "extra") if x and x.get("extra_price") else (None, "extra")
    return await S.find_one({"_id": arg}), "story"

async def approve(oid, by):
    o = await ORD.find_one_and_update({"_id": oid, "status": {"$in": ["pending", "expired"]}}, {"$set": {"status": "paid", "by": by, "ts": time.time()}})
    if not o: return False
    code = o["code"]; kb = None
    if o.get("mid"): K.bg(K.tg("deleteMessage", chat_id=o["uid"], message_id=o["mid"]))
    if code.startswith("p:"):                                              # a premium plan
        x = next((p for p in CFG["premium"]["plans"] if p["id"] == code[2:]), None)
        until = await K.grant(o["uid"], (x["days"] if x else 7) * 86400)
        title, body, foot = "💎 Premium Activated", T("💎 <b>{n}</b>\n💰 Paid: ₹{a}\n⏳ Till: {u}", n=html.escape(o["name"]), a=money(o["price"]), u=K.fmt_ist(until)), T("No verification, forwarding allowed and your files are kept.")
    elif code.startswith("c:"):                                            # a combo: every story inside is unlocked for good
        x = await K.COMBO.find_one({"_id": code[2:]}) or {"codes": []}
        for sc_ in x["codes"]: await BUY.update_one({"_id": f"{o['uid']}:{sc_}"}, {"$set": {"uid": o["uid"], "code": sc_, "amt": round(o["price"] / max(1, len(x["codes"])), 2), "at": time.time(), "oid": oid}}, upsert=True)
        title, body, foot = "🎉 Combo Unlocked", T("🎁 <b>{n}</b>\n📚 {c} stories\n💰 Paid: ₹{a}", n=html.escape(o["name"]), c=len(x["codes"]), a=money(o["price"])), T("All of them are yours forever, new episodes included.")
    elif code.startswith("x:"):                                            # extra episodes of one story
        await BUY.update_one({"_id": f"{o['uid']}:{code}"}, {"$set": {"uid": o["uid"], "code": code, "amt": o["price"], "at": time.time(), "oid": oid}}, upsert=True)
        x = await S.find_one({"_id": code[2:]}) or {}; a, b, n = K.ep_info(K.extras(x))
        title, body, foot = "🎉 Extra Episodes Unlocked", T("📖 <b>{n}</b>\n💰 Paid: ₹{a}", n=html.escape(o["name"]), a=money(o["price"])), T("New extra episodes of this story are included.")
        if n: kb = IK([[B("📥 Get Extra Episodes", "ex:" + code[2:], style="success")]])
    else:
        await BUY.update_one({"_id": f"{o['uid']}:{code}"}, {"$set": {"uid": o["uid"], "code": code, "amt": o["price"], "at": time.time(), "oid": oid}}, upsert=True)
        title, body, foot = "🎉 Story Unlocked", T("📖 <b>{n}</b>\n💰 Paid: ₹{a}", n=html.escape(o["name"]), a=money(o["price"])), T("Yours forever: no verification, forwarding and saving allowed, files are not deleted, and new episodes are included.")
        kb = IK([[B("📖 Open Story", "st:" + code, style="success")]])
    try: await K.bot.send_message(o["uid"], panel(title, body, foot), reply_markup=kb)
    except Exception: pass
    await K.log(f"#story_payment\n👤 {o['uid']}\n📖 {o['name']}\n💰 ₹{money(o['price'])} (paid ₹{money(o['amt'])})\n✅ {by}")
    return True

async def new_order(uid, code, s):
    cfg, price = SP(), float(s["pay"]["price"]); now = time.time()
    old = await ORD.find_one({"uid": uid, "code": code, "status": "pending"})
    if old and now - old["at"] < cfg["imap"]["expire_m"] * 60: return old, False
    if old: await ORD.update_one({"_id": old["_id"]}, {"$set": {"status": "expired"}})
    amt = price
    if cfg["imap"]["on"] and cfg["imap"]["unique"]:       # a few paise on top make every payment recognisable in the mail
        used = {x["amt"] async for x in ORD.find({"at": {"$gt": now - LATE}}, {"amt": 1})}
        cands = [round(price + p / 100, 2) for p in range(1, 100)]
        amt = random.choice([a for a in cands if a not in used] or cands)
    o = {"_id": rid() + rid(), "uid": uid, "code": code, "name": s["name"], "price": price, "amt": amt, "status": "pending", "at": now}
    await ORD.insert_one(o); return o, True

def qr_png(link):
    if not segno: return None
    b = io.BytesIO(); segno.make(link, error="m").save(b, kind="png", scale=9, border=3, dark="#111111", light="#ffffff"); b.seek(0); b.name = "pay.png"; return b

def pay_kb(o, auto):
    rows = [[B("✅ I Have Paid - Verify", "bv:" + o["_id"], style="success")] if auto else [B("📸 Send Screenshot", "bss:" + o["_id"], style="success")],
            [B("❌ Cancel", "bx:" + o["_id"], style="danger")]]
    return IK(rows)

# =====================================================================================================
#  USER side
# =====================================================================================================
async def start_buy(uid, arg):
    """opens the payment screen (QR) in the user's chat; returns an error text, or None when it worked"""
    cfg = SP()
    s, kind = await item(arg); pay = (s or {}).get("pay") or {}
    if not (s and cfg["on"] and pay.get("on") and pay.get("price")): return (T("This is not for sale right now."))
    if kind == "extra" and await K.has_extra(uid, arg[2:]): return (T("✅ You already own the extra episodes."))
    if kind == "story" and await K.bought(uid, arg): return (T("✅ You already own this story. Just tap Get Episodes."))
    if not (cfg["upi"] or cfg["imap"]["on"]): return (T("Payments are not set up yet. Please contact the admin."))
    auto = bool(cfg["imap"]["on"] and cfg["imap"]["email"] and cfg["imap"]["pw"])
    o, fresh = await new_order(uid, arg, s)
    link = f"upi://pay?pa={urllib.parse.quote(cfg['upi'])}&pn={urllib.parse.quote(cfg['name'] or 'Store')}&am={o['amt']:.2f}&cu=INR&tn={o['_id']}"
    body = T("📖 <b>{n}</b>\n💰 <b>Pay exactly:</b> ₹{a}", n=html.escape(s["name"]), a=f"{o['amt']:.2f}")
    if cfg["upi"]: body += T("\n🏦 <b>UPI ID:</b> ") + f"<code>{html.escape(cfg['upi'])}</code>"
    foot = (T("1️⃣ Scan the QR or pay with any UPI app.\n2️⃣ Pay the <b>exact amount</b> shown.\n3️⃣ Tap <b>I Have Paid</b>. It is verified automatically in a minute.") if auto
            else T("1️⃣ Scan the QR and pay the exact amount.\n2️⃣ Tap <b>Send Screenshot</b>.\n3️⃣ The story unlocks after the admin approves."))
    foot += T("\n⏳ Pay within {m} minutes.", m=cfg["imap"]["expire_m"])
    txt = panel({"story": "💳 Buy Story", "extra": "💎 Buy Extra Episodes", "combo": "🎁 Buy Combo", "plan": "💎 Buy Premium"}[kind], body, foot)
    if o.get("mid"): K.bg(K.tg("deleteMessage", chat_id=uid, message_id=o["mid"]))
    png = qr_png(link) if cfg["upi"] else None
    try: m = await (K.bot.send_photo(uid, png, caption=txt, reply_markup=pay_kb(o, auto)) if png else K.bot.send_message(uid, txt, reply_markup=pay_kb(o, auto)))
    except Exception: return T("❌ Could not open the payment screen. Please try again.")
    await ORD.update_one({"_id": o["_id"]}, {"$set": {"mid": m.id}})


@Client.on_callback_query(filters.regex(r"^(bs|bv|bx|bss):"))
async def user_cb(c, q):
    uid, d = q.from_user.id, q.data; act, arg = d.split(":", 1); cfg = SP()
    if act == "bs":
        err = await start_buy(uid, arg)
        return await q.answer(err, show_alert=True) if err else await q.answer()
    o = await ORD.find_one({"_id": arg})
    if not o or o["uid"] != uid: return await q.answer(T("This payment request is not valid."), show_alert=True)
    if act == "bx":
        await ORD.update_one({"_id": arg, "status": "pending"}, {"$set": {"status": "cancelled"}}); SPW.pop(uid, None); await q.answer(T("Cancelled"))
        try: await q.message.delete()
        except Exception: pass
        return
    if o["status"] == "paid": return await q.answer(T("✅ Payment received. The story is unlocked."), show_alert=True)
    if act == "bv":
        await q.answer(T("🔎 Checking your payment…")); await poll_once(force=True)
        o = await ORD.find_one({"_id": arg})
        if o["status"] == "paid": return
        return await q.answer(T("Payment not received yet. Wait a minute after paying and tap again."), show_alert=True)
    if act == "bss":
        SPW[uid] = arg; await q.answer()
        return await K.bot.send_message(uid, panel("📸 Send Your Screenshot", T("Send the payment screenshot as a photo now."), T("❌ Send /cancel to stop.")))

async def _waiting(_, __, m): return bool(m.from_user) and m.from_user.id in SPW
@Client.on_message(filters.private & filters.photo & filters.create(_waiting))
async def screenshot(c, m):
    uid = m.from_user.id; o = await ORD.find_one({"_id": SPW.pop(uid)})
    if not o or o["status"] not in ("pending", "expired"): return await m.reply(T("⌛ This request expired. Open the story and tap Buy again."))
    u = m.from_user
    cap = panel("💳 Story Payment", T("👤 <b>User:</b> {n} (<code>{i}</code>)\n📖 <b>Story:</b> {s}\n💰 <b>Amount:</b> ₹{a}\n🆔 <code>{o}</code>", n=html.escape(u.first_name or "-"), i=uid, s=html.escape(o["name"]), a=f"{o['amt']:.2f}", o=o["_id"]), T("#story_payment"))
    kb = IK([[B("✅ Approve", f"sa:ok:{o['_id']}"), B("❌ Reject", f"sa:no:{o['_id']}")]])
    for dest in (K.LOG["chat"], C.OWNER_ID):
        if not dest: continue
        try: await m.copy(dest, caption=cap, reply_markup=kb); break
        except Exception: continue
    await m.reply(panel("✅ Screenshot Received", T("Your payment is waiting for approval. You will be notified here."), T("Request ID: <code>{r}</code>", r=o["_id"])))

@Client.on_callback_query(filters.regex(r"^sa:"))
async def screenshot_cb(c, q):
    _, act, oid = q.data.split(":")
    if q.from_user.id != C.OWNER_ID: return await q.answer(T("Admin only"), show_alert=True)
    o = await ORD.find_one({"_id": oid})
    if not o or o["status"] == "paid" or o["status"] == "rejected": return await q.answer(T("Already handled"), show_alert=True)
    if act == "ok": await approve(oid, "admin"); tail = T("✅ <b>Approved</b>")
    else:
        await ORD.update_one({"_id": oid}, {"$set": {"status": "rejected"}}); tail = T("❌ <b>Rejected</b>")
        try: await K.bot.send_message(o["uid"], panel("❌ Payment Rejected", T("We could not verify your payment."), T("If you were charged, contact the admin with Request ID: ") + f"<code>{oid}</code>"))
        except Exception: pass
    old = q.message.caption.html if q.message.caption else (q.message.text.html if q.message.text else "")
    try: await q.message.edit_caption(f"{old}\n\n{tail}") if q.message.caption else await q.message.edit_text(f"{old}\n\n{tail}")
    except Exception: pass
    await q.answer(T("Done"))

# =====================================================================================================
#  ADMIN side
# =====================================================================================================
BACKB = lambda d, t="« Back": [B(t, d)]

async def totals(code=None):
    f = {"code": code} if code else {}
    agg = await BUY.aggregate([{"$match": f}, {"$group": {"_id": None, "n": {"$sum": 1}, "t": {"$sum": "$amt"}}}]).to_list(1)
    return (agg[0]["n"], agg[0]["t"]) if agg else (0, 0)

async def story_screen(code):
    s = await S.find_one({"_id": code}); p = s.get("pay") or {}; n, t = await totals(code)
    body = T("💰 Payment: <b>{o}</b>\n💵 Price: <b>{p}</b>\n👥 Buyers: <b>{n}</b>   (₹{t})", o=sc("ON" if p.get("on") else "OFF"), p=("₹" + money(p["price"])) if p.get("price") else sc("not set"), n=n, t=money(t)) + "\n" + T("🎁 Free episodes (paid mode): <b>{f}</b>", f=(p["free"] if p.get("free") is not None else T("{d} (default)", d=SP().get("free_n", 2))))
    rows = [[B("💰 Payment - " + ("✅" if p.get("on") else "❌"), "sp:t:" + code)], [B("✏️ Set Price", "sp:p:" + code), B("🎁 Free Episodes", "sp:f:" + code)], BACKB("m:" + code, "⬅️ Story Menu")]
    return panel("💰 " + s["name"][:40], body, T("One-time payment. The buyer gets this story forever, new episodes included.")), IK(rows)

def main_kb():
    return IK([[B("💰 Story Payments - " + ("✅" if SP()["on"] else "❌"), "sp:tg")],
               [B(f"🎁 Free Episodes: {SP().get('free_n', 2)}", "sp:fn"), B(f"⏱ Free Delete: {SP().get('free_ttl_s', 300) // 60} min", "sp:ft")],
               [B("🏦 UPI Details", "sp:upi"), B("📧 Gmail Auto-Verify", "sp:gm")],
               [B("🔄 Price: All Ongoing", "sp:all:o"), B("✅ Price: All Completed", "sp:all:c")],
               [B("🚫 Turn OFF For All Stories", "sp:alloff"), B("📊 Sales", "sp:sales")], BACKB("adm2")])

def gm_screen():
    i = IM(); pw = "••••" + i["pw"][-2:] if i["pw"] else "not set"
    body = T("📧 Auto-verify: <b>{o}</b>\n✉️ Gmail: <b>{e}</b>\n🔑 App password: <b>{p}</b>\n📨 Alert sender: <b>{s}</b>\n🔢 Unique paise: <b>{u}</b>\n⏱ Check window: <b>{m} min</b>",
             o=sc("ON" if i["on"] else "OFF"), e=html.escape(i["email"] or "not set"), p=pw, s=html.escape(i["sender"] or "any"), u=sc("ON" if i["unique"] else "OFF"), m=i["expire_m"])
    foot = T("The bot reads your bank / UPI credit alert mails and unlocks the story by itself. Use a Gmail <b>App Password</b> (2-step verification must be ON).")
    rows = [[B("📧 Auto-Verify - " + ("✅" if i["on"] else "❌"), "sp:gt")],
            [B("✉️ Gmail ID", "sp:ge"), B("🔑 App Password", "sp:gp")],
            [B("📨 Alert Sender", "sp:gs"), B("⏱ Check Window", "sp:gx")],
            [B("🔢 Unique Paise - " + ("✅" if i["unique"] else "❌"), "sp:gu"), B("🧪 Test Gmail", "sp:gtest")], BACKB("sp:menu")]
    return panel("📧 Gmail Auto-Verify", body, foot), IK(rows)

@Client.on_callback_query(filters.regex(r"^sp:"))
async def admin_cb(c, q):
    uid, d, m = q.from_user.id, q.data, q.message; p = d.split(":")
    if uid != C.OWNER_ID: return await q.answer(T("Admin only"), show_alert=True)
    edit = lambda txt, kb: m.edit_text(txt, reply_markup=kb); sv = lambda: K.save_cfg("spay"); cfg = SP()
    async def home():
        body = T("💰 Story payments: <b>{s}</b>\n🏦 UPI: <b>{u}</b>\n📧 Gmail auto-verify: <b>{g}</b>\n🎁 Mode: <b>{m}</b>", s=sc("ON" if cfg["on"] else "OFF"), u=html.escape(cfg["upi"] or "not set"),
                 g=sc("ON" if IM()["on"] and IM()["email"] and IM()["pw"] else "OFF"),
                 m=sc(("BUY: free episodes, then buy the story" if K.paid_mode() else "VERIFICATION (verification is ON)")))
        return await edit(panel("💰 Story Payments", body, T("Each story has its own price. Open a story → 💰 Payment.")), main_kb())
    if d == "sp:menu": return await home()
    if d == "sp:tg": cfg["on"] = not cfg["on"]; await sv(); return await home()
    if p[1] == "pm": cfg["paid_mode"] = not cfg.get("paid_mode"); await sv(); return await home()
    if p[1] == "fn": await q.answer(); return await prompt(uid, "spfree", T("🎁 Send how many episodes of each paid story a user gets free (0 to 20)."))
    if p[1] == "ft": await q.answer(); return await prompt(uid, "spftl", T("⏱ Send after how many minutes the free episodes are deleted (1 to 120)."))
    if p[1] == "f": await q.answer(); return await prompt(uid, "spsfree", T("🎁 Send the number of free episodes for THIS story, or <code>default</code> to use the common number."), code=p[2])
    if p[1] in ("t", "p", "m"):                       # one story
        code = p[2]
        if p[1] == "t":
            s = await S.find_one({"_id": code}); pay = dict(s.get("pay") or {})
            if not pay.get("on") and not pay.get("price"): return await q.answer(T("Set the price first."), show_alert=True)
            pay["on"] = not pay.get("on"); await S.update_one({"_id": code}, {"$set": {"pay": pay}}); K.CACHE.clear()
        if p[1] == "p": await q.answer(); return await prompt(uid, "spprice", T("✏️ Send the price in ₹ for this story, for example <code>49</code>."), code=code)
        return await edit(*await story_screen(code))
    if d == "sp:upi": return await edit(panel("🏦 UPI Details", T("UPI ID: <b>{u}</b>\nName: <b>{n}</b>", u=html.escape(cfg["upi"] or "not set"), n=html.escape(cfg["name"] or "not set")),
                                              T("The QR for the exact amount is made from this.")), IK([[B("🏦 UPI ID", "sp:ui"), B("👤 Name", "sp:un")], BACKB("sp:menu")]))
    if d == "sp:ui": await q.answer(); return await prompt(uid, "spupi", T("🏦 Send your UPI ID, for example <code>name@bank</code>."))
    if d == "sp:un": await q.answer(); return await prompt(uid, "spname", T("👤 Send the name shown in the UPI app (payee name)."))
    if d == "sp:gm": return await edit(*gm_screen())
    if p[1] == "gt": IM()["on"] = not IM()["on"]; await sv(); return await edit(*gm_screen())
    if p[1] == "gu": IM()["unique"] = not IM()["unique"]; await sv(); return await edit(*gm_screen())
    if p[1] == "ge": await q.answer(); return await prompt(uid, "spmail", T("✉️ Send the Gmail address that receives your payment alerts."))
    if p[1] == "gp": await q.answer(); return await prompt(uid, "sppw", T("🔑 Send the 16-letter Gmail <b>App Password</b>. (Google Account → Security → 2-Step Verification → App passwords)"))
    if p[1] == "gs": await q.answer(); return await prompt(uid, "spsender", T("📨 Send the sender of the credit alert mail (an email address or part of it), or <code>any</code>."))
    if p[1] == "gx": await q.answer(); return await prompt(uid, "spexp", T("⏱ Send how many minutes after an order the bot should look for the payment mail (5 to 60). Mails from before the order are never used."))
    if p[1] == "gtest":
        if not (IM()["email"] and IM()["pw"]): return await q.answer(T("Set the Gmail ID and App Password first."), show_alert=True)
        await q.answer(T("Testing…"))
        try: n = await asyncio.to_thread(_imap, set(), True); r = T("✅ Connected. {n} mails found since yesterday.", n=n)
        except Exception as e: r = T("❌ Failed: {e}", e=html.escape(str(e)[:200]))
        return await m.reply(r)
    if p[1] == "all": await q.answer(); k = p[2]; return await prompt(uid, "spall", T("✏️ Send the price in ₹ to set (and turn ON) for ALL <b>{w}</b> stories. Send <code>0</code> to turn payment OFF for them.", w=T("Ongoing") if k == "o" else T("Completed")), kind=k)
    if d == "sp:alloff":
        r = await S.update_many({**SSF, "pay.on": True}, {"$set": {"pay.on": False}}); await q.answer(T("Turned off for {n} stories", n=r.modified_count), show_alert=True); return
    if d == "sp:sales":
        n, t = await totals(); pend = await ORD.count_documents({"status": "pending"})
        top = await BUY.aggregate([{"$group": {"_id": "$code", "n": {"$sum": 1}, "t": {"$sum": "$amt"}}}, {"$sort": {"t": -1}}, {"$limit": 8}]).to_list(8)
        names = {x["_id"]: x["name"] async for x in S.find({"_id": {"$in": [x["_id"].removeprefix("x:") for x in top]}}, {"name": 1})}
        names.update({"x:" + k: v + " (Extra)" for k, v in list(names.items())})
        lines = "\n".join(f"• {html.escape(names.get(x['_id'], '?')[:30])} — {x['n']} × (₹{money(x['t'])})" for x in top) or T("No sales yet.")
        return await edit(panel("📊 Sales", T("👥 Purchases: <b>{n}</b>\n💰 Total: <b>₹{t}</b>\n🧾 Waiting orders: <b>{p}</b>", n=n, t=money(t), p=pend) + "\n\n" + lines), IK([BACKB("sp:menu")]))

async def sp_input(m, s):
    uid, t, step = m.from_user.id, m.text.strip(), s["step"]; cfg, i = SP(), IM(); sv = lambda: K.save_cfg("spay"); st.pop(uid, None)
    if step in ("spprice", "spall"):
        try: price = float(re.sub(r"[^\d.]", "", t)); assert 0 <= price <= 100000
        except Exception: st[uid] = s; return await m.reply(T("❌ Send a number, for example <code>49</code>."))
        if step == "spprice":
            if price <= 0: return await m.reply(T("❌ The price must be above 0."))
            await S.update_one({"_id": s["code"]}, {"$set": {"pay.on": True, "pay.price": price}})
            K.CACHE.clear()          # the Mini App shows the new price at once
            return await m.reply(T("✅ Price set to ₹{p} and payment turned ON.", p=money(price)), reply_markup=IK([[B("💰 Payment", "sp:m:" + s["code"])]]))
        flt = {**SSF, "status": "completed"} if s["kind"] == "c" else {**SSF, "status": {"$ne": "completed"}}
        K.CACHE.clear()
        r = await S.update_many(flt, {"$set": {"pay.on": True, "pay.price": price}} if price > 0 else {"$set": {"pay.on": False}})
        return await m.reply(T("✅ Done for {n} stories.", n=r.matched_count), reply_markup=IK([BACKB("sp:menu")]))
    back = IK([BACKB("sp:menu")])
    if step == "spfree":
        if not t.isdigit() or int(t) > 20: st[uid] = s; return await m.reply(T("❌ Send a number from 0 to 20."))
        cfg["free_n"] = int(t); await sv(); return await m.reply(T("✅ Saved."), reply_markup=back)
    if step == "spftl":
        if not t.isdigit() or not 1 <= int(t) <= 120: st[uid] = s; return await m.reply(T("❌ Send a number from 1 to 120."))
        cfg["free_ttl_s"] = int(t) * 60; await sv(); return await m.reply(T("✅ Saved."), reply_markup=back)
    if step == "spsfree":
        if t.lower() == "default": await S.update_one({"_id": s["code"]}, {"$unset": {"pay.free": ""}})
        elif t.isdigit() and int(t) <= 20: await S.update_one({"_id": s["code"]}, {"$set": {"pay.free": int(t)}})
        else: st[uid] = s; return await m.reply(T("❌ Send a number from 0 to 20, or <code>default</code>."))
        return await m.reply(T("✅ Saved."), reply_markup=IK([[B("💰 Payment", "sp:m:" + s["code"])]]))
    if step == "spupi":
        if "@" not in t or " " in t or len(t) > 60: st[uid] = s; return await m.reply(T("❌ Send a valid UPI ID, for example <code>name@bank</code>"))
        cfg["upi"] = t; await sv(); return await m.reply(T("✅ UPI ID saved."), reply_markup=back)
    if step == "spname": cfg["name"] = t[:40]; await sv(); return await m.reply(T("✅ Name saved."), reply_markup=back)
    if step == "spmail":
        if "@" not in t or " " in t: st[uid] = s; return await m.reply(T("❌ Send a valid Gmail address."))
        i["email"] = t; await sv(); return await m.reply(T("✅ Gmail saved."), reply_markup=IK([BACKB("sp:gm")]))
    if step == "sppw":
        i["pw"] = t.replace(" ", ""); await sv()
        try: await m.delete()                                  # hide the password from the chat
        except Exception: pass
        return await K.bot.send_message(uid, T("✅ App password saved."), reply_markup=IK([BACKB("sp:gm")]))
    if step == "spsender": i["sender"] = "" if t.lower() == "any" else t[:80]; await sv(); return await m.reply(T("✅ Saved."), reply_markup=IK([BACKB("sp:gm")]))
    if step == "spexp":
        if not t.isdigit() or not 5 <= int(t) <= 60: st[uid] = s; return await m.reply(T("❌ Send a number between 5 and 60."))
        i["expire_m"] = int(t); await sv(); return await m.reply(T("✅ Saved."), reply_markup=IK([BACKB("sp:gm")]))
