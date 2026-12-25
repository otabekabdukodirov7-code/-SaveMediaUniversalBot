# -SaveMediaUniversalBot
import os, asyncio, sqlite3, tempfile, re, logging, secrets
from pathlib import Path
from urllib.parse import urlparse
from aiohttp import web
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, ContextTypes, filters
import yt_dlp
logging.basicConfig(level=logging.INFO)
logging.getLogger('httpx').setLevel(logging.WARNING)
TOKEN=os.environ['BOT_TOKEN']; ADMIN=int(os.getenv('ADMIN_ID','0')); BASE=os.environ['PUBLIC_URL'].rstrip('/')
SECRET=os.getenv('WEBHOOK_SECRET') or secrets.token_hex(24)
DB=sqlite3.connect(os.getenv('DB_PATH','users.db'))
DB.execute('CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, lang TEXT DEFAULT "uz", premium INTEGER DEFAULT 0, ref INTEGER, day TEXT, used INTEGER DEFAULT 0)'); DB.commit()
from datetime import date
LANG={'uz':('Havolani yuboring. Faqat yuklashga ruxsat berilgan videolar.','Formatni tanlang','Kunlik limit tugadi','Yuklab bo‘lmadi. Platforma cheklovi yoki fayl hajmini tekshiring.'),'ru':('Отправьте ссылку на разрешённое видео.','Выберите формат','Дневной лимит исчерпан','Не удалось загрузить видео.'),'tj':('Пайванди видеои иҷозатдодашударо фиристед.','Форматро интихоб кунед','Лимити рӯзона тамом шуд','Боргирӣ нашуд.'),'en':('Send a link to media you are allowed to download.','Choose format','Daily limit reached','Download failed.')}
def user(uid):
 DB.execute('INSERT OR IGNORE INTO users(id) VALUES (?)',(uid,)); DB.commit(); return DB.execute('SELECT lang,premium,day,used FROM users WHERE id=?',(uid,)).fetchone()
def msg(uid,i): return LANG[user(uid)[0]][i]
async def start(u,c):
 uid=u.effective_user.id; user(uid)
 if c.args and c.args[0].isdigit() and int(c.args[0])!=uid:
  DB.execute('UPDATE users SET ref=? WHERE id=? AND ref IS NULL',(int(c.args[0]),uid)); DB.commit()
 await u.message.reply_text(msg(uid,0)+'\n/lang • /premium • /invite')
async def lang(u,c):
 await u.message.reply_text('Language',reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(x,callback_data='lang:'+k) for k,x in [('uz','Uzbek'),('ru','Русский')]], [InlineKeyboardButton(x,callback_data='lang:'+k) for k,x in [('tj','Тоҷикӣ'),('en','English')]]]))
async def premium(u,c): await u.message.reply_text('Premium: 15 TJS/month (proposed). Payment integration is not enabled. Contact administrator.')
async def invite(u,c): await u.message.reply_text(f'https://t.me/{c.bot.username}?start={u.effective_user.id}')
async def stats(u,c):
 if u.effective_user.id==ADMIN: await u.message.reply_text(str(DB.execute('SELECT COUNT(*),COALESCE(SUM(premium),0) FROM users').fetchone()))
async def grant(u,c):
 if u.effective_user.id==ADMIN and len(c.args)==2 and c.args[0].isdigit() and c.args[1] in ('0','1'):
  user(int(c.args[0])); DB.execute('UPDATE users SET premium=? WHERE id=?',(int(c.args[1]),int(c.args[0]))); DB.commit(); await u.message.reply_text('Updated')
HOSTS={'instagram.com','www.instagram.com','tiktok.com','www.tiktok.com','vm.tiktok.com','vt.tiktok.com','youtube.com','www.youtube.com','m.youtube.com','youtu.be'}
async def link(u,c):
 url=u.message.text.strip(); p=urlparse(url)
 if p.scheme!='https' or p.hostname not in HOSTS or p.username or p.password: return await u.message.reply_text(msg(u.effective_user.id,0))
 c.user_data['url']=url
 await u.message.reply_text(msg(u.effective_user.id,1),reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('MP4 360p',callback_data='360'),InlineKeyboardButton('MP4 720p',callback_data='720')],[InlineKeyboardButton('MP3',callback_data='mp3')]]))
