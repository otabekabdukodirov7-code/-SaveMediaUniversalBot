import asyncio
import logging
import os
import secrets
import sqlite3
import tempfile
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

from aiohttp import web
import yt_dlp
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)


logging.basicConfig(level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)

TOKEN = os.environ["BOT_TOKEN"]
ADMIN = int(os.getenv("ADMIN_ID", "0"))
BASE = (
    os.getenv("PUBLIC_URL")
    or os.getenv("RENDER_EXTERNAL_URL")
    or ""
).rstrip("/")
if not BASE:
    raise RuntimeError("PUBLIC_URL or RENDER_EXTERNAL_URL must be set")
SECRET = os.getenv("WEBHOOK_SECRET") or secrets.token_hex(24)
DB = sqlite3.connect(os.getenv("DB_PATH", "users.db"))
DB.execute(
    'CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, lang TEXT DEFAULT "uz", '
    "premium INTEGER DEFAULT 0, ref INTEGER, day TEXT, used INTEGER DEFAULT 0)"
)
DB.commit()

LANG = {
    "uz": (
        "Havolani yuboring. Faqat yuklashga ruxsat berilgan videolar.",
        "Formatni tanlang",
        "Kunlik limit tugadi",
        "Yuklab bo‘lmadi. Platforma cheklovi yoki fayl hajmini tekshiring.",
    ),
    "ru": (
        "Отправьте ссылку на разрешённое видео.",
        "Выберите формат",
        "Дневной лимит исчерпан",
        "Не удалось загрузить видео.",
    ),
    "tj": (
        "Пайванди видеои иҷозатдодашударо фиристед.",
        "Форматро интихоб кунед",
        "Лимити рӯзона тамом шуд",
        "Боргирӣ нашуд.",
    ),
    "en": (
        "Send a link to media you are allowed to download.",
        "Choose format",
        "Daily limit reached",
        "Download failed.",
    ),
}


def user(uid):
    DB.execute("INSERT OR IGNORE INTO users(id) VALUES (?)", (uid,))
    DB.commit()
    return DB.execute(
        "SELECT lang,premium,day,used FROM users WHERE id=?", (uid,)
    ).fetchone()


def msg(uid, index):
    return LANG[user(uid)[0]][index]


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    user(uid)
    if context.args and context.args[0].isdigit() and int(context.args[0]) != uid:
        DB.execute(
            "UPDATE users SET ref=? WHERE id=? AND ref IS NULL",
            (int(context.args[0]), uid),
        )
        DB.commit()
    await update.message.reply_text(msg(uid, 0) + "\n/lang • /premium • /invite")


async def lang(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Language",
        reply_markup=InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("Uzbek", callback_data="lang:uz"),
                    InlineKeyboardButton("Русский", callback_data="lang:ru"),
                ],
                [
                    InlineKeyboardButton("Тоҷикӣ", callback_data="lang:tj"),
                    InlineKeyboardButton("English", callback_data="lang:en"),
                ],
            ]
        ),
    )


async def premium(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Premium: 15 TJS/month (proposed). Payment integration is not enabled. "
        "Contact administrator."
    )


async def invite(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        f"https://t.me/{context.bot.username}?start={update.effective_user.id}"
    )


async def stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id == ADMIN:
        result = DB.execute(
            "SELECT COUNT(*),COALESCE(SUM(premium),0) FROM users"
        ).fetchone()
        await update.message.reply_text(str(result))


async def grant(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if (
        update.effective_user.id == ADMIN
        and len(context.args) == 2
        and context.args[0].isdigit()
        and context.args[1] in ("0", "1")
    ):
        user(int(context.args[0]))
        DB.execute(
            "UPDATE users SET premium=? WHERE id=?",
            (int(context.args[1]), int(context.args[0]),
            ),
        )
        DB.commit()
        await update.message.reply_text("Updated")


HOSTS = {
    "instagram.com",
    "www.instagram.com",
    "tiktok.com",
    "www.tiktok.com",
    "vm.tiktok.com",
    "vt.tiktok.com",
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "youtu.be",
}


async def link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    url = update.message.text.strip()
    parsed = urlparse(url)
    if (
        parsed.scheme != "https"
        or parsed.hostname not in HOSTS
        or parsed.username
        or parsed.password
    ):
        await update.message.reply_text(msg(update.effective_user.id, 0))
        return
    context.user_data["url"] = url
    await update.message.reply_text(
        msg(update.effective_user.id, 1),
        reply_markup=InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("MP4 360p", callback_data="360"),
                    InlineKeyboardButton("MP4 720p", callback_data="720"),
                ],
                [InlineKeyboardButton("MP3", callback_data="mp3")],
            ]
        ),
    )


SEM = asyncio.Semaphore(2)


def download(url, mode, folder):
    options = {
        "outtmpl": folder + "/media.%(ext)s",
        "noplaylist": True,
        "quiet": True,
        "socket_timeout": 15,
        "retries": 1,
        "max_filesize": 45 * 1024 * 1024,
        "match_filter": yt_dlp.utils.match_filter_func("duration <= 600"),
        "format": (
            "bestaudio/best"
            if mode == "mp3"
            else f"best[height<={mode}][ext=mp4]/best[height<={mode}]"
        ),
    }
    if mode == "mp3":
        options["postprocessors"] = [
            {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "128"}
        ]
    with yt_dlp.YoutubeDL(options) as ydl:
        ydl.download([url])
    files = [
        path
        for path in Path(folder).glob("media.*")
        if path.suffix not in (".part", ".ytdl")
        and path.stat().st_size <= 45 * 1024 * 1024
    ]
    if not files:
        raise ValueError("No file")
    return files[0]


async def click(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    uid = update.effective_user.id
    data = query.data

    if data.startswith("lang:"):
        language = data[5:]
        user(uid)
        if language in LANG:
            DB.execute("UPDATE users SET lang=? WHERE id=?", (language, uid))
            DB.commit()
            await query.edit_message_text(msg(uid, 0))
        return
    if data not in ("360", "720", "mp3"):
        return

    url = context.user_data.pop("url", None)
    if not url:
        await query.edit_message_text(msg(uid, 0))
        return

    _, is_premium, day, used = user(uid)
    today = date.today().isoformat()
    used = used if day == today else 0
    if used >= (50 if is_premium else 5):
        await query.edit_message_text(msg(uid, 2))
        return
    DB.execute(
        "UPDATE users SET day=?,used=? WHERE id=?", (today, used + 1, uid)
    )
    DB.commit()
    await query.edit_message_text("⏳ Processing…")

    try:
        async with SEM:
            with tempfile.TemporaryDirectory() as folder:
                path = await asyncio.to_thread(download, url, data, folder)
                with path.open("rb") as file:
                    await query.message.reply_document(
                        file, filename=path.name, write_timeout=120
                    )
    except Exception:
        logging.warning("Media processing failed")
        await query.message.reply_text(msg(uid, 3))


async def main():
    app = Application.builder().token(TOKEN).updater(None).build()
    for name, handler in [
        ("start", start),
        ("lang", lang),
        ("premium", premium),
        ("invite", invite),
        ("stats", stats),
        ("grant", grant),
    ]:
        app.add_handler(CommandHandler(name, handler))
    app.add_handler(CallbackQueryHandler(click))
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, link)
    )

    async def hook(request):
        if request.headers.get("X-Telegram-Bot-Api-Secret-Token") != SECRET:
            return web.Response(status=403)
        await app.update_queue.put(
            Update.de_json(await request.json(), app.bot)
        )
        return web.Response(text="ok")

    async def health(request):
        return web.Response(text="ok")

    async with app:
        await app.start()
        server = web.Application(client_max_size=1024 * 1024)
        server.router.add_post("/webhook", hook)
        server.router.add_get("/", health)
        runner = web.AppRunner(server)
        await runner.setup()
        await web.TCPSite(
            runner, "0.0.0.0", int(os.getenv("PORT", "10000"))
        ).start()
        await app.bot.set_webhook(
            BASE + "/webhook",
            secret_token=SECRET,
        )
        await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
