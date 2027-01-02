import hashlib, hmac, json, logging, os, random, re, time
from urllib.parse import parse_qsl
from aiohttp import web
from pymongo import ReturnDocument
try:
    import orjson
    _dumps = lambda o: orjson.dumps(o, default=str).decode()
except ImportError:
    _dumps = lambda o: json.dumps(o, default=str)
import config as C, core as K
import stream as ST

pc = {}
ROOT = os.path.dirname(os.path.abspath(__file__))     # app/ is found even when the bot is started from another folder
INDEX = os.path.join(ROOT, "app", "index.html")
PAGE = 50
def J(d, **k): return web.json_response(d, dumps=_dumps, **k)

def verify(init):
    try:
        p = dict(parse_qsl(init, keep_blank_values=True)); h = p.pop("hash")
        chk = "\n".join(f"{k}={v}" for k, v in sorted(p.items()))
        key = hmac.new(b"WebAppData", C.BOT_TOKEN.encode(), hashlib.sha256).digest()
        if hmac.new(key, chk.encode(), hashlib.sha256).hexdigest() == h: return json.loads(p["user"])
    except Exception: pass

def out(x): x["id"] = str(x.pop("_id")); return x

def card(x):
    """a story for lists: only the price is taken from the payment settings"""
    price = K.story_price(x); x.pop("pay", None); x.pop("extra_price", None); x["price"] = price
    return out(x)

async def api_list(r):
    q, sort = r.query.get("q", ""), r.query.get("sort", "new")
    skip = max(0, min(int(r.query.get("skip", 0) or 0), 5000)) if not q else 0
    flt = {k: r.query.get(k, "") for k in ("status", "platform", "lang", "paid") if r.query.get(k)}      # category filters
    ck = f"{sort}:{skip}:{sorted(flt.items())}"
    hit = K.CACHE.get(ck) if not q else None
    if hit and time.time() - hit[0] < 15: return J(hit[1])
    if q:   # same fuzzy search as the bot
        f = {"_id": {"$in": [x[2] for x in await K.find(q, 50, 60)]}}
    else: f = {"_id": {"$type": "string"}, "name": {"$exists": True}}
    if flt.get("status") in ("ongoing", "completed"): f["status"] = flt["status"]
    if flt.get("paid"): f["pay.on"], f["pay.price"] = True, {"$gt": 0}
    for k in ("platform", "lang"):
        if flt.get(k): f[k] = flt[k]
    cur = K.S.find(f, {"buttons": 0, "photo": 0}).sort("views" if sort == "trending" else "updated", -1).skip(skip).limit(PAGE)
    data = [card(x) async for x in cur]
    if not q: K.CACHE[ck] = (time.time(), data)
    return J(data)

async def api_home(r):
    """everything the Home tab needs in one call: slider cards, rails, first page of all stories, category chips"""
    hit = K.CACHE.get("home")
    if hit and time.time() - hit[0] < 20: return J(hit[1])
    base = {"_id": {"$type": "string"}, "name": {"$exists": True}}; proj = {"buttons": 0, "photo": 0, "desc": 0}
    async def get(extra, sort, n):
        return [card(x) async for x in K.S.find({**base, **extra}, proj).sort(sort, -1).limit(n)]
    allx, trending = await get({}, "updated", PAGE), await get({}, "views", 10)
    ongoing, completed = await get({"status": "ongoing"}, "updated", 12), await get({"status": "completed"}, "updated", 12)
    # slider: the 2 newest + 2 random picks from trending / ongoing / completed, so it keeps changing
    feat = [dict(x, tag="latest") for x in allx[:2]]; used = {x["id"] for x in feat}
    pool = [dict(x, tag="trending") for x in trending] + [dict(x, tag="ongoing") for x in ongoing] + [dict(x, tag="completed") for x in completed]
    random.shuffle(pool)
    for x in pool:
        if len(feat) >= 4: break
        if x["id"] not in used: feat.append(x); used.add(x["id"])
    async def top(key):
        rows = await K.S.aggregate([{"$match": {**base, key: {"$nin": ["", None]}}}, {"$group": {"_id": "$" + key, "n": {"$sum": 1}}},
                                    {"$sort": {"n": -1}}, {"$limit": 10}]).to_list(10)
        return [[x["_id"], x["n"]] for x in rows]
    cats = {"platform": await top("platform"), "lang": await top("lang"),
            "paid": await K.S.count_documents({**base, "pay.on": True, "pay.price": {"$gt": 0}}) if K.CFG["spay"]["on"] else 0,
            "ongoing": await K.S.count_documents({**base, "status": "ongoing"}), "completed": await K.S.count_documents({**base, "status": "completed"})}
    data = {"featured": feat, "trending": trending, "ongoing": ongoing, "completed": completed, "all": allx, "cats": cats}
    K.CACHE["home"] = (time.time(), data)
    return J(data)

