import os
import sys
import html
import json
import asyncio
from typing import Optional, Dict, Any
import aiohttp

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from config import (
    BOT_TOKEN,
    BOT_NAME,
    BOT_USERNAME,
    WEBAPP_URL,
    SUPPORT_URL,
    PROMO_VIDEO_PATH,
    ADMIN_TG_ID,
)
from db import (
    init_db,
    get_db,
    get_bot_kv,
    set_bot_kv,
    register_or_update_user,
)

START_CAPTION = (
    "<b>AXISRA botiga xush kelibsiz!</b>\n"
    "O'yin boshlash uchun «Boshlash» tugmasini bosing."
)


def build_start_keyboard() -> Dict[str, Any]:
    if WEBAPP_URL.startswith("https://"):
        start_btn = {"text": "🚀 Boshlash", "web_app": {"url": WEBAPP_URL}}
    else:
        start_btn = {"text": "🚀 Boshlash", "callback_data": "open_webapp_info"}

    return {
        "inline_keyboard": [
            [start_btn],
            [{"text": "💬 Qo'llab-quvvatlash", "url": SUPPORT_URL}],
        ]
    }


async def tg_api_call(session: aiohttp.ClientSession, method: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    try:
        async with session.post(url, json=payload or {}, timeout=aiohttp.ClientTimeout(total=25)) as resp:
            return await resp.json()
    except Exception as e:
        return {"ok": False, "description": str(e)}


async def send_start_promo_video(session: aiohttp.ClientSession, chat_id: int) -> None:
    reply_markup = build_start_keyboard()
    cached_file_id = await asyncio.to_thread(get_bot_kv, "promo_video_file_id")

    if cached_file_id:
        res = await tg_api_call(session, "sendVideo", {
            "chat_id": chat_id,
            "video": cached_file_id,
            "caption": START_CAPTION,
            "parse_mode": "HTML",
            "supports_streaming": True,
            "reply_markup": reply_markup,
        })
        if res.get("ok"):
            return

    video_path = PROMO_VIDEO_PATH
    if not os.path.isabs(video_path):
        video_path = os.path.join(ROOT_DIR, video_path)

    if os.path.exists(video_path):
        url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendVideo"
        try:
            with open(video_path, "rb") as vf:
                video_bytes = vf.read()
            form = aiohttp.FormData()
            form.add_field("chat_id", str(chat_id))
            form.add_field("caption", START_CAPTION)
            form.add_field("parse_mode", "HTML")
            form.add_field("supports_streaming", "true")
            form.add_field("reply_markup", json.dumps(reply_markup, ensure_ascii=False))
            form.add_field("video", video_bytes, filename="axisra_promo_uz.mp4", content_type="video/mp4")

            async with session.post(url, data=form, timeout=aiohttp.ClientTimeout(total=60)) as resp:
                res = await resp.json()
                if res.get("ok"):
                    fid = (res.get("result") or {}).get("video", {}).get("file_id")
                    if fid:
                        await asyncio.to_thread(set_bot_kv, "promo_video_file_id", fid)
                    return
        except Exception as e:
            print(f"⚠️ [{BOT_NAME} BOT] Video yuborishda xato: {e}")

    await tg_api_call(session, "sendMessage", {
        "chat_id": chat_id,
        "text": START_CAPTION,
        "parse_mode": "HTML",
        "reply_markup": reply_markup,
        "disable_web_page_preview": True,
    })


async def configure_bot_identity(session: aiohttp.ClientSession) -> str:
    me = await tg_api_call(session, "getMe")
    if not me.get("ok"):
        print(f"⚠️ [{BOT_NAME} BOT] BOT_TOKEN noto'g'ri yoki ulanmadi: {me.get('description')}")
        return BOT_USERNAME

    bot_info = me.get("result", {})
    bot_username = bot_info.get("username", BOT_USERNAME)
    print(f"✅ [{BOT_NAME} BOT] Telegram bot ulandi: @{bot_username} (ID: {bot_info.get('id')})")

    await tg_api_call(session, "setMyDescription", {
        "description": (
            f"💎 {BOT_NAME} — Rasmiy Telegram Mini-App!\n\n"
            "🚀 Raketka Crash, ⚔️ PvP Arena, ⚡ NFT Upgrade, 🎡 Ruletka, 💣 Mines, 🟣 Plinko va 🎲 Dice!\n"
            "Boshlash uchun /start tugmasini bosing 👇"
        )
    })
    await tg_api_call(session, "setMyShortDescription", {
        "short_description": f"💎 {BOT_NAME} — Telegram o'yinlar, NFT Upgrade va TON konkurslar!"
    })
    await tg_api_call(session, "setMyCommands", {
        "commands": [
            {"command": "start", "description": "🚀 Boshlash"},
        ]
    })

    if WEBAPP_URL.startswith("https://"):
        await tg_api_call(session, "setChatMenuButton", {
            "menu_button": {
                "type": "web_app",
                "text": "🚀 Boshlash",
                "web_app": {"url": WEBAPP_URL}
            }
        })

    await tg_api_call(session, "deleteWebhook", {"drop_pending_updates": False})
    return bot_username


async def handle_bot_message(session: aiohttp.ClientSession, msg: Dict[str, Any], bot_username: str) -> None:
    chat = msg.get("chat") or {}
    chat_id = chat.get("id")
    from_user = msg.get("from") or {}
    tg_id = int(from_user.get("id") or chat_id or 0)
    if not chat_id or not tg_id:
        return

    username = from_user.get("username") or ""
    first_name = from_user.get("first_name") or "Player"
    text = (msg.get("text") or "").strip()

    ref_by: Optional[int] = None
    if text.startswith("/start"):
        parts = text.split(maxsplit=1)
        if len(parts) > 1 and parts[1].strip().isdigit():
            ref_by = int(parts[1].strip())

    user = await asyncio.to_thread(
        register_or_update_user, tg_id, username, first_name, "", ref_by
    )

    if user.get("ref_rewarded_to"):
        inviter_id = user["ref_rewarded_to"]
        await tg_api_call(session, "sendMessage", {
            "chat_id": inviter_id,
            "text": f"🎉 <b>Yangi referal!</b> Do'stingiz <b>{html.escape(first_name)}</b> sizning havolangiz orqali kirdi.\n🎟 Sizga <b>+2 ta Bilet</b> qo'shildi!",
            "parse_mode": "HTML"
        })

    if tg_id == ADMIN_TG_ID:
        if text.startswith("/stats"):
            def _get_stats():
                conn = get_db()
                try:
                    row = conn.execute("SELECT COUNT(*) as cnt, COALESCE(SUM(balance), 0) as total_bal FROM users").fetchone()
                    return dict(row)
                finally:
                    conn.close()
            st = await asyncio.to_thread(_get_stats)
            await tg_api_call(session, "sendMessage", {
                "chat_id": chat_id,
                "text": (
                    f"📊 <b>{html.escape(BOT_NAME)} Admin Statistikasi</b>\n\n"
                    f"👥 Jami foydalanuvchilar: <b>{st['cnt']} ta</b>\n"
                    f"💎 Umumiy balanslar: <b>{float(st['total_bal']):.2f} TON</b>"
                ),
                "parse_mode": "HTML"
            })
            return

        if text.startswith("/give "):
            parts = text.split()
            if len(parts) >= 3 and parts[1].isdigit():
                try:
                    target_id = int(parts[1])
                    amt = float(parts[2])
                    def _give():
                        conn = get_db()
                        try:
                            conn.execute("BEGIN IMMEDIATE")
                            conn.execute("UPDATE users SET balance = ROUND(balance + ?, 4) WHERE tg_id = ?", (amt, target_id))
                            conn.execute("COMMIT")
                        finally:
                            conn.close()
                    await asyncio.to_thread(_give)
                    await tg_api_call(session, "sendMessage", {
                        "chat_id": chat_id,
                        "text": f"✅ ID <code>{target_id}</code> balansiga <b>+{amt:.2f} TON</b> qo'shildi!",
                        "parse_mode": "HTML"
                    })
                    return
                except ValueError:
                    pass

    await send_start_promo_video(session, chat_id)


async def handle_callback_query(session: aiohttp.ClientSession, cq: Dict[str, Any]) -> None:
    cq_id = cq.get("id")
    data = cq.get("data") or ""
    msg = cq.get("message") or {}
    chat_id = (msg.get("chat") or {}).get("id")
    if data == "open_webapp_info" and chat_id:
        await tg_api_call(session, "answerCallbackQuery", {"callback_query_id": cq_id})
        await tg_api_call(session, "sendMessage", {
            "chat_id": chat_id,
            "text": f"🌐 Mini-App manzili: {html.escape(WEBAPP_URL)}\n<i>Telegram ichidan ochish uchun .env faylda HTTPS WEBAPP_URL yozing.</i>",
            "parse_mode": "HTML"
        })
    else:
        await tg_api_call(session, "answerCallbackQuery", {"callback_query_id": cq_id})


async def run_telegram_bot_polling() -> None:
    init_db()
    if not BOT_TOKEN or ":" not in BOT_TOKEN or "TOKEN" in BOT_TOKEN:
        print(f"⚠️ [{BOT_NAME} BOT] .env faylda haqiqiy BOT_TOKEN yozilmagan!")
        return

    offset = 0
    sem = asyncio.Semaphore(40)
    connector = aiohttp.TCPConnector(limit=100, limit_per_host=50, ttl_dns_cache=300)

    async def process_update(session: aiohttp.ClientSession, upd: Dict[str, Any], bot_username: str) -> None:
        async with sem:
            try:
                if "message" in upd:
                    await handle_bot_message(session, upd["message"], bot_username)
                elif "callback_query" in upd:
                    await handle_callback_query(session, upd["callback_query"])
            except Exception as inner_err:
                print(f"⚠️ [{BOT_NAME} BOT] Xabar qayta ishlashda xato: {inner_err}")

    async with aiohttp.ClientSession(connector=connector) as session:
        bot_username = await configure_bot_identity(session)
        print(f"🚀 [{BOT_NAME} BOT] @{bot_username} parallel rejimda ishga tushdi!")
        while True:
            try:
                resp = await tg_api_call(session, "getUpdates", {
                    "offset": offset,
                    "timeout": 20,
                    "allowed_updates": ["message", "callback_query"]
                })
                if not resp.get("ok"):
                    await asyncio.sleep(3)
                    continue

                for upd in resp.get("result", []):
                    offset = upd["update_id"] + 1
                    asyncio.create_task(process_update(session, upd, bot_username))
            except asyncio.CancelledError:
                break
            except Exception as err:
                print(f"⚠️ [{BOT_NAME} BOT] Polling xatosi: {err}")
                await asyncio.sleep(3)


if __name__ == "__main__":
    asyncio.run(run_telegram_bot_polling())
