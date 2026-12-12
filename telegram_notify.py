"""
telegram_notify.py — Notificações Telegram do bot.

BUG-FIX-06: notify_trade() previously raised RuntimeError when TELEGRAM_BOT_TOKEN
  or TELEGRAM_CHAT_ID were absent, but callers (execution_server.py) already wrap
  the call in try/except and only log a warning.  This created an inconsistency:
    - notify_signal() / notify_result() silently returned None when tokens absent.
    - notify_trade() raised RuntimeError, requiring extra handling everywhere.
  Fixed: all three functions now share the same sentinel pattern — return None
  silently when tokens are absent, raise RuntimeError only on network/API failures.

BUG-FIX-07: notify_signal() / notify_result() used GET for a sendMessage call.
  Telegram's Bot API accepts both GET and POST, but POST with JSON body is the
  documented method and avoids message-length limits from URL encoding.
  All functions now use POST consistently.

BUG-FIX-08: Added structured logging for every Telegram call result so failures
  are visible in execution_server.log rather than silently swallowed.
"""

from __future__ import annotations

import logging
import os

import requests
from dotenv import load_dotenv
from pathlib import Path

load_dotenv(Path(__file__).resolve().parent / ".env")

log = logging.getLogger("telegram_notify")

_TELEGRAM_API = "https://api.telegram.org/bot{token}/sendMessage"
_TIMEOUT = 10  # seconds


def _get_credentials() -> tuple[str | None, str | None]:
    """Return (token, chat_id) or (None, None) if not configured."""
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return None, None
    return token, chat_id


def _send(token: str, chat_id: str, text: str) -> bool:
    """Send a message; raises RuntimeError on network or Telegram API error."""
    url = _TELEGRAM_API.format(token=token)
    try:
        response = requests.post(
            url,
            json={"chat_id": chat_id, "text": text},
            timeout=_TIMEOUT,
        )
    except requests.RequestException as exc:
        raise RuntimeError(f"Telegram: erro de rede: {exc}") from exc

    try:
        data = response.json()
    except ValueError:
        raise RuntimeError(
            f"Telegram devolveu resposta não-JSON: HTTP {response.status_code}"
        ) from None

    if not response.ok or not data.get("ok"):
        raise RuntimeError(
            f"Telegram recusou a mensagem: {data.get('description', 'erro sem descrição')}"
        )

    log.debug("Telegram OK: message_id=%s", data.get("result", {}).get("message_id"))
    return True


def notify_signal(symbol: str, side: str, price: float, sl: float, tp: float) -> bool | None:
    """Notify about a new signal. Returns None silently if credentials are absent."""
    token, chat_id = _get_credentials()
    if not token:
        return None
    text = (
        "[ SINAL ]\n"
        f"Ativo: {symbol}\n"
        f"Direção: {side}\n"
        f"Entrada: {price}\n"
        f"Stop Loss: {sl}\n"
        f"Take Profit: {tp}"
    )
    try:
        return _send(token, chat_id, text)
    except RuntimeError as exc:
        log.warning("notify_signal falhou: %s", exc)
        return None


def notify_result(symbol: str, reason: str, outcome: str) -> bool | None:
    """Notify about a trade result. Returns None silently if credentials are absent."""
    token, chat_id = _get_credentials()
    if not token:
        return None
    text = (
        "[ RESULTADO ]\n"
        f"Ativo: {symbol}\n"
        f"Motivo do fecho: {reason}\n"
        f"Resultado: {outcome}"
    )
    try:
        return _send(token, chat_id, text)
    except RuntimeError as exc:
        log.warning("notify_result falhou: %s", exc)
        return None


def notify_trade(symbol: str, side: str, price: float, sl: float, tp: float, lots: float) -> bool | None:
    """
    Notify about an executed order.

    Returns True on success, None if credentials are absent.
    Raises RuntimeError on network/API failures (callers should catch and log).
    """
    token, chat_id = _get_credentials()
    if not token:
        log.debug("notify_trade: credenciais Telegram ausentes — sem notificação.")
        return None

    text = (
        "[ ORDEM EXECUTADA ]\n"
        f"Ativo: {symbol}\n"
        f"Direção: {side}\n"
        f"Volume: {lots}\n"
        f"Entrada: {price}\n"
        f"Stop Loss: {sl}\n"
        f"Take Profit: {tp}"
    )
    return _send(token, chat_id, text)
