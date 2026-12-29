import os
import sys
import asyncio
import uvicorn

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from config import PORT, BOT_TOKEN
from db import init_db
from backend.server import create_app
from bot.telegram_bot import run_telegram_bot_polling


async def run_relayer_safe():
    for attempt in range(1, 4):
        try:
            from relayer.nft_relayer import start_relayer
            await start_relayer()
            return
        except Exception as e:
            print(f"⚠️ [AXISRA RELAYER] Ulanishda xato ({attempt}/3): {e}")
            if attempt < 3:
                await asyncio.sleep(5)
    print("ℹ️ [AXISRA RELAYER] Vaqtincha o'chirildi — Web Server va Telegram Bot to'liq ishlamoqda.")


async def main():
    init_db()
    app = create_app()

    config = uvicorn.Config(app, host="0.0.0.0", port=PORT, log_level="warning", access_log=False)
    server = uvicorn.Server(config)

    tasks = [asyncio.create_task(server.serve())]

    if BOT_TOKEN and "BU_YERGA" not in BOT_TOKEN:
        tasks.append(asyncio.create_task(run_telegram_bot_polling()))
    else:
        print("⚠️ BOT_TOKEN .env faylda kiritilmagan — faqat Web Server ishlayapti.")

    session_file = os.path.join(ROOT_DIR, "axisra_relayer_session.session")
    api_id = os.getenv("RELAYER_API_ID", "").strip()
    api_hash = os.getenv("RELAYER_API_HASH", "").strip()
    if os.path.exists(session_file) and api_id and api_hash:
        tasks.append(asyncio.create_task(run_relayer_safe()))
        print("🎁 [AXISRA] @axisra NFT Avto-Relayer xavfsiz rejimda ulanmoqda...")

    print(f"🔥 [AXISRA] Tezkor Realtime Server + Telegram Bot ishga tushmoqda: http://0.0.0.0:{PORT}")
    await asyncio.gather(*tasks, return_exceptions=True)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("🛑 AXISRA to'xtatildi.")
