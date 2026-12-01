"""HMAC ký/xác thực link hành động trong email (EPIC 14).

Web không auth nên token chính là auth: payload chứa user_id + reminder_id
(đổi id lời nhắc khác → sai chữ ký → 400 — chống IDOR), hạn 90 ngày.

Secret: MAIL_TOKEN_SECRET → API_KEY → file `.mail_secret` (tự sinh, chmod 600, đã gitignore).
"""

import base64
import hashlib
import hmac
import logging
import os
import time
from pathlib import Path

from app.core.config import settings

logger = logging.getLogger(__name__)

TOKEN_TTL_SECONDS = 90 * 24 * 3600      # link sống 90 ngày
ACTIONS = {"done", "cancel", "disable"}  # done=đánh dấu xong, cancel=xóa nhắc, disable=tắt email
_SECRET_FILE = Path(__file__).resolve().parents[2] / ".mail_secret"


def _secret() -> str:
    if settings.mail_token_secret:
        return settings.mail_token_secret
    if settings.api_key:
        return settings.api_key
    # Sinh 1 lần rồi lưu — link trong email cũ vẫn chạy sau khi restart server
    if not _SECRET_FILE.exists():
        _SECRET_FILE.write_text(os.urandom(32).hex(), encoding="utf-8")
        try:
            _SECRET_FILE.chmod(0o600)
        except OSError:
            pass
    return _SECRET_FILE.read_text(encoding="utf-8").strip()


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64url(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sign(action: str, user_id: int, reminder_id: int = 0) -> str:
    if action not in ACTIONS:
        raise ValueError(f"Action không hợp lệ: {action!r}")
    payload = f"{action}|{user_id}|{reminder_id}|{int(time.time()) + TOKEN_TTL_SECONDS}"
    sig = hmac.new(_secret().encode(), payload.encode(), hashlib.sha256).digest()
    return f"{_b64url(payload.encode())}.{_b64url(sig)}"


def verify(token: str) -> tuple[str, int, int] | None:
    """Trả (action, user_id, reminder_id) nếu hợp lệ + còn hạn; ngược lại None."""
    try:
        payload_b64, sig_b64 = token.split(".")
        payload = _unb64url(payload_b64)
        sig = _unb64url(sig_b64)
        expected = hmac.new(_secret().encode(), payload, hashlib.sha256).digest()
        if not hmac.compare_digest(sig, expected):   # constant-time
            return None
        action, user_id, reminder_id, exp = payload.decode().split("|")
        if action not in ACTIONS or int(exp) < time.time():
            return None
        return action, int(user_id), int(reminder_id)
    except Exception:
        return None


def build_links(user_id: int, reminder_id: int) -> dict[str, str] | None:
    """Nút trong email — thiếu APP_BASE_URL → None (email không kèm nút)."""
    base = settings.app_base_url.rstrip("/")
    if not base:
        return None
    return {
        "open": f"{base}/",
        "done": f"{base}/mail/act?token={sign('done', user_id, reminder_id)}",
        "cancel": f"{base}/mail/act?token={sign('cancel', user_id, reminder_id)}",
        "disable": f"{base}/mail/act?token={sign('disable', user_id, 0)}",
    }
