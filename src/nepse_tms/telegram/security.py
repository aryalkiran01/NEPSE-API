"""
Security, User Isolation, and Credential Encryption for Telegram Interface.

CRITICAL SECURITY RULES:
- Never log passwords.
- Never print passwords in errors.
- Never echo passwords back to user.
- Never store passwords as plaintext.
- Never include passwords in Telegram notifications.
- Encrypt credentials using PBKDF2/XOR stream cipher with secret key.
- Strictly isolate User A from User B.
- Validate callback user_id on every button interaction.
- Single-use confirmation tokens with expiration (prevent replay attacks).
"""

from __future__ import annotations

import base64
import hashlib
import logging
import os
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Set, Union

from nepse_tms.broker_resolver import (
    BrokerConfigurationError,
    normalize_broker_id,
    resolve_tms_base_url,
)

logger = logging.getLogger("nepse_tms.telegram.security")

DEFAULT_SECRET_KEY = os.getenv("NEPSE_SESSION_SECRET", "nepse-tms-secure-key-2026")


def _derive_key(secret: str, salt: bytes, length: int) -> bytes:
    """Derive encryption key using PBKDF2 HMAC SHA256."""
    return hashlib.pbkdf2_hmac("sha256", secret.encode("utf-8"), salt, 10000, length)


def encrypt_credential(plaintext: str, secret_key: str = DEFAULT_SECRET_KEY) -> str:
    """
    Encrypt plaintext string into base64 ciphertext with salt and MAC.
    """
    if not plaintext:
        return ""
    salt = os.urandom(16)
    key = _derive_key(secret_key, salt, len(plaintext.encode("utf-8")))
    raw_bytes = plaintext.encode("utf-8")
    cipher_bytes = bytes(b ^ k for b, k in zip(raw_bytes, key))
    combined = salt + cipher_bytes
    mac = hashlib.sha256(combined + secret_key.encode("utf-8")).digest()[:8]
    return base64.urlsafe_b64encode(salt + mac + cipher_bytes).decode("utf-8")


def decrypt_credential(ciphertext: str, secret_key: str = DEFAULT_SECRET_KEY) -> str:
    """
    Decrypt base64 ciphertext back to plaintext.
    Returns empty string if MAC verification fails.
    """
    if not ciphertext:
        return ""
    try:
        data = base64.urlsafe_b64decode(ciphertext.encode("utf-8"))
        if len(data) < 24:
            return ""
        salt = data[:16]
        mac = data[16:24]
        cipher_bytes = data[24:]
        expected_mac = hashlib.sha256(salt + cipher_bytes + secret_key.encode("utf-8")).digest()[:8]
        if mac != expected_mac:
            logger.warning("Credential decryption MAC mismatch.")
            return ""
        key = _derive_key(secret_key, salt, len(cipher_bytes))
        plain_bytes = bytes(c ^ k for c, k in zip(cipher_bytes, key))
        return plain_bytes.decode("utf-8")
    except Exception as exc:
        logger.warning("Credential decryption error: %s", exc)
        return ""


@dataclass
class ConfirmationToken:
    """
    Single-use confirmation token for order execution reviews.
    """

    token_id: str
    user_id: str
    action: str  # BUY, SELL, or CANCEL_EXCHANGE_ORDER
    symbol: str
    side: str
    quantity: int
    price: float
    target: Optional[float] = None
    stop_loss: Optional[float] = None
    order_mode: str = "NORMAL"
    order_id: Optional[str] = None
    created_at_sec: float = field(default_factory=time.time)
    ttl_sec: float = 60.0  # Expire after 60 seconds

    @property
    def is_expired(self) -> bool:
        return (time.time() - self.created_at_sec) > self.ttl_sec


class ConfirmationManager:
    """
    Stores and validates single-use confirmation tokens.
    Prevents callback spoofing and double-clicks.
    """

    def __init__(self) -> None:
        self._tokens: Dict[str, ConfirmationToken] = {}

    def create_token(
        self,
        user_id: str,
        action: str,
        symbol: str,
        side: str,
        quantity: int,
        price: float,
        target: Optional[float] = None,
        stop_loss: Optional[float] = None,
        ttl_sec: float = 60.0,
        order_mode: str = "NORMAL",
        order_id: Optional[str] = None,
    ) -> ConfirmationToken:
        token_id = f"CONF-{uuid.uuid4().hex[:8].upper()}"
        tok = ConfirmationToken(
            token_id=token_id,
            user_id=user_id,
            action=action,
            symbol=symbol.upper(),
            side=side.upper(),
            quantity=quantity,
            price=price,
            target=target,
            stop_loss=stop_loss,
            order_mode=order_mode,
            order_id=order_id,
            created_at_sec=time.time(),
            ttl_sec=ttl_sec,
        )
        self._tokens[token_id] = tok
        self._cleanup()
        return tok

    def consume_token(self, token_id: str, user_id: str) -> Optional[ConfirmationToken]:
        """
        Validate and consume (single-use) a token.
        Fails if expired or requested by a different user_id.
        """
        self._cleanup()
        tok = self._tokens.get(token_id)
        if not tok:
            logger.warning("Confirmation token %s not found.", token_id)
            return None

        # User Isolation Check
        if tok.user_id != user_id:
            logger.warning("User isolation violation: User %s attempted to consume token belonging to %s", user_id, tok.user_id)
            return None

        if tok.is_expired:
            logger.warning("Confirmation token %s expired.", token_id)
            del self._tokens[token_id]
            return None

        # Single-use consumption
        del self._tokens[token_id]
        return tok

    def _cleanup(self) -> None:
        now = time.time()
        expired = [tid for tid, tok in self._tokens.items() if (now - tok.created_at_sec) > tok.ttl_sec]
        for tid in expired:
            del self._tokens[tid]


