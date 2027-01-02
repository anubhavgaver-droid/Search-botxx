import asyncio
try:                                   # faster event loop (must be set up before pyrogram/motor are imported)
    import uvloop; uvloop.install()
except ImportError:
    pass
loop = asyncio.new_event_loop(); asyncio.set_event_loop(loop)   # uvloop does not create one by itself
import logging
from aiohttp import web
from pyrogram import Client, idle
from pyrogram.enums import ParseMode
from pyrogram.errors import QueryIdInvalid
from pyrogram.types import CallbackQuery
import config as C, core
from server import make_app

logging.basicConfig(level=logging.INFO)
logging.getLogger().addHandler(core.LogH())
# a button answered too late (old message, restart, busy bot) raises QueryIdInvalid: ignore it and still do the work
_answer = CallbackQuery.answer
async def answer(self, *a, **k):
    try: return await _answer(self, *a, **k)
    except QueryIdInvalid: return False
CallbackQuery.answer = answer

# "same content" edits (a button tapped twice) are harmless: not worth an error
logging.getLogger("pyrogram.dispatcher").addFilter(lambda r: not (r.exc_info and type(r.exc_info[1]).__name__ == "MessageNotModified"))
bot = Client("storybot", C.API_ID, C.API_HASH, bot_token=C.BOT_TOKEN, in_memory=True, sleep_threshold=300, parse_mode=ParseMode.HTML,
             plugins=dict(root="plugins"))
core.bot = bot

async def main():
    await bot.start()
    await core.init()
    core.bg(core.sweeper())
    core.bg(core.premium_reminders())
    from plugins import storypay, growth; core.bg(storypay.payment_watcher()); core.bg(growth.sod_loop())      # Gmail payment reader, Story of the Day
    run = web.AppRunner(make_app()); await run.setup()
    await web.TCPSite(run, "0.0.0.0", C.PORT).start()
    await core.log("#restart\n✅ Bot started")
    await idle()

if __name__ == "__main__":
    loop.run_until_complete(main())