async def api_story(r):
    s = await K.S.find_one_and_update({"_id": r.match_info["c"]}, {"$inc": {"views": 1}}, projection={"photo": 0})
    if not s: return J({}, status=404)
    xa, xb, xn = K.ep_info(K.extras(s))
    s["first"], s["last"], s["count"] = K.ep_info(K.public(s)); s["eps"] = K.ep_count(s["buttons"])
    price = s.pop("extra_price", 0); uu = verify(r.headers.get("X-Init", ""))
    s["extra"] = {"first": xa, "last": xb, "price": price, "owned": bool(uu) and await K.has_extra(uu["id"], r.match_info["c"])} if xn else None
    s["freeLast"] = K.free_last(s)
    s["buttons"] = []        # read the episodes BEFORE dropping them; the Mini App shows ranges
    u = verify(r.headers.get("X-Init", ""))
    s["following"] = bool(u) and await K.is_following(u["id"], r.match_info["c"])
    s["followers"] = await K.FOL.count_documents({"code": r.match_info["c"]})
    pay = s.pop("pay", None) or {}                      # payment info for the Mini App: price + whether this user already owns the story
    s["payon"] = bool(K.CFG["spay"]["on"] and pay.get("on") and pay.get("price"))
    s["price"] = pay.get("price", 0) if s["payon"] else 0
    s["owned"] = bool(u) and s["payon"] and await K.bought(u["id"], r.match_info["c"])
    return J(out(s))

async def api_follow(r):
    u = verify(r.headers.get("X-Init", ""))
    if not u: return J({}, status=401)
    b = await r.json(); code = str(b.get("code", "")); on = bool(b.get("on"))
    if not await K.S.find_one({"_id": code}, {"_id": 1}): return J({}, status=404)
    await K.set_follow(u["id"], code, on)
    return J({"following": on, "followers": await K.FOL.count_documents({"code": code})})

async def api_library(r):
    u = verify(r.headers.get("X-Init", ""))
    if not u: return J({}, status=401)
    codes = [x["code"] async for x in K.FOL.find({"uid": u["id"]}, {"code": 1}).sort("at", -1).limit(100)]
    by = {x["_id"]: x async for x in K.S.find({"_id": {"$in": codes}}, {"buttons": 0, "photo": 0, "desc": 0})}
    return J([card(by[c]) for c in codes if c in by])

async def api_request(r):
    u = verify(r.headers.get("X-Init", ""))
    if not u: return J({}, status=401)
    from plugins.requests import add
    return J({"r": await add(u["id"], (await r.json()).get("name", ""))})

async def api_me(r):
    u = verify(r.headers.get("X-Init", ""))
    if not u: return J({}, status=401)
    d = await K.U.find_one_and_update({"_id": u["id"]}, {"$setOnInsert": {"theme": "dark", "joined": time.time()}},
                                      upsert=True, return_document=ReturnDocument.AFTER)
    prem = K.CFG["premium"]
    return J({"id": u["id"], "name": u.get("first_name", ""), "views": d.get("views", 0), "pu": d.get("pu", 0), "prem": prem["on"], "username": u.get("username", ""),
              "photo": u.get("photo_url", ""), "theme": d.get("theme", "light") if d.get("tp") else "light", "joined": d.get("joined", time.time()),
              "base": f"https://t.me/{C.BOT_USERNAME}/{C.APP_SHORT}", "bot": f"https://t.me/{C.BOT_USERNAME}"})

async def api_theme(r):
    u = verify(r.headers.get("X-Init", ""))
    if not u: return J({}, status=401)
    th = (await r.json()).get("theme")
    if th in ("dark", "light", "pink"): await K.U.update_one({"_id": u["id"]}, {"$set": {"theme": th, "tp": True}})
    return J({"ok": 1})

async def photo_route(r):
    c = r.match_info["c"]
    if c not in pc:
        s = await K.S.find_one({"_id": c})
        if not s: return web.Response(status=404)
        if len(pc) > 150: pc.pop(next(iter(pc)))      # keep memory small on free tier
        pc[c] = (await K.bot.download_media(s["photo"], in_memory=True)).getvalue()
    return web.Response(body=pc[c], content_type="image/jpeg", headers={"Cache-Control": "public,max-age=86400"})

# ---------- premium streaming ----------
PLAYER = os.path.join(ROOT, "app", "player.html")

async def api_play(r):
    d = await ST.check(r.query.get("t", ""))
    if not d: return J({"err": "premium"}, status=403)
    tracks = []
    for n, mid in enumerate(d["items"]):
        i = await ST.media_info(mid)
        if i: tracks.append({"i": n, "kind": i["kind"], "mime": i["mime"], "dur": i["dur"], "name": i["name"]})
    s = await K.S.find_one({"_id": d["code"]}, {"name": 1, "buttons": 1}) or {}
    part = s["buttons"][d["idx"]]["t"] if s.get("buttons") and d["idx"] < len(s["buttons"]) else ""
    return J({"title": s.get("name", ""), "part": part, "cover": f"/photo/{d['code']}", "tracks": tracks})

