"""安全工具：JWT、密码哈希（bcrypt）、API Key 加密（Fernet）。

注意：
    - 不使用 passlib 1.7.4（与 bcrypt 4.x 不兼容，读取 __about__ 会崩）
    - SECRET_KEY 无论是标准 Fernet key 还是任意字符串都能派生出合法密钥
"""

from __future__ import annotations

import base64
import hashlib
from datetime import UTC, datetime, timedelta
from functools import lru_cache

import bcrypt
from cryptography.fernet import Fernet, InvalidToken
from jose import JWTError, jwt

from app.config import settings


class InvalidTokenError(ValueError):
    """Token 无效或已过期。"""


@lru_cache(maxsize=1)
def _fernet() -> Fernet:
    """从 SECRET_KEY 派生 Fernet 实例（兼容任意长度密钥）。"""
    raw = settings.SECRET_KEY.encode("utf-8")
    try:
        return Fernet(raw)
    except ValueError:
        digest = hashlib.sha256(raw).digest()
        return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_secret(plain: str) -> str:
    """加密 API Key，入库只存密文。"""
    return _fernet().encrypt(plain.encode("utf-8")).decode("ascii")


def decrypt_secret(cipher: str) -> str:
    """解密 API Key；密文损坏时抛出 InvalidTokenError。"""
    try:
        return _fernet().decrypt(cipher.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        msg = "API Key 密文无效或被篡改"
        raise InvalidTokenError(msg) from exc


def hash_password(plain: str) -> str:
    """bcrypt 哈希密码。"""
    return bcrypt.hashpw(plain.encode("utf-8"), bcrypt.gensalt()).decode("ascii")


def verify_password(plain: str, hashed: str) -> bool:
    """校验密码，哈希串非法时返回 False 而不是抛异常。"""
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("ascii"))
    except ValueError:
        return False


def create_access_token(subject: str, expires_delta: timedelta | None = None) -> str:
    """签发 JWT。"""
    lifetime = expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    expire = datetime.now(UTC) + lifetime
    return jwt.encode(
        {"sub": subject, "exp": expire},
        settings.SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM,
    )


def decode_access_token(token: str) -> str:
    """校验 JWT 并返回 subject；失败抛 InvalidTokenError。"""
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
    except JWTError as exc:
        msg = "Token 无效或已过期"
        raise InvalidTokenError(msg) from exc
    subject = payload.get("sub")
    if not subject:
        msg = "Token 缺少 subject"
        raise InvalidTokenError(msg)
    return str(subject)