SEM=asyncio.Semaphore(2)
def download(url,mode,folder):
 opts={'outtmpl':folder+'/media.%(ext)s','noplaylist':True,'quiet':True,'socket_timeout':15,'retries':1,'max_filesize':45*1024*1024,'match_filter':yt_dlp.utils.match_filter_func('duration <= 600'),'format':'bestaudio/best' if mode=='mp3' else f'best[height<={mode}][ext=mp4]/best[height<={mode}]'}
 if mode=='mp3': opts['postprocessors']=[{'key':'FFmpegExtractAudio','preferredcodec':'mp3','preferredquality':'128'}]
 with yt_dlp.YoutubeDL(opts) as y: y.download([url])
 files=[p for p in Path(folder).glob('media.*') if p.suffix not in ('.part','.ytdl') and p.stat().st_size<=45*1024*1024]
 if not files: raise ValueError('No file')
 return files[0]
async def click(u,c):
 q=u.callback_query; await q.answer(); uid=u.effective_user.id; data=q.data
 if data.startswith('lang:'):
  k=data[5:]; user(uid)
  if k in LANG: DB.execute('UPDATE users SET lang=? WHERE id=?',(k,uid)); DB.commit(); await q.edit_message_text(msg(uid,0))
  return
 if data not in ('360','720','mp3'): return
 url=c.user_data.pop('url',None)
 if not url: return await q.edit_message_text(msg(uid,0))
 _,premium,day,used=user(uid); today=date.today().isoformat(); used=used if day==today else 0
 if used >= (50 if premium else 5): return await q.edit_message_text(msg(uid,2))
 DB.execute('UPDATE users SET day=?,used=? WHERE id=?',(today,used+1,uid)); DB.commit()
 await q.edit_message_text('⏳ Processing…')
 try:
  async with SEM:
   with tempfile.TemporaryDirectory() as folder:
    path=await asyncio.to_thread(download,url,data,folder)
    with path.open('rb') as f: await q.message.reply_document(f,filename=path.name,write_timeout=120)
 except Exception:
  logging.warning('Media processing failed'); await q.message.reply_text(msg(uid,3))
async def main():
 app=Application.builder().token(TOKEN).updater(None).build()
 for name,fn in [('start',start),('lang',lang),('premium',premium),('invite',invite),('stats',stats),('grant',grant)]: app.add_handler(CommandHandler(name,fn))
 app.add_handler(CallbackQueryHandler(click)); app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND,link))
 async def hook(r):
  if r.headers.get('X-Telegram-Bot-Api-Secret-Token')!=SECRET: return web.Response(status=403)
  await app.update_queue.put(Update.de_json(await r.json(),app.bot)); return web.Response(text='ok')
 async def health(r): return web.Response(text='ok')
 async with app:
  await app.start(); server=web.Application(client_max_size=1024*1024); server.router.add_post('/webhook',hook); server.router.add_get('/',health)
  runner=web.AppRunner(server); await runner.setup(); await web.TCPSite(runner,'0.0.0.0',int(os.getenv('PORT','10000'))).start()
  await app.bot.set_webhook(BASE+'/webhook',secret_token=SECRET); await asyncio.Event().wait()
if __name__=='__main__': asyncio.run(main()). 
# SaveMedia AI
Upload files to GitHub. On Render create a Web Service, connect repository, select Docker and Free plan. Set environment variables BOT_TOKEN (BotFather secret), ADMIN_ID (numeric Telegram ID), PUBLIC_URL (Render HTTPS service URL), WEBHOOK_SECRET (random alphanumeric secret). Deploy. Test /start, /lang, and authorized media links. Admin commands /stats and /grant USER_ID 1 or 0. Free plan sleeps and local SQLite data may disappear on redeploy; persistent storage/database required for production. Premium is manually granted, not paid or time-limited. Referrals are recorded, no rewards implemented. Downloads may fail due to provider restrictions; do not bypass access controls. Only authorized content. 45 MB, 10 minute limit. This is an untested starter, not production-ready.
python-telegram-bot>=21,<23
aiohttp>=3.10,<4
yt-dlp

## Render deployment

1. Open Render and use **New > Blueprint**.
2. Connect this repository and select `render.yaml`.
3. Set `BOT_TOKEN` to a new token from BotFather.
4. Set `ADMIN_ID` to the numeric Telegram user ID.
5. Deploy the service. Render's `RENDER_EXTERNAL_URL` is detected automatically.

Rotate the bot token before deployment if it has ever been shared outside BotFather.
