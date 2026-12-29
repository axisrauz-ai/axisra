import hmac
import json
import time
import hashlib
import threading
from collections import defaultdict, deque
from typing import Optional, Dict, Any, Tuple
from urllib.parse import parse_qsl
from config import ADMIN_TG_ID, ADMIN_PASSWORD, SECRET_KEY


def verify_telegram_init_data(init_data: str, bot_token: str, max_age_sec: int = 86400) -> Optional[Dict[str, Any]]:
    if not init_data or not bot_token or ":" not in bot_token:
        return None
    try:
        pairs = dict(parse_qsl(init_data, keep_blank_values=True))
        received_hash = pairs.pop("hash", "")
        if not received_hash:
            return None

        auth_date = int(pairs.get("auth_date", "0") or "0")
        if auth_date <= 0 or (int(time.time()) - auth_date) > max_age_sec:
            return None

        data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
        secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
        computed_hash = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()

        if not hmac.compare_digest(computed_hash, received_hash):
            return None

        user_raw = pairs.get("user")
        if not user_raw:
            return None
        user_obj = json.loads(user_raw)
        if not isinstance(user_obj, dict) or not user_obj.get("id"):
            return None
        return user_obj
    except Exception:
        return None


def verify_admin_password(provided_password: str) -> bool:
    if not provided_password or not ADMIN_PASSWORD:
        return False
    h1 = hashlib.sha256(provided_password.encode("utf-8")).digest()
    h2 = hashlib.sha256(ADMIN_PASSWORD.encode("utf-8")).digest()
    return hmac.compare_digest(h1, h2)


def create_admin_token(tg_id: int, ttl_sec: int = 7200) -> str:
    exp = int(time.time()) + ttl_sec
    payload = f"{int(tg_id)}:{exp}"
    sig = hmac.new(SECRET_KEY.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}:{sig}"


def verify_admin_token(token: str) -> bool:
    if not token or token.count(":") != 2:
        return False
    try:
        tg_str, exp_str, sig = token.split(":", 2)
        tg_id = int(tg_str)
        exp = int(exp_str)
        if tg_id != ADMIN_TG_ID:
            return False
        if int(time.time()) > exp:
            return False
        payload = f"{tg_id}:{exp}"
        expected_sig = hmac.new(SECRET_KEY.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
        return hmac.compare_digest(sig, expected_sig)
    except Exception:
        return False


class SlidingWindowRateLimiter:
    def __init__(self, max_requests: int = 90, window_sec: int = 60):
        self.max_requests = max_requests
        self.window_sec = window_sec
        self._hits: Dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        cutoff = now - self.window_sec
        with self._lock:
            q = self._hits[key]
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= self.max_requests:
                return False
            q.append(now)

            if len(self._hits) > 10000:
                stale_keys = [k for k, v in self._hits.items() if not v or v[-1] < cutoff]
                for k in stale_keys[:2000]:
                    self._hits.pop(k, None)
            return True


class AdminBruteForceGuard:
    def __init__(self, max_fails: int = 5, lock_sec: int = 900):
        self.max_fails = max_fails
        self.lock_sec = lock_sec
        self._fails: Dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def is_locked(self, ip: str) -> Tuple[bool, int]:
        now = time.time()
        cutoff = now - self.lock_sec
        with self._lock:
            q = self._fails[ip]
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= self.max_fails:
                rem = int(self.lock_sec - (now - q[0]))
                return True, max(1, rem)
            return False, 0

    def record_fail(self, ip: str) -> None:
        with self._lock:
            self._fails[ip].append(time.time())

    def reset(self, ip: str) -> None:
        with self._lock:
            self._fails.pop(ip, None)