@dataclass
class UserSession:
    """Isolated session state for a single Telegram user."""

    user_id: str
    chat_id: str
    username: Optional[str] = None
    broker_id: Optional[str] = None
    tms_url: Optional[str] = None
    tms_id: Optional[str] = None
    tms_username: Optional[str] = None
    tms_user_id: Optional[str] = None
    encrypted_pass: Optional[str] = None
    is_authenticated: bool = False
    watchlist: Set[str] = field(default_factory=set)
    last_active_sec: float = field(default_factory=time.time)

    # Interactive Order Conversation State
    order_flow_state: str = "IDLE"
    order_draft: Dict[str, Any] = field(default_factory=dict)
    order_flow_updated_at: float = field(default_factory=time.time)

    def has_credentials(self) -> bool:
        """Check if user has configured Broker ID, username and encrypted password."""
        has_id = bool(self.broker_id)
        uname = bool(self.tms_username or self.tms_user_id)
        return bool(has_id and uname and self.encrypted_pass)

    def set_tms_credentials(
        self,
        broker_id: Optional[Union[str, int]] = None,
        username: str = "",
        password: str = "",
        custom_url: Optional[str] = None,
        tms_id: Optional[Union[str, int]] = None,
    ) -> None:
        """Securely store TMS credentials with resolved URL and encrypted password in memory."""
        effective_id = broker_id if broker_id is not None else tms_id
        clean_id = normalize_broker_id(effective_id) or (str(effective_id).strip() if effective_id else "")
        self.broker_id = clean_id if clean_id else None
        self.tms_id = clean_id if clean_id else None
        if clean_id or custom_url:
            try:
                self.tms_url = resolve_tms_base_url(broker_id=clean_id, base_url=custom_url)
            except BrokerConfigurationError:
                self.tms_url = None
        else:
            self.tms_url = None
        self.tms_username = str(username).strip()
        self.tms_user_id = self.tms_username
        self.encrypted_pass = encrypt_credential(password.strip())
        self.is_authenticated = False

    def clear_tms_credentials(self) -> None:
        """Wipe configured credentials and active authentication state."""
        self.broker_id = None
        self.tms_url = None
        self.tms_id = None
        self.tms_username = None
        self.tms_user_id = None
        self.encrypted_pass = None
        self.is_authenticated = False
        self.reset_order_flow()

    def get_password(self) -> str:
        """Decrypt password for broker authentication only."""
        if not self.encrypted_pass:
            return ""
        return decrypt_credential(self.encrypted_pass)

    def reset_order_flow(self) -> None:
        """Reset conversational order state back to IDLE."""
        self.order_flow_state = "IDLE"
        self.order_draft.clear()
        self.order_flow_updated_at = time.time()


class UserSessionManager:
    """
    Manages isolated user sessions. Ensures User A cannot access User B's resources.
    """

    def __init__(self) -> None:
        self._sessions: Dict[str, UserSession] = {}

    def get_session(self, user_id: str, chat_id: str = "") -> UserSession:
        if user_id not in self._sessions:
            self._sessions[user_id] = UserSession(user_id=user_id, chat_id=chat_id)
        sess = self._sessions[user_id]
        if chat_id:
            sess.chat_id = chat_id
        sess.last_active_sec = time.time()
        return sess

    def disconnect(self, user_id: str) -> None:
        if user_id in self._sessions:
            sess = self._sessions[user_id]
            sess.clear_tms_credentials()
            logger.info("User %s disconnected from TMS session and cleared credentials.", user_id)

    def mask_account_id(self, account_id: str) -> str:
        """Mask account/username identifier for safe Telegram output."""
        if not account_id or account_id == "N/A":
            return "N/A"
        acc_str = str(account_id)
        if len(acc_str) <= 3:
            return "***"
        if len(acc_str) <= 5:
            return acc_str[0] + "***" + acc_str[-1]
        return acc_str[:2] + "*" * (len(acc_str) - 4) + acc_str[-2:]

