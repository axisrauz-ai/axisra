import os
import sys
import time
import json
import random
import asyncio
from collections import OrderedDict
from contextlib import asynccontextmanager
from typing import Optional, Dict, Any
import aiohttp
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
import uvicorn

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from config import (
    BOT_TOKEN,
    BOT_NAME,
    TON_WALLET_ADDRESS,
    TONAPI_KEY,
    CHANNEL_USERNAME,
    WEBAPP_URL,
    PORT,
    ADMIN_TG_ID,
    STRICT_TG_AUTH,
)
from db import (
    get_db, init_db, register_or_update_user, confirm_deposit_atomic, claim_daily_ticket_24h,
    get_all_sequences, get_user_and_shared_histories, commit_user_game_state,
    pvp_get_or_advance_state, pvp_place_bet_atomic,
    list_and_advance_contests, create_contest_db, bet_contest_tickets_db, reset_all_user_facing_data_db
)
from backend.security import (
    verify_telegram_init_data,
    verify_admin_password,
    create_admin_token,
    verify_admin_token,
    SlidingWindowRateLimiter,
    AdminBruteForceGuard,
)


def create_app(lifespan=None) -> FastAPI:
    http_session_holder: Dict[str, Optional[aiohttp.ClientSession]] = {"session": None}

    @asynccontextmanager
    async def default_lifespan(app: FastAPI):
        init_db()
        connector = aiohttp.TCPConnector(limit=200, limit_per_host=60, ttl_dns_cache=300)
        http_session_holder["session"] = aiohttp.ClientSession(connector=connector)
        try:
            if lifespan is not None:
                async with lifespan(app):
                    yield
            else:
                yield
        finally:
            sess = http_session_holder.get("session")
            if sess and not sess.closed:
                await sess.close()

    application = FastAPI(title=f"{BOT_NAME} Secure Backend", version="5.0.0", lifespan=default_lifespan)

    allowed_origins = [WEBAPP_URL] if WEBAPP_URL.startswith("https://") else ["*"]
    application.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "X-Telegram-Init-Data", "X-Admin-Token"],
    )

    api_limiter = SlidingWindowRateLimiter(max_requests=100, window_sec=60)
    admin_guard = AdminBruteForceGuard(max_fails=5, lock_sec=900)
    lottie_cache: OrderedDict = OrderedDict()
    html_cache: Dict[str, Any] = {"mtime": 0.0, "content": ""}

    def get_client_ip(request: Request) -> str:
        fwd = request.headers.get("X-Forwarded-For")
        if fwd:
            return fwd.split(",")[0].strip()
        return request.client.host if request.client else "unknown"

    @application.middleware("http")
    async def security_and_rate_limit_middleware(request: Request, call_next):
        if request.url.path.startswith("/api/"):
            ip = get_client_ip(request)
            if not api_limiter.allow(ip):
                return JSONResponse(
                    {"ok": False, "detail": "Juda ko'p so'rov yuborildi. Biroz kuting."},
                    status_code=429,
                )
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
        return response

    async def get_http_session() -> aiohttp.ClientSession:
        sess = http_session_holder.get("session")
        if sess is None or sess.closed:
            connector = aiohttp.TCPConnector(limit=200, limit_per_host=60, ttl_dns_cache=300)
            sess = aiohttp.ClientSession(connector=connector)
            http_session_holder["session"] = sess
        return sess

    def resolve_verified_user(request: Request, body: Dict[str, Any]) -> Dict[str, Any]:

        init_data = request.headers.get("X-Telegram-Init-Data", "").strip() or str(body.get("init_data", "")).strip()
        if init_data and BOT_TOKEN and ":" in BOT_TOKEN:
            tg_user = verify_telegram_init_data(init_data, BOT_TOKEN)
            if not tg_user:
                raise HTTPException(status_code=401, detail="Telegram sessiya imzosi noto'g'ri yoki eskirgan.")
            return {
                "tg_id": int(tg_user["id"]),
                "username": str(tg_user.get("username", "")),
                "first_name": str(tg_user.get("first_name", "Player")),
                "photo_url": str(tg_user.get("photo_url", "")),
            }

        if STRICT_TG_AUTH and BOT_TOKEN and ":" in BOT_TOKEN and "TOKEN" not in BOT_TOKEN:
            raise HTTPException(status_code=401, detail="Faqat rasmiy Telegram Mini-App orqali kirish mumkin.")


        tg_id = int(body.get("tg_id", 0) or 0)
        if tg_id <= 0:
            raise HTTPException(status_code=400, detail="Noto'g'ri foydalanuvchi ID.")
        return {
            "tg_id": tg_id,
            "username": str(body.get("username", "")).strip(),
            "first_name": str(body.get("first_name", "Player")).strip(),
            "photo_url": str(body.get("photo_url", "")).strip(),
        }

    def require_admin_token(request: Request) -> None:
        token = request.headers.get("X-Admin-Token", "").strip()
        if not verify_admin_token(token):
            raise HTTPException(status_code=403, detail="Admin ruxsati talab qilinadi.")

    async def check_channel_membership(tg_id: int, channel: str) -> bool:
        if not BOT_TOKEN or ":" not in BOT_TOKEN:
            return False
        chat_id = channel if channel.startswith("@") else f"@{channel}"
        url = f"https://api.telegram.org/bot{BOT_TOKEN}/getChatMember"
        try:
            sess = await get_http_session()
            async with sess.get(url, params={"chat_id": chat_id, "user_id": tg_id}, timeout=aiohttp.ClientTimeout(total=8)) as resp:
                data = await resp.json()
                if not data.get("ok"):
                    return False
                status = data.get("result", {}).get("status", "")
                return status in ("creator", "administrator", "member", "restricted")
        except Exception:
            return False

    async def verify_ton_blockchain_tx(wallet: str, exact_amount_ton: float, since_ts: int) -> Optional[str]:
        expected_nano = int(round(exact_amount_ton * 1_000_000_000))
        tolerance_nano = 2_000_000
        headers = {"Accept": "application/json"}
        if TONAPI_KEY:
            headers["Authorization"] = f"Bearer {TONAPI_KEY}"

        url = f"https://tonapi.io/v2/blockchain/accounts/{wallet}/transactions?limit=25"
        try:
            sess = await get_http_session()
            async with sess.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status != 200:
                    return None
                data = await resp.json()
                for tx in data.get("transactions", []):
                    utime = int(tx.get("utime", 0))
                    if utime + 300 < since_ts:
                        continue
                    in_msg = tx.get("in_msg") or {}
                    val_nano = int(in_msg.get("value", 0))
                    if abs(val_nano - expected_nano) <= tolerance_nano:
                        return tx.get("hash", f"ton_tx_{utime}")
        except Exception:
            return None
        return None

    @application.get("/api/health")
    async def health():
        return {"ok": True, "service": BOT_NAME, "ts": int(time.time())}

    @application.get("/", response_class=HTMLResponse)
    async def serve_mini_app():
        candidates = [
            os.path.join(ROOT_DIR, "miniapp", "index.html"),
            os.path.join(ROOT_DIR, "index.html"),
        ]
        for path in candidates:
            if os.path.exists(path):
                mtime = os.path.getmtime(path)
                if html_cache["content"] and html_cache["mtime"] == mtime:
                    return HTMLResponse(content=html_cache["content"])
                with open(path, "r", encoding="utf-8") as f:
                    content = f.read()
                html_cache["mtime"] = mtime
                html_cache["content"] = content
                return HTMLResponse(content=content)
        return HTMLResponse("<h1>miniapp/index.html topilmadi</h1>", status_code=404)

    @application.post("/api/sync")
    async def sync_user(request: Request):
        body = await request.json()
        u = resolve_verified_user(request, body)
        ref_by = body.get("referred_by")
        valid_ref = int(ref_by) if (ref_by and str(ref_by).isdigit()) else None

        updated = await asyncio.to_thread(
            register_or_update_user, u["tg_id"], u["username"], u["first_name"], u["photo_url"], valid_ref
        )
        if updated.get("is_banned"):
            raise HTTPException(status_code=403, detail="Sizning profilingiz bloklangan (BAN).")


        safe_user = {
            "tg_id": updated["tg_id"],
            "username": updated["username"],
            "first_name": updated["first_name"],
            "photo_url": updated["photo_url"],
            "balance": updated["balance"],
            "tickets": updated["tickets"],
            "best_mult": updated["best_mult"],
            "best_win": updated["best_win"],
            "contest_wins": updated["contest_wins"],
            "ref_count": updated["ref_count"],
            "ref_earned_ton": updated["ref_earned_ton"],
            "is_admin": int(updated["tg_id"]) == ADMIN_TG_ID,
        }
        def _get_nfts():
            conn = get_db()
            try:
                rows = conn.execute(
                    "SELECT uid, nft_id as id, name, price_ton as priceTon, rarity, lottie_url as lottieUrl, status FROM user_nfts WHERE tg_id = ? AND status IN ('owned', 'pending_withdraw') ORDER BY created_at DESC",
                    (u["tg_id"],)
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()
        user_nfts = await asyncio.to_thread(_get_nfts)
        seqs = await asyncio.to_thread(get_all_sequences)
        histories = await asyncio.to_thread(get_user_and_shared_histories, u["tg_id"])
        pvp_live = await asyncio.to_thread(pvp_get_or_advance_state)
        return {
            "ok": True,
            "user": safe_user,
            "user_nfts": user_nfts,
            "seq": seqs,
            "histories": histories,
            "pvp_live": pvp_live,
        }

    @application.post("/api/admin/auth")
    async def admin_auth(request: Request):
        ip = get_client_ip(request)
        locked, rem = admin_guard.is_locked(ip)
        if locked:
            raise HTTPException(status_code=429, detail=f"Ko'p xato urinish! {rem} soniyadan keyin qayta urinib ko'ring.")

        body = await request.json()
        u = resolve_verified_user(request, body)
        if int(u["tg_id"]) != ADMIN_TG_ID:
            admin_guard.record_fail(ip)
            raise HTTPException(status_code=403, detail="Faqat bosh admin kirishi mumkin.")

        password = str(body.get("password", "")).strip()
        if not verify_admin_password(password):
            admin_guard.record_fail(ip)
            raise HTTPException(status_code=403, detail="Admin paroli noto'g'ri!")

        admin_guard.reset(ip)
        token = create_admin_token(ADMIN_TG_ID, ttl_sec=7200)
        return {"ok": True, "admin_token": token, "expires_in": 7200}

    @application.post("/api/admin/overview")
    async def admin_overview(request: Request):
        require_admin_token(request)

        def _query():
            conn = get_db()
            try:
                users = [dict(r) for r in conn.execute("""
                    SELECT u.tg_id, u.username, u.first_name, u.photo_url, u.balance, u.tickets,
                           u.best_mult, u.best_win, u.is_banned, u.created_at,
                           COUNT(n.uid) as nft_count,
                           COALESCE(SUM(n.price_ton), 0) as nft_value_ton
                    FROM users u
                    LEFT JOIN user_nfts n ON n.tg_id = u.tg_id AND n.status = 'owned'
                    GROUP BY u.tg_id
                    ORDER BY (u.balance + COALESCE(SUM(n.price_ton), 0)) DESC, u.created_at DESC
                    LIMIT 300
                """).fetchall()]
                deposits = [dict(r) for r in conn.execute("SELECT id, tg_id, base_amount, exact_amount, wallet_address, status, tries, created_at FROM deposits ORDER BY id DESC LIMIT 100").fetchall()]
                promos = [dict(r) for r in conn.execute("SELECT code, reward_type, amount, max_uses, used_count, claimed_by_json FROM promos ORDER BY rowid DESC").fetchall()]
                nft_reqs = [dict(r) for r in conn.execute("SELECT id, req_type, tg_id, username, nft_uid, nft_id, nft_name, price_ton, status, created_at FROM nft_requests ORDER BY id DESC LIMIT 100").fetchall()]
                return users, deposits, promos, nft_reqs
            finally:
                conn.close()

        users, deposits, promos, nft_reqs = await asyncio.to_thread(_query)
        return {"ok": True, "users": users, "deposits": deposits, "promos": promos, "nft_requests": nft_reqs}

    @application.post("/api/admin/nft/add")
    async def admin_add_nft(request: Request):
        require_admin_token(request)
        body = await request.json()
        nft_id = str(body.get("id", f"nft_{int(time.time())}")).strip()
        name = str(body.get("name", "")).strip()
        price_ton = float(body.get("price_ton", 1.0))
        rarity = str(body.get("rarity", "rare")).strip()
        lottie_url = str(body.get("lottie_url", "")).strip()
        if not name or price_ton <= 0:
            raise HTTPException(status_code=400, detail="NFT nomi va narxi to'g'ri bo'lishi shart.")

        def _insert():
            conn = get_db()
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("""
                INSERT OR REPLACE INTO nft_catalog (id, name, price_ton, rarity, icon, lottie_url)
                VALUES (?, ?, ?, ?, '', ?)
                """, (nft_id, name, price_ton, rarity, lottie_url))
                conn.execute("COMMIT")
            finally:
                conn.close()

        await asyncio.to_thread(_insert)
        return {"ok": True, "id": nft_id}

    @application.post("/api/deposit/create")
    async def create_deposit(request: Request):
        body = await request.json()
        u = resolve_verified_user(request, body)
        base_amount = round(float(body.get("amount", 1.0)), 2)
        if base_amount < 0.1 or base_amount > 100000:
            raise HTTPException(status_code=400, detail="Minimal deposit: 0.1 TON")

        micro_tag = round(random.randint(11, 99) / 10000.0, 4)
        exact_amount = round(base_amount + micro_tag, 4)
        now = int(time.time())

        def _create():
            conn = get_db()
            try:
                conn.execute("BEGIN IMMEDIATE")
                cur = conn.cursor()
                cur.execute("""
                INSERT INTO deposits (tg_id, method, base_amount, exact_amount, wallet_address, status, tries, created_at)
                VALUES (?, 'ton', ?, ?, ?, 'pending', 0, ?)
                """, (u["tg_id"], base_amount, exact_amount, TON_WALLET_ADDRESS, now))
                dep_id = cur.lastrowid
                conn.execute("COMMIT")
                return dep_id
            finally:
                conn.close()

        dep_id = await asyncio.to_thread(_create)
        return {
            "ok": True,
            "deposit_id": dep_id,
            "base_amount": base_amount,
            "exact_amount": exact_amount,
            "wallet_address": TON_WALLET_ADDRESS,
        }

    @application.post("/api/deposit/verify")
    async def verify_deposit(request: Request):
        body = await request.json()
        u = resolve_verified_user(request, body)
        dep_id = int(body.get("deposit_id", 0))

        def _get_dep():
            conn = get_db()
            try:
                row = conn.execute("SELECT * FROM deposits WHERE id = ? AND tg_id = ?", (dep_id, u["tg_id"])).fetchone()
                return dict(row) if row else None
            finally:
                conn.close()

        dep_dict = await asyncio.to_thread(_get_dep)
        if not dep_dict:
            raise HTTPException(status_code=404, detail="Deposit topilmadi.")
        if dep_dict["status"] == "confirmed":
            return {"ok": True, "status": "confirmed", "message": "To'lov allaqachon tasdiqlangan!"}

        tx_hash = await verify_ton_blockchain_tx(
            dep_dict["wallet_address"], float(dep_dict["exact_amount"]), int(dep_dict["created_at"])
        )

        if tx_hash:
            res = await asyncio.to_thread(confirm_deposit_atomic, dep_id, tx_hash)
            if not res.get("ok"):
                raise HTTPException(status_code=409, detail="Ushbu tranzaksiya allaqachon ishlatilgan.")
            return {"ok": True, "status": "confirmed", "amount": res["amount"], "tx_hash": tx_hash}

        def _inc_tries():
            conn = get_db()
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("UPDATE deposits SET tries = tries + 1 WHERE id = ?", (dep_id,))
                row = conn.execute("SELECT tries FROM deposits WHERE id = ?", (dep_id,)).fetchone()
                conn.execute("COMMIT")
                return int(row["tries"])
            finally:
                conn.close()

        new_tries = await asyncio.to_thread(_inc_tries)
        return {
            "ok": False,
            "status": "pending",
            "tries": new_tries,
            "contact_admin": new_tries >= 3,
            "admin_username": "@axisra",
            "message": (
                "3 marta tekshirildi, to'lov hali ko'rinmadi. Admin (@axisra) bilan bog'laning."
                if new_tries >= 3
                else "To'lov hali tushmagan ekan, birozdan so'ng yana Tekshirish tugmasini bosing."
            ),
        }

    @application.post("/api/tasks/check-sub")
    async def api_check_sub(request: Request):
        body = await request.json()
        u = resolve_verified_user(request, body)
        channel = str(body.get("channel", CHANNEL_USERNAME)).strip()
        is_member = await check_channel_membership(u["tg_id"], channel)
        return {"ok": is_member, "channel": channel}

    @application.get("/api/nft/lottie-proxy")
    async def lottie_proxy(slug: str):
        clean_slug = "".join(ch for ch in slug if ch.isalnum() or ch in ("-", "_"))[:64]
        if not clean_slug:
            raise HTTPException(status_code=400, detail="Invalid slug")
        if clean_slug in lottie_cache:
            lottie_cache.move_to_end(clean_slug)
            return lottie_cache[clean_slug]

        base_slug = clean_slug.split("-")[0]
        candidates = [clean_slug, f"{base_slug}-2", f"{base_slug}-10", f"{base_slug}-100"]
        exact_drop = {"background", "backdrop", "pattern", "symbol", "bg", "card_bg"}
        try:
            sess = await get_http_session()
            for cand in candidates:
                url = f"https://nft.fragment.com/gift/{cand}.lottie.json"
                async with sess.get(url, timeout=aiohttp.ClientTimeout(total=8)) as resp:
                    if resp.status != 200:
                        continue
                    data = await resp.json(content_type=None)
                    if isinstance(data, dict) and isinstance(data.get("layers"), list):
                        model_only = [
                            ly for ly in data["layers"]
                            if str(ly.get("nm", "")).strip().lower() not in exact_drop
                        ]
                        if model_only:
                            data["layers"] = model_only
                    lottie_cache[clean_slug] = data
                    if len(lottie_cache) > 250:
                        lottie_cache.popitem(last=False)
                    return data
            raise HTTPException(status_code=404, detail="Lottie topilmadi")
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(status_code=502, detail="Fragment ulanish xatosi")

    @application.get("/api/nft/catalog")
    async def get_nft_catalog():
        def _cat():
            conn = get_db()
            try:
                return [dict(r) for r in conn.execute("SELECT id, name, price_ton, rarity, lottie_url FROM nft_catalog ORDER BY price_ton DESC").fetchall()]
            finally:
                conn.close()
        items = await asyncio.to_thread(_cat)
        return {"ok": True, "catalog": items}

    @application.post("/api/nft/request")
    async def create_nft_request(request: Request):
        body = await request.json()
        u = resolve_verified_user(request, body)
        req_type = str(body.get("req_type", "withdraw"))
        if req_type != "withdraw":
            raise HTTPException(status_code=400, detail="NFT kiritish @axisra orqali avtomatik amalga oshiriladi.")
        nft_uid = str(body.get("nft_uid", "")).strip()[:64]
        nft_id = str(body.get("nft_id", "")).strip()[:64]
        nft_name = str(body.get("nft_name", "NFT Gift")).strip()[:80]
        price_ton = max(0.0, float(body.get("price_ton", 0.0)))
        now = int(time.time())

        def _insert():
            conn = get_db()
            try:
                conn.execute("BEGIN IMMEDIATE")
                cur = conn.cursor()
                if nft_uid:
                    cur.execute("UPDATE user_nfts SET status = 'withdrawing' WHERE uid = ? AND tg_id = ? AND status = 'owned'", (nft_uid, u["tg_id"]))
                cur.execute("""
                INSERT INTO nft_requests (req_type, tg_id, username, nft_uid, nft_id, nft_name, icon, price_ton, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, '', ?, 'pending', ?)
                """, (req_type, u["tg_id"], u["username"], nft_uid, nft_id, nft_name, price_ton, now))
                req_id = cur.lastrowid
                conn.execute("COMMIT")
                return req_id
            finally:
                conn.close()

        req_id = await asyncio.to_thread(_insert)
        return {"ok": True, "request_id": req_id}


    @application.post("/api/admin/user/balance")
    async def admin_user_balance(request: Request):
        require_admin_token(request)
        body = await request.json()
        target_id = int(body.get("tg_id", 0))
        asset_type = str(body.get("asset_type", "ton")).strip().lower()
        amount = float(body.get("amount", 0))
        if target_id <= 0 or amount == 0:
            raise HTTPException(status_code=400, detail="Noto'g'ri ID yoki miqdor.")

        def _upd():
            conn = get_db()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("SELECT tg_id FROM users WHERE tg_id = ?", (target_id,)).fetchone()
                if not row:
                    conn.execute("INSERT INTO users (tg_id, username, first_name, balance, tickets, created_at) VALUES (?, '', ?, 0.0, 0, ?)",
                                 (target_id, f"User {target_id}", int(time.time())))
                if asset_type == "ton":
                    conn.execute("UPDATE users SET balance = MAX(0, ROUND(balance + ?, 4)) WHERE tg_id = ?", (amount, target_id))
                else:
                    conn.execute("UPDATE users SET tickets = MAX(0, tickets + ?) WHERE tg_id = ?", (int(round(amount)), target_id))
                updated = dict(conn.execute("SELECT tg_id, balance, tickets FROM users WHERE tg_id = ?", (target_id,)).fetchone())
                conn.execute("COMMIT")
                return updated
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

        updated = await asyncio.to_thread(_upd)
        return {"ok": True, "user": updated}

    @application.post("/api/admin/user/grant-nft")
    async def admin_grant_nft(request: Request):
        require_admin_token(request)
        body = await request.json()
        target_id = int(body.get("tg_id", 0))
        nft_id = str(body.get("nft_id", "")).strip()
        if target_id <= 0 or not nft_id:
            raise HTTPException(status_code=400, detail="Foydalanuvchi ID va NFT tanlanishi shart.")

        def _grant():
            conn = get_db()
            try:
                conn.execute("BEGIN IMMEDIATE")
                cat = conn.execute("SELECT * FROM nft_catalog WHERE id = ?", (nft_id,)).fetchone()
                if not cat:
                    conn.execute("ROLLBACK")
                    return None
                u = conn.execute("SELECT tg_id FROM users WHERE tg_id = ?", (target_id,)).fetchone()
                if not u:
                    conn.execute("INSERT INTO users (tg_id, username, first_name, balance, tickets, created_at) VALUES (?, '', ?, 0.0, 0, ?)",
                                 (target_id, f"User {target_id}", int(time.time())))
                uid = f"nft_{int(time.time()*1000)}_{random.randint(100,999)}"
                conn.execute("""
                INSERT INTO user_nfts (uid, tg_id, nft_id, name, price_ton, rarity, icon, lottie_url, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, '', ?, 'owned', ?)
                """, (uid, target_id, cat["id"], cat["name"], float(cat["price_ton"]), cat["rarity"], cat["lottie_url"], int(time.time())))
                conn.execute("COMMIT")
                return {"uid": uid, "id": cat["id"], "name": cat["name"], "priceTon": float(cat["price_ton"]), "rarity": cat["rarity"], "lottieUrl": cat["lottie_url"], "status": "owned"}
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

        granted = await asyncio.to_thread(_grant)
        if not granted:
            raise HTTPException(status_code=404, detail="Katalogda bunday NFT topilmadi.")
        return {"ok": True, "nft": granted}

    @application.post("/api/admin/user/ban")
    async def admin_toggle_ban_api(request: Request):
        require_admin_token(request)
        body = await request.json()
        target_id = int(body.get("tg_id", 0))
        if target_id <= 0 or target_id == ADMIN_TG_ID:
            raise HTTPException(status_code=400, detail="Noto'g'ri ID.")

        def _ban():
            conn = get_db()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("SELECT is_banned FROM users WHERE tg_id = ?", (target_id,)).fetchone()
                if not row:
                    conn.execute("ROLLBACK")
                    return None
                new_val = 0 if int(row["is_banned"]) else 1
                conn.execute("UPDATE users SET is_banned = ? WHERE tg_id = ?", (new_val, target_id))
                conn.execute("COMMIT")
                return bool(new_val)
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

        res = await asyncio.to_thread(_ban)
        if res is None:
            raise HTTPException(status_code=404, detail="Foydalanuvchi topilmadi.")
        return {"ok": True, "is_banned": res}

    @application.post("/api/admin/promo/create")
    async def admin_create_promo_api(request: Request):
        require_admin_token(request)
        body = await request.json()
        code = str(body.get("code", "")).strip().upper()
        reward_type = str(body.get("type", "ton")).strip().lower()
        amount = float(body.get("amount", 1.0))
        max_uses = max(1, int(body.get("max_uses", 50)))
        if not code or amount <= 0 or reward_type not in ("ton", "ticket"):
            raise HTTPException(status_code=400, detail="Promokod ma'lumotlari noto'g'ri.")

        def _create():
            conn = get_db()
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("""
                INSERT OR REPLACE INTO promos (code, reward_type, amount, max_uses, used_count, expires_ts, claimed_by_json)
                VALUES (?, ?, ?, ?, 0, 0, '[]')
                """, (code, reward_type, amount, max_uses))
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

        await asyncio.to_thread(_create)
        return {"ok": True, "code": code, "type": reward_type, "amount": amount, "max_uses": max_uses}

    @application.post("/api/promo/redeem")
    async def redeem_promo_api(request: Request):
        body = await request.json()
        u = resolve_verified_user(request, body)
        code = str(body.get("code", "")).strip().upper()
        if not code:
            raise HTTPException(status_code=400, detail="Promokodni kiriting.")

        def _redeem():
            conn = get_db()
            try:
                conn.execute("BEGIN IMMEDIATE")
                p = conn.execute("SELECT * FROM promos WHERE UPPER(code) = ?", (code,)).fetchone()
                if not p:
                    conn.execute("ROLLBACK")
                    return {"ok": False, "detail": "Bunday promokod topilmadi yoki muddati tugagan!"}
                if int(p["used_count"]) >= int(p["max_uses"]):
                    conn.execute("ROLLBACK")
                    return {"ok": False, "detail": "Ushbu promokod limiti tugagan!"}
                claimed = json.loads(p["claimed_by_json"] or "[]")
                if u["tg_id"] in claimed:
                    conn.execute("ROLLBACK")
                    return {"ok": False, "detail": "Siz bu promokodni allaqachon faollashtirgansiz!"}

                claimed.append(u["tg_id"])
                conn.execute(
                    "UPDATE promos SET used_count = used_count + 1, claimed_by_json = ? WHERE code = ?",
                    (json.dumps(claimed), p["code"]),
                )
                r_type = p["reward_type"]
                amt = float(p["amount"])
                if r_type == "ton":
                    conn.execute("UPDATE users SET balance = ROUND(balance + ?, 4) WHERE tg_id = ?", (amt, u["tg_id"]))
                else:
                    conn.execute("UPDATE users SET tickets = tickets + ? WHERE tg_id = ?", (int(round(amt)), u["tg_id"]))
                usr = dict(conn.execute("SELECT balance, tickets FROM users WHERE tg_id = ?", (u["tg_id"],)).fetchone())
                conn.execute("COMMIT")
                return {"ok": True, "type": r_type, "amount": amt, "balance": usr["balance"], "tickets": usr["tickets"]}
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

        res = await asyncio.to_thread(_redeem)
        if not res.get("ok"):
            raise HTTPException(status_code=400, detail=res.get("detail", "Xatolik"))
        return res

    @application.post("/api/live/push")
    async def push_live_event(request: Request):
        body = await request.json()
        u = resolve_verified_user(request, body)
        game = str(body.get("game", "GAME")).strip()[:24]
        amount_ton = round(max(0.0, float(body.get("amount_ton", 0.0))), 4)
        detail = str(body.get("detail", "")).strip()[:48]
        best_mult = round(max(0.0, float(body.get("best_mult", 0.0))), 2)
        new_bal = body.get("balance")

        def _push():
            conn = get_db()
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("""
                INSERT INTO live_feed (game, tg_id, player_name, photo_url, amount_ton, detail, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """, (game, u["tg_id"], u["first_name"] or u["username"] or "Player", u["photo_url"], amount_ton, detail, int(time.time())))
                if best_mult > 0:
                    conn.execute("UPDATE users SET best_mult = MAX(best_mult, ?), best_win = MAX(best_win, ?) WHERE tg_id = ?", (best_mult, amount_ton, u["tg_id"]))
                if new_bal is not None:
                    conn.execute("UPDATE users SET balance = MAX(0, ROUND(?, 4)) WHERE tg_id = ?", (float(new_bal), u["tg_id"]))

                conn.execute("DELETE FROM live_feed WHERE id NOT IN (SELECT id FROM live_feed ORDER BY id DESC LIMIT 100)")
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

        await asyncio.to_thread(_push)
        return {"ok": True}

    @application.get("/api/live/state")
    async def get_live_state():
        def _fetch():
            conn = get_db()
            try:
                feed = [dict(r) for r in conn.execute("SELECT game, player_name, photo_url, amount_ton, detail, created_at FROM live_feed ORDER BY id DESC LIMIT 20").fetchall()]
                leaders = [dict(r) for r in conn.execute("""
                    SELECT u.tg_id, u.first_name, u.username, u.photo_url, u.balance,
                           u.best_mult, u.best_win,
                           COUNT(n.uid) as nft_count,
                           COALESCE(SUM(n.price_ton), 0) as nft_value_ton
                    FROM users u
                    LEFT JOIN user_nfts n ON n.tg_id = u.tg_id AND n.status = 'owned'
                    WHERE u.is_banned = 0
                    GROUP BY u.tg_id
                    ORDER BY (u.balance + COALESCE(SUM(n.price_ton), 0)) DESC
                    LIMIT 25
                """).fetchall()]
                return feed, leaders
            finally:
                conn.close()

        feed, leaders = await asyncio.to_thread(_fetch)
        return {"ok": True, "feed": feed, "leaderboard": leaders}


    @application.post("/api/state/commit")
    async def commit_state_endpoint(request: Request):
        body = await request.json()
        u = resolve_verified_user(request, body)
        res = await asyncio.to_thread(
            commit_user_game_state,
            tg_id=u["tg_id"],
            balance_delta=body.get("balance_delta"),
            absolute_balance=body.get("absolute_balance"),
            best_mult=float(body.get("best_mult", 0.0) or 0.0),
            best_win=float(body.get("best_win", 0.0) or 0.0),
            add_nfts=body.get("add_nfts"),
            remove_nft_uids=body.get("remove_nft_uids"),
            game_key=body.get("game_key"),
            increment_seq=bool(body.get("increment_seq", False)),
            history_item=body.get("history_item"),
        )
        if not res.get("ok"):
            raise HTTPException(status_code=400, detail=res.get("error", "Saqlashda xatolik"))
        return res

    @application.get("/api/pvp/state")
    async def get_pvp_live_state():
        return await asyncio.to_thread(pvp_get_or_advance_state)

    @application.post("/api/pvp/bet")
    async def post_pvp_bet(request: Request):
        body = await request.json()
        u = resolve_verified_user(request, body)
        res = await asyncio.to_thread(
            pvp_place_bet_atomic,
            u,
            float(body.get("bet_ton", 0.0) or 0.0),
            str(body.get("nft_uid", "") or "").strip(),
        )
        if not res.get("ok"):
            raise HTTPException(status_code=400, detail=res.get("error", "Stavka qabul qilinmadi"))
        realtime_cache["pvp"] = res.get("pvp")
        realtime_cache["pvp_ts"] = time.time()
        realtime_cache["meta_ts"] = 0.0
        return res


    import math as _math
    import random as _rand

    realtime_cache = {
        "pvp": None,
        "pvp_ts": 0.0,
        "feed": [],
        "leaderboard": [],
        "contests": [],
        "meta_ts": 0.0,
    }

    crash_live = {
        "phase": "betting",
        "round_seq": 1,
        "phase_start_ts": time.time(),
        "current_x": 1.00,
        "target_x": 2.15,
        "players": [],
        "recent": [],
        "top_24h_x": 1.00,
        "bank_strategy_triggered": False,
    }

    def _compute_crash_target(players_list: list) -> float:
        total_bank = sum(float(p.get("amount", 0)) for p in players_list)
        r = _rand.random()
        if total_bank >= 20.0:
            if r < 0.65:
                return round(1.04 + _rand.random() * 0.72, 2)
            elif r < 0.90:
                return round(1.76 + _rand.random() * 1.4, 2)
            return round(3.2 + _rand.random() * 4.5, 2)
        if r < 0.50:
            return round(1.05 + _rand.random() * 0.80, 2)
        elif r < 0.80:
            return round(1.86 + _rand.random() * 1.65, 2)
        elif r < 0.95:
            return round(3.51 + _rand.random() * 6.0, 2)
        return round(9.5 + _rand.random() * 25.0, 2)

    def _credit_crash_win_db(tg_id: int, player_name: str, photo_url: str, win_ton: float, cash_x: float) -> float:
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "UPDATE users SET balance = ROUND(balance + ?, 4), best_mult = MAX(best_mult, ?), best_win = MAX(best_win, ?) WHERE tg_id = ?",
                (win_ton, cash_x, win_ton, tg_id),
            )
            conn.execute(
                "INSERT INTO live_feed (game, tg_id, player_name, photo_url, amount_ton, detail, created_at) VALUES ('Raketka', ?, ?, ?, ?, ?, ?)",
                (tg_id, player_name, photo_url, win_ton, f"{cash_x:.2f}x", int(time.time())),
            )
            new_bal = float(conn.execute("SELECT balance FROM users WHERE tg_id = ?", (tg_id,)).fetchone()["balance"])
            conn.execute("COMMIT")
            return new_bal
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def _advance_crash_live_sync():
        now = time.time()
        elapsed = max(0.0, now - crash_live["phase_start_ts"])

        if crash_live["phase"] == "betting":
            if elapsed >= 5.0:
                crash_live["phase"] = "flying"
                crash_live["phase_start_ts"] = now
                crash_live["current_x"] = 1.00
                crash_live["target_x"] = _compute_crash_target(crash_live["players"])
                crash_live["bank_strategy_triggered"] = False
        elif crash_live["phase"] == "flying":
            cur_x = round(_math.exp(0.06 * elapsed), 2)
            crash_live["current_x"] = max(1.00, cur_x)


            for p in crash_live["players"]:
                if not p["cashed_out"] and p.get("auto_x") and crash_live["current_x"] >= float(p["auto_x"]):
                    cx = float(p["auto_x"])
                    win_ton = round(float(p["amount"]) * cx, 4)
                    p["cashed_out"] = True
                    p["cash_x"] = cx
                    p["win_ton"] = win_ton
                    try:
                        _credit_crash_win_db(int(p["tg_id"]), p["name"], p["photo"], win_ton, cx)
                        realtime_cache["meta_ts"] = 0.0
                    except Exception:
                        pass


            if not crash_live["bank_strategy_triggered"] and crash_live["players"]:
                init_bank = sum(float(p["amount"]) for p in crash_live["players"])
                rem_players = [p for p in crash_live["players"] if not p["cashed_out"]]
                rem_bank = sum(float(p["amount"]) for p in rem_players)
                if init_bank > 0 and (rem_bank / init_bank) <= 0.30:
                    crash_live["bank_strategy_triggered"] = True
                    has_big = any(float(p["amount"]) >= 2.0 for p in rem_players)
                    if has_big:
                        crash_live["target_x"] = min(crash_live["target_x"], round(crash_live["current_x"] + 0.08, 2))
                    else:
                        crash_live["target_x"] = max(crash_live["target_x"], round(crash_live["current_x"] + 2.5, 2))

            if crash_live["current_x"] >= crash_live["target_x"]:
                crash_live["current_x"] = crash_live["target_x"]
                crash_live["phase"] = "crashed"
                crash_live["phase_start_ts"] = now
                crash_live["recent"].insert(0, crash_live["current_x"])
                crash_live["recent"] = crash_live["recent"][:15]
                if crash_live["current_x"] > crash_live["top_24h_x"]:
                    crash_live["top_24h_x"] = crash_live["current_x"]

                try:
                    conn = get_db()
                    try:
                        conn.execute("BEGIN IMMEDIATE")
                        cur = conn.cursor()
                        seq_row = cur.execute("SELECT seq FROM global_sequences WHERE game_key = 'crash'").fetchone()
                        c_seq = int(seq_row["seq"]) if seq_row else crash_live["round_seq"]
                        code = f"#{c_seq:04d}"
                        cur.execute("UPDATE global_sequences SET seq = seq + 1 WHERE game_key = 'crash'")
                        for p in crash_live["players"]:
                            h_item = {
                                "code": code,
                                "bet": p["amount"],
                                "mult": p["cash_x"] if p["cashed_out"] else crash_live["current_x"],
                                "win": p["win_ton"] if p["cashed_out"] else 0.0,
                                "won": bool(p["cashed_out"]),
                                "ts": int(now * 1000),
                            }
                            cur.execute(
                                "INSERT INTO game_histories (game_key, tg_id, round_code, payload_json, created_at) VALUES ('crash', ?, ?, ?, ?)",
                                (int(p["tg_id"]), code, json.dumps(h_item, ensure_ascii=False), int(now)),
                            )
                        conn.execute("COMMIT")
                        crash_live["round_seq"] = c_seq + 1
                    finally:
                        conn.close()
                except Exception:
                    crash_live["round_seq"] += 1
        elif crash_live["phase"] == "crashed":
            if elapsed >= 3.0:
                crash_live["phase"] = "betting"
                crash_live["phase_start_ts"] = now
                crash_live["current_x"] = 1.00
                crash_live["players"] = []

    def _get_crash_public_view() -> Dict[str, Any]:
        _advance_crash_live_sync()
        now = time.time()
        betting_left = max(0.0, round(5.0 - (now - crash_live["phase_start_ts"]), 1)) if crash_live["phase"] == "betting" else 0.0
        elapsed = max(0.0, round(now - crash_live["phase_start_ts"], 3))
        return {
            "phase": crash_live["phase"],
            "round_seq": crash_live["round_seq"],
            "elapsed": elapsed,
            "betting_left": betting_left,
            "current_x": crash_live["current_x"],
            "players": crash_live["players"],
            "recent": crash_live["recent"],
            "top_24h_x": crash_live["top_24h_x"],
        }

    def _refresh_meta_cache_sync():
        conn = get_db()
        try:
            feed = [dict(r) for r in conn.execute("SELECT game, player_name, photo_url, amount_ton, detail, created_at FROM live_feed ORDER BY id DESC LIMIT 18").fetchall()]
            leaders = [dict(r) for r in conn.execute("""
                SELECT u.tg_id, u.first_name, u.username, u.photo_url, u.balance,
                       u.best_mult, u.best_win,
                       COUNT(n.uid) as nft_count,
                       COALESCE(SUM(n.price_ton), 0) as nft_value_ton
                FROM users u
                LEFT JOIN user_nfts n ON n.tg_id = u.tg_id AND n.status = 'owned'
                WHERE u.is_banned = 0
                GROUP BY u.tg_id
                ORDER BY (u.balance + COALESCE(SUM(n.price_ton), 0)) DESC
                LIMIT 25
            """).fetchall()]
        finally:
            conn.close()
        contests = list_and_advance_contests()
        realtime_cache["feed"] = feed
        realtime_cache["leaderboard"] = leaders
        realtime_cache["contests"] = contests
        realtime_cache["meta_ts"] = time.time()

    @application.get("/api/realtime")
    async def get_unified_realtime():
        now = time.time()
        crash_view = _get_crash_public_view()
        pvp_cached = realtime_cache["pvp"]
        pvp_active = bool(pvp_cached and (pvp_cached.get("participants") or pvp_cached.get("phase") != "waiting"))
        pvp_interval = 0.8 if pvp_active else 6.0
        if pvp_cached is None or (now - realtime_cache["pvp_ts"]) >= pvp_interval:
            realtime_cache["pvp"] = await asyncio.to_thread(pvp_get_or_advance_state)
            realtime_cache["pvp_ts"] = now
        if (now - realtime_cache["meta_ts"]) >= 2.5:
            await asyncio.to_thread(_refresh_meta_cache_sync)
        return {
            "ok": True,
            "server_now": now,
            "crash": crash_view,
            "pvp": realtime_cache["pvp"],
            "feed": realtime_cache["feed"],
            "leaderboard": realtime_cache["leaderboard"],
            "contests": realtime_cache["contests"],
        }

    @application.post("/api/crash/bet")
    async def post_crash_bet(request: Request):
        body = await request.json()
        u = resolve_verified_user(request, body)
        _advance_crash_live_sync()
        if crash_live["phase"] != "betting":
            raise HTTPException(status_code=400, detail="Stavka faqat 5 soniyalik taymer paytida qabul qilinadi.")
        tg_id = int(u["tg_id"])
        if any(int(p["tg_id"]) == tg_id for p in crash_live["players"]):
            raise HTTPException(status_code=400, detail="Siz bu raundga allaqachon stavka qilgansiz.")
        bet_round_seq = crash_live["round_seq"]
        try:
            bet_ton = round(float(body.get("bet_ton", 0.0) or 0.0), 4)
            if not _math.isfinite(bet_ton) or bet_ton < 0:
                raise ValueError("invalid")
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="Stavka miqdori noto'g'ri.")
        nft_uid = str(body.get("nft_uid", "") or "").strip()
        auto_x_raw = body.get("auto_x")
        auto_x = None
        if auto_x_raw not in (None, "", 0, "0"):
            try:
                _ax = float(auto_x_raw)
                if _math.isfinite(_ax) and _ax >= 1.05:
                    auto_x = round(_ax, 2)
            except (TypeError, ValueError):
                auto_x = None

        def _deduct():
            conn = get_db()
            try:
                conn.execute("BEGIN IMMEDIATE")
                cur = conn.cursor()
                row = cur.execute("SELECT balance, is_banned FROM users WHERE tg_id = ?", (tg_id,)).fetchone()
                if not row or row["is_banned"]:
                    conn.execute("ROLLBACK")
                    return {"ok": False, "error": "Foydalanuvchi topilmadi."}
                amt = bet_ton
                if nft_uid:
                    nr = cur.execute("SELECT price_ton FROM user_nfts WHERE uid = ? AND tg_id = ? AND status = 'owned'", (nft_uid, tg_id)).fetchone()
                    if not nr:
                        conn.execute("ROLLBACK")
                        return {"ok": False, "error": "NFT topilmadi."}
                    amt = round(float(nr["price_ton"]), 4)
                    cur.execute("UPDATE user_nfts SET status = 'used' WHERE uid = ? AND tg_id = ?", (nft_uid, tg_id))
                else:
                    if amt < 0.1:
                        conn.execute("ROLLBACK")
                        return {"ok": False, "error": "Minimal stavka 0.1 TON (Gram)."}
                    if float(row["balance"]) < amt:
                        conn.execute("ROLLBACK")
                        return {"ok": False, "error": "Balans yetarli emas."}
                    cur.execute("UPDATE users SET balance = ROUND(balance - ?, 4) WHERE tg_id = ?", (amt, tg_id))
                new_bal = float(cur.execute("SELECT balance FROM users WHERE tg_id = ?", (tg_id,)).fetchone()["balance"])
                conn.execute("COMMIT")
                return {"ok": True, "amount": amt, "balance": new_bal}
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

        res = await asyncio.to_thread(_deduct)
        if not res["ok"]:
            raise HTTPException(status_code=400, detail=res["error"])


        _advance_crash_live_sync()
        if crash_live["phase"] != "betting" or crash_live["round_seq"] != bet_round_seq:
            def _refund():
                conn = get_db()
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    if nft_uid:
                        conn.execute("UPDATE user_nfts SET status = 'owned' WHERE uid = ? AND tg_id = ?", (nft_uid, tg_id))
                    else:
                        conn.execute("UPDATE users SET balance = ROUND(balance + ?, 4) WHERE tg_id = ?", (res["amount"], tg_id))
                    conn.execute("COMMIT")
                except Exception:
                    conn.execute("ROLLBACK")
                finally:
                    conn.close()
            await asyncio.to_thread(_refund)
            raise HTTPException(status_code=400, detail="Raund allaqachon boshlandi, mablag' qaytarildi.")

        crash_live["players"].append({
            "tg_id": tg_id,
            "name": u.get("first_name") or u.get("username") or "Player",
            "photo": u.get("photo_url") or "",
            "amount": res["amount"],
            "auto_x": auto_x,
            "cashed_out": False,
            "cash_x": 0.0,
            "win_ton": 0.0,
        })
        return {"ok": True, "balance": res["balance"], "crash": _get_crash_public_view()}

    @application.post("/api/crash/cashout")
    async def post_crash_cashout(request: Request):
        body = await request.json()
        u = resolve_verified_user(request, body)
        _advance_crash_live_sync()
        if crash_live["phase"] != "flying":
            raise HTTPException(status_code=400, detail="Raketa hozir parvozda emas.")
        tg_id = int(u["tg_id"])
        p = next((x for x in crash_live["players"] if int(x["tg_id"]) == tg_id and not x["cashed_out"]), None)
        if not p:
            raise HTTPException(status_code=400, detail="Faol stavkangiz topilmadi.")
        cx = crash_live["current_x"]
        win_ton = round(float(p["amount"]) * cx, 4)
        p["cashed_out"] = True
        p["cash_x"] = cx
        p["win_ton"] = win_ton
        new_bal = await asyncio.to_thread(_credit_crash_win_db, tg_id, p["name"], p["photo"], win_ton, cx)
        realtime_cache["meta_ts"] = 0.0
        return {"ok": True, "balance": new_bal, "cash_x": cx, "win_ton": win_ton, "crash": _get_crash_public_view()}

    @application.post("/api/contests/bet")
    async def post_contest_bet(request: Request):
        body = await request.json()
        u = resolve_verified_user(request, body)
        cid = int(body.get("contest_id", 0))
        cnt = int(body.get("count", 0))
        res = await asyncio.to_thread(bet_contest_tickets_db, u["tg_id"], u["first_name"] or u["username"] or "Player", cid, cnt)
        if not res["ok"]:
            raise HTTPException(status_code=400, detail=res["error"])
        realtime_cache["meta_ts"] = 0.0
        return res

    @application.post("/api/admin/contest/create")
    async def admin_contest_create(request: Request):
        require_admin_token(request)
        body = await request.json()
        res = await asyncio.to_thread(
            create_contest_db,
            str(body.get("title", "AXISRA Konkurs")).strip(),
            str(body.get("description", "")).strip(),
            float(body.get("prize_ton", 10.0) or 10.0),
            int(body.get("winners_count", 3) or 3),
            int(body.get("duration_minutes", 60) or 60),
        )
        realtime_cache["meta_ts"] = 0.0
        return res

    @application.post("/api/admin/reset-all")
    async def admin_reset_all(request: Request):
        require_admin_token(request)
        res = await asyncio.to_thread(reset_all_user_facing_data_db)
        crash_live["round_seq"] = 1
        crash_live["players"] = []
        crash_live["recent"] = []
        crash_live["top_24h_x"] = 1.00
        realtime_cache["pvp"] = None
        realtime_cache["meta_ts"] = 0.0
        return res

    return application


app = create_app()

if __name__ == "__main__":
    init_db()
    print(f"🌐 [{BOT_NAME} BACKEND] Xavfsiz Mini-App & API Server ishga tushdi: http://0.0.0.0:{PORT}")
    uvicorn.run(app, host="0.0.0.0", port=PORT, reload=False, limit_concurrency=500, backlog=2048)