async def stream_route(r):
    d = await ST.check(r.match_info["t"])
    if not d: return web.Response(status=403, text="premium required")
    try: mid = d["items"][int(r.match_info["i"])]
    except (ValueError, IndexError): return web.Response(status=404)
    info, msg = await ST.media_info(mid), await ST.media_msg(mid)
    if not (info and msg): return web.Response(status=404)
    size = info["size"]
    try: start, end, partial = ST.parse_range(r.headers.get("Range"), size)
    except ValueError: return web.Response(status=416, headers={"Content-Range": f"bytes */{size}"})
    h = {"Content-Type": info["mime"], "Accept-Ranges": "bytes", "Cache-Control": "private, max-age=3600"}
    if size: h["Content-Length"] = str(end - start + 1)
    if partial: h["Content-Range"] = f"bytes {start}-{end}/{size}"
    resp = web.StreamResponse(status=206 if partial else 200, headers=h)
    await resp.prepare(r)
    if r.method == "HEAD": return resp
    skip, left = start % ST.CH, (end - start + 1) if size else None
    try:
        async for chunk in K.bot.stream_media(msg, offset=start // ST.CH):
            if skip: chunk, skip = chunk[skip:], 0
            if left is not None:
                chunk = chunk[:left]; left -= len(chunk)
            await resp.write(chunk)
            if left is not None and left <= 0: break
    except (ConnectionResetError, ConnectionError): pass       # the player closed the connection (seeking): normal
    return resp

# ---------- verification redirect: users see OUR page / link, never the shortener link ----------
VPAGE = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title>{head}<style>
body{{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:#0f1117;color:#e8eaf0;font-family:system-ui,sans-serif}}
.c{{text-align:center;padding:32px 24px;max-width:340px}}.s{{width:44px;height:44px;margin:0 auto 20px;border:4px solid #2a2f3a;border-top-color:#4f8cff;border-radius:50%;animation:r 1s linear infinite}}
@keyframes r{{to{{transform:rotate(360deg)}}}}h1{{font-size:20px;margin:0 0 8px}}p{{color:#9aa3b2;font-size:14px;margin:0 0 18px}}
a.b{{display:inline-block;background:#4f8cff;color:#fff;text-decoration:none;padding:11px 26px;border-radius:10px;font-weight:600}}</style></head>
<body><div class="c">{body}</div></body></html>"""

async def _vtok(r):
    t = await K.VER.find_one({"_id": r.match_info["tok"]})
    return t if t and t.get("sk") == r.match_info["sk"] else None

async def v_page(r):
    t = await _vtok(r); tok, sk = r.match_info["tok"], r.match_info["sk"]
    if not t:
        body = '<h1>Link expired</h1><p>Go back to the bot and tap the file button again.</p>'
        return web.Response(text=VPAGE.format(title="Link expired", head="", body=body), content_type="text/html")
    if t.get("ok"):
        body = '<h1>Already verified ✅</h1><p>Go back to the bot and tap Get File.</p>'
        return web.Response(text=VPAGE.format(title="Verified", head="", body=body), content_type="text/html")
    go = f"/go/{tok}/{sk}"
    body = f'<div class="s"></div><h1>Verifying…</h1><p>Please wait, you are being redirected.</p><a class="b" href="{go}">Continue</a>'
    head = f'<meta http-equiv="refresh" content="2;url={go}">'
    return web.Response(text=VPAGE.format(title="Verification", head=head, body=body), content_type="text/html", headers={"Cache-Control": "no-store"})

async def v_go(r):
    t = await _vtok(r)
    if not t or t.get("ok") or not t.get("short"): raise web.HTTPFound(f"/v/{r.match_info['tok']}/{r.match_info['sk']}")
    await K.VER.update_one({"_id": t["_id"]}, {"$set": {"t": time.time()}})       # the "came back too fast" timer starts when the shortener really opens
    raise web.HTTPFound(t["short"])

@web.middleware
async def errs(request, handler):
    try:
        resp = await handler(request)
        if resp.content_type in ("application/json", "text/html", "application/javascript", "text/javascript", "text/css"):
            resp.enable_compression()
        return resp
    except web.HTTPException: raise
    except Exception as e:
        logging.exception("api error " + request.path)
        return J({"error": f"{type(e).__name__}: {e}"}, status=500)

def make_app():
    app = web.Application(middlewares=[errs])
    app.add_routes([web.get("/", lambda r: web.FileResponse(INDEX)),
                    web.get("/app", lambda r: web.FileResponse(INDEX)),
                    web.get("/health", lambda r: web.Response(text="ok")),
                    web.static("/static", os.path.join(ROOT, "app")),
                    web.get("/api/stories", api_list), web.get("/api/home", api_home), web.get("/api/story/{c}", api_story),
                    web.get("/api/me", api_me), web.post("/api/follow", api_follow), web.post("/api/theme", api_theme),
                    web.get("/api/library", api_library), web.post("/api/request", api_request),
                    web.get("/photo/{c}", photo_route),
                    web.get("/v/{tok}/{sk}", v_page), web.get("/go/{tok}/{sk}", v_go),
                    web.get("/player", lambda r: web.FileResponse(PLAYER)),
                    web.get("/api/play", api_play), web.get("/stream/{t}/{i}", stream_route)])
    return app
