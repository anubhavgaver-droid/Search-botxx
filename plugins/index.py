import asyncio, datetime, html, re, time
from pyrogram import Client, filters
import config as C, core as K
from core import CFG, S, SET
from ui import T, panel, sc

# The DB channel doubles as the INDEX channel:
#   "Story Name EP 1 to 10"  -> starts a part
#   files ...                -> sent together or one by one, any order of arrival
#   "done"                   -> the button is created on the story automatically
#
# Every file posted in the channel is recorded with its message id (K.IDX). When the part is closed the bot takes
# ALL files whose id lies between the "EP" line and the "done" line. So nothing depends on which update reaches the bot first
# (that was the old bug: files sent together were pushed while the session was still being created, and some were lost).
async def _db(_, __, m): return bool(CFG["files"]["db"]) and m.chat.id == CFG["files"]["db"]
dbchat = filters.create(_db)
MEDIA = filters.photo | filters.document | filters.video | filters.audio | filters.voice | filters.animation | filters.video_note
SEPR = r"\s*(?:to|-|–|—)\s*"
HDR = re.compile(r"^(.+?)\s+(?:ep|episode)\.?\s*(\d+(?:" + SEPR + r"\d+)?)\s*$", re.I)

async def tell(text, code=None):
    kw = {"reply_markup": {"inline_keyboard": [[{"text": sc("📢 Send Notification"), "style": "success", "callback_data": "nf:" + code},
                                                {"text": sc("📖 Story Menu"), "style": "primary", "callback_data": "m:" + code}]]}} if code else {}
    await K.tg("sendMessage", chat_id=C.OWNER_ID, text=text, parse_mode="HTML", **kw)

async def collect(lo, hi):
    """ids of all files posted between the two messages; waits until no new file has arrived for ~2.5 s (max 40 s)"""
    last, calm = -1, 0
    for _ in range(80):
        n = await K.IDX.count_documents({"_id": {"$gt": lo, "$lt": hi}})
        calm = calm + 1 if n == last else 0
        if calm >= 5: break
        last = n; await asyncio.sleep(0.5)
    ids = [x["_id"] async for x in K.IDX.find({"_id": {"$gt": lo, "$lt": hi}}, {"_id": 1})]   # (sorted() cannot take an async generator)
    return sorted(ids)

async def finish(end_id):
    x = await SET.find_one_and_update({"_id": "idx", "v.code": {"$exists": True}}, {"$set": {"v": None}})   # takes the open session (only one caller gets it)
    if not x: return
    v = x["v"]; s = await S.find_one({"_id": v["code"]})
    if not s: return
    files = await collect(v["hid"], end_id)
    if not files: return await tell(panel("⚠️ No Files Found", T("{l}: no files were found between the EP line and <code>done</code>, so no button was created.", l=html.escape(v["label"]))))
    lo = hi = None                                                   # "EP 1 to 10" -> 1 and 10 ("EP 7" -> 7 and 7)
    nums = [int(n) for n in re.findall(r"\d+", v["label"])]
    if nums: lo, hi = nums[0], nums[-1]
    parsed = []
    for i in range(0, len(files), 100):                              # read each file's name / caption to find its episode number
        try: msgs = await K.bot.get_messages(CFG["files"]["db"], files[i:i + 100])
        except Exception: msgs = []
        by = {x.id: x for x in msgs if x and not getattr(x, "empty", False)}
        for fid in files[i:i + 100]:
            x = by.get(fid); fo = x and (x.document or x.video or x.audio or x.voice or x.animation)
            name = (getattr(fo, "file_name", None) or getattr(fo, "title", None) or "") if fo else ""
            parsed.append(K.ep_number(name, (x.caption or "") if x else ""))
    eps = K.number_files(parsed, lo, hi, max([b.get("n") or 0 for b in s["buttons"]] + [0]))      # unnumbered files continue after the last episode
    have = {b.get("n"): b for b in s["buttons"]}; new_part = []
    for n, fid in zip(eps, files):
        if n in have and "f" in have[n] and fid not in have[n]["f"] and have[n] not in new_part and n not in {x["n"] for x in new_part}: have[n]["f"] = [fid]
        elif n not in have: have[n] = {"t": f"EP {n}", "n": n, "f": [fid]}; new_part.append(have[n])
        else: have[n]["f"] = sorted(set(have[n].get("f", [])) | {fid})
    s["buttons"] = sorted(have.values(), key=lambda b: b.get("n", 0))
    top = max(eps)
    rel = max(s["released"], top) if s["status"] != "completed" else s["released"]
    await S.update_one({"_id": s["_id"]}, {"$set": {"buttons": s["buttons"], "released": rel, "total": max(s["total"], rel, top), "updated": time.time()}})
    new_part = [x["t"] for x in new_part]
    K.bust(); K.touch(s["_id"])
    if new_part: K.bg(K.notify_followers(s["_id"], [new_part[0] if len(new_part) == 1 else f"{new_part[0]} to {new_part[-1]}"]))    # followers get a DM
    a, z, cnt = K.ep_info(s); have = {b.get("n") for b in s["buttons"]}; gaps = [n for n in range(a, z + 1) if n not in have][:20]
    lines = [T("📁 Files added now: <b>{n}</b>", n=len(files)), T("🎞 Total files: <b>{n}</b>", n=cnt), T("▶️ First episode: <b>EP {a}</b>", a=a), T("🏁 Last episode: <b>EP {z}</b>", z=z)]
    if gaps: lines.append(T("⚠️ Missing numbers: {m}", m=", ".join(map(str, gaps)) + (" …" if len(gaps) == 20 else "")))
    await tell(panel("✅ " + s["name"][:40], "\n".join(lines)), s["_id"])

@Client.on_message(filters.channel & dbchat & filters.text)
async def idx_text(c, m):
    t = m.text.strip(); low = t.lower()
    if low in ("done", "/done"): return await finish(m.id)
    if low in ("cancel", "/cancel"):
        await SET.update_one({"_id": "idx"}, {"$set": {"v": None}}, upsert=True); return await tell(T("❌ Index session cancelled."))
    if "\n" in t or len(t) > 120: return                         # not a story name
    h = HDR.match(t)                                             # "Story Name"  or  "Story Name EP 1 to 10"
    await finish(m.id)                                           # forgot "done"? the previous part is saved first (files before this line)
    name, rng = (h.group(1).strip(" -–—:|"), re.sub(SEPR, " to ", h.group(2), flags=re.I)) if h else (t.strip(" -–—:|"), "")
    code = next((k for k, v in (await K.names()).items() if v.casefold() == name.casefold()), None)
    if not code:
        r = await K.find(name, 1, 85); code = r[0][2] if r else None
    if not code: return await tell(panel("❌ Story Not Found", T("No story named <b>{n}</b> exists.", n=html.escape(name)), T("Add it in the bot first (Add Story → ⏭ Skip).")))
    await SET.update_one({"_id": "idx"}, {"$set": {"v": {"code": code, "label": ("EP " + rng) if rng else "", "hid": m.id}}}, upsert=True)       # silent: nothing is shown until you write done

@Client.on_message(filters.channel & dbchat & MEDIA)
async def idx_media(c, m):
    await K.IDX.update_one({"_id": m.id}, {"$setOnInsert": {"at": datetime.datetime.utcnow()}}, upsert=True)
