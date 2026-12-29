import os
import sys
import time
import asyncio

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from config import load_dotenv_manual
from db import get_db, init_db

load_dotenv_manual()
API_ID = int(os.getenv("RELAYER_API_ID", "0") or "0")
API_HASH = os.getenv("RELAYER_API_HASH", "").strip()


def credit_incoming_nft_to_user(sender_tg_id: int, gift_title: str, model_name: str = "") -> dict:
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute("SELECT * FROM nft_catalog WHERE LOWER(name) = LOWER(?) LIMIT 1", (gift_title.strip(),))
        cat = cur.fetchone()
        if cat:
            nft_id = cat["id"]
            price_ton = float(cat["price_ton"])
            rarity = cat["rarity"]
            icon = cat["icon"]
            lottie_url = cat["lottie_url"]
            display_name = f"{cat['name']} ({model_name})" if model_name else cat["name"]
        else:
            nft_id = gift_title.lower().replace(" ", "_")
            price_ton = 5.0
            rarity = "rare"
            icon = ""
            lottie_url = ""
            display_name = gift_title

        uid = f"relayer_{int(time.time())}_{sender_tg_id}"
        cur.execute("""
        INSERT INTO user_nfts (uid, tg_id, nft_id, name, price_ton, rarity, icon, lottie_url, status, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'owned', ?)
        """, (uid, sender_tg_id, nft_id, display_name, price_ton, rarity, icon, lottie_url, int(time.time())))
        conn.commit()
        return {"uid": uid, "name": display_name, "price_ton": price_ton}
    finally:
        conn.close()


def fetch_pending_withdrawals():
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute("""
        SELECT id, tg_id, username, nft_uid, nft_id, nft_name
        FROM nft_requests
        WHERE req_type = 'withdraw' AND status = 'pending'
        ORDER BY id ASC
        LIMIT 10
        """)
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def mark_withdrawal_completed(req_id: int, nft_uid: str):
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("UPDATE nft_requests SET status = 'approved' WHERE id = ?", (req_id,))
        if nft_uid:
            conn.execute("UPDATE user_nfts SET status = 'withdrawn' WHERE uid = ?", (nft_uid,))
        conn.execute("COMMIT")
    finally:
        conn.close()


async def process_withdraw_queue(client):
    from telethon.tl import functions, types

    while True:
        try:
            pending = await asyncio.to_thread(fetch_pending_withdrawals)
            if pending:
                me = await client.get_input_entity("me")
                saved = await client(functions.payments.GetSavedStarGiftsRequest(peer=me, offset="", limit=100))
                gifts = getattr(saved, "gifts", []) or []

                for req in pending:
                    target_entity = None
                    try:
                        target_entity = await client.get_input_entity(int(req["tg_id"]))
                    except Exception:
                        if req.get("username"):
                            try:
                                target_entity = await client.get_input_entity(req["username"])
                            except Exception:
                                target_entity = None

                    if not target_entity:
                        print(f"⏳ [WITHDRAW #{req['id']}] Foydalanuvchi ({req['tg_id']}) hali @axisra ga yozmagan.")
                        continue

                    want_name = str(req["nft_name"]).split("(")[0].strip().lower()
                    matched_msg_id = None
                    for sg in gifts:
                        g_obj = getattr(sg, "gift", None)
                        title = str(getattr(g_obj, "title", "")).strip().lower()
                        msg_id = getattr(sg, "msg_id", None)
                        if msg_id and title and (title == want_name or want_name in title):
                            matched_msg_id = msg_id
                            break

                    if not matched_msg_id:
                        print(f"⚠️ [WITHDRAW #{req['id']}] @axisra hisobida '{req['nft_name']}' topilmadi.")
                        continue

                    try:
                        await client(functions.payments.TransferStarGiftRequest(
                            stargift=types.InputSavedStarGiftUser(msg_id=matched_msg_id),
                            to_id=target_entity
                        ))
                        await asyncio.to_thread(mark_withdrawal_completed, int(req["id"]), str(req["nft_uid"] or ""))
                        print(f"✅ [WITHDRAW #{req['id']}] '{req['nft_name']}' -> ID {req['tg_id']} ga avtomatik yuborildi!")
                    except Exception as e:
                        print(f"❌ [WITHDRAW #{req['id']}] Yuborishda xato (Stars yetishmasligi mumkin): {e}")
        except Exception as e:
            print(f"⚠️ [WITHDRAW LOOP] {e}")

        await asyncio.sleep(5)


async def start_relayer():
    init_db()
    if not API_ID or not API_HASH:
        print("⚠️ RELAYER_API_ID va RELAYER_API_HASH ni .env faylga yozing (my.telegram.org dan olinadi).")
        return

    try:
        from telethon import TelegramClient, events
    except ImportError:
        print("⚠️ Avval telethon o'rnating: pip install telethon")
        return

    client = TelegramClient("axisra_relayer_session", API_ID, API_HASH)

    @client.on(events.Raw)
    async def handle_raw_gift(event):
        msg = getattr(event, "message", None)
        action = getattr(msg, "action", None) if msg else None
        if not action:
            return
        action_name = action.__class__.__name__
        if "StarGift" in action_name:
            from_id = getattr(msg, "from_id", None)
            peer_id = getattr(msg, "peer_id", None)
            if getattr(from_id, "channel_id", None) or getattr(peer_id, "channel_id", None):
                print("⛔ [AXISRA RELAYER] Kanaldan yuborilgan sovg'a rad etildi.")
                return
            sender_id = getattr(from_id, "user_id", None) or getattr(peer_id, "user_id", None)
            gift_obj = getattr(action, "gift", None)
            title = getattr(gift_obj, "title", "Telegram Gift")
            model = ""
            for attr in getattr(gift_obj, "attributes", []) or []:
                if "Model" in attr.__class__.__name__:
                    model = getattr(attr, "name", "")
            if sender_id:
                res = credit_incoming_nft_to_user(int(sender_id), str(title), str(model))
                print(f"✅ [AXISRA RELAYER] ID {sender_id} ga {res['name']} ({res['price_ton']} TON) inventariga qo'shildi!")

    print("🚀 [AXISRA RELAYER] @axisra profili Avto-Deposit va Avto-Yechishga ulandi...")
    await client.start()
    asyncio.create_task(process_withdraw_queue(client))
    await client.run_until_disconnected()


if __name__ == "__main__":
    asyncio.run(start_relayer())
