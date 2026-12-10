"""Generic network push for sessions that need the user.

Channels are a list of small request recipes in config, so the same code covers a
WeCom robot, a custom PHP relay (form POST), Telegram, LINE, or any JSON endpoint.
Everything is delivered on a daemon thread and every channel is guarded: a dead
endpoint must never take the board down.
"""

from __future__ import annotations

import json
import smtplib
import threading
import urllib.parse
import urllib.request
from email.message import EmailMessage

import config


def send(title: str, text: str) -> None:
    threading.Thread(target=_deliver, args=(title, text), daemon=True).start()


def send_now(title: str, text: str) -> list[str]:
    """Synchronous test path: send and return per-channel error strings (empty = ok)."""
    errors: list[str] = []
    _deliver(title, text, errors.append)
    return errors


def _deliver(title: str, text: str, report=None) -> None:
    message = f"{title}\n{text}"
    for channel in config.settings.get("notify_channels") or []:
        if isinstance(channel, dict) and channel.get("enabled") is False:
            continue
        try:
            _channel(channel, title, message)
        except Exception as error:
            if report:
                name = channel.get("name") or channel.get("type") if isinstance(channel, dict) else "?"
                report(f"{name}: {error}")
    if str(config.settings.get("notify_email_host") or "").strip():
        try:
            _email(title, message)
        except Exception as error:
            if report:
                report(f"email: {error}")


def _fill(value, title: str, text: str) -> str:
    return str(value).replace("{title}", title).replace("{msg}", text).replace("{text}", text)


def _headers(channel: dict, base: dict) -> dict:
    merged = dict(base)
    extra = channel.get("headers")
    if isinstance(extra, dict):
        merged.update({str(k): str(v) for k, v in extra.items()})
    return merged


def _post(url: str, data: bytes, headers: dict, method: str = "POST") -> None:
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(request, timeout=8) as response:
        response.read()


def _fields(channel: dict, title: str, text: str) -> dict:
    raw = channel.get("fields")
    if not isinstance(raw, dict):
        return {}
    return {str(k): _fill(v, title, text) for k, v in raw.items()}


def _channel(channel, title: str, text: str) -> None:
    if not isinstance(channel, dict):
        return
    kind = str(channel.get("type") or "").strip().lower()
    url = str(channel.get("url") or "").strip()
    secret = str(channel.get("secret") or "").strip()

    if kind == "wecom":
        payload = json.dumps({"msgtype": "text", "text": {"content": text}}, ensure_ascii=False)
        _post(url, payload.encode("utf-8"), _headers(channel, {"Content-Type": "application/json"}))
    elif kind == "telegram":
        if not url:
            url = f"https://api.telegram.org/bot{secret}/sendMessage"
        payload = json.dumps({"chat_id": str(channel.get("chat_id") or ""), "text": text}, ensure_ascii=False)
        _post(url, payload.encode("utf-8"), _headers(channel, {"Content-Type": "application/json"}))
    elif kind == "line":
        if not url:
            url = "https://notify-api.line.me/api/notify"
        data = urllib.parse.urlencode({"message": text}).encode("utf-8")
        _post(
            url,
            data,
            _headers(channel, {
                "Content-Type": "application/x-www-form-urlencoded",
                "Authorization": f"Bearer {secret}",
            }),
        )
    elif kind == "form":
        data = urllib.parse.urlencode(_fields(channel, title, text)).encode("utf-8")
        _post(url, data, _headers(channel, {"Content-Type": "application/x-www-form-urlencoded"}))
    elif kind == "json":
        payload = json.dumps(_fields(channel, title, text), ensure_ascii=False)
        _post(url, payload.encode("utf-8"), _headers(channel, {"Content-Type": "application/json"}))


def _email(subject: str, text: str) -> None:
    host = str(config.settings["notify_email_host"]).strip()
    port = int(config.settings["notify_email_port"])
    user = str(config.settings["notify_email_user"]).strip()
    password = str(config.settings["notify_email_password"])
    sender = str(config.settings["notify_email_from"]).strip() or user
    recipients = [addr.strip() for addr in str(config.settings["notify_email_to"]).split(",") if addr.strip()]
    if not recipients:
        return

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = sender
    message["To"] = ", ".join(recipients)
    message.set_content(text)

    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=10) as smtp:
            if user:
                smtp.login(user, password)
            smtp.send_message(message)
    else:
        with smtplib.SMTP(host, port, timeout=10) as smtp:
            smtp.starttls()
            if user:
                smtp.login(user, password)
            smtp.send_message(message)