"""Configuration > Phone alerts: set up Telegram alerts (check the bot token, find your chat, turn alerts on, test).
Sending the alerts themselves is notify.py."""
from __future__ import annotations

from . import secrets
from .config import load_config


def _edit_config(fn) -> None:
    from .connections import _edit_config as edit
    edit(fn)


def state(tg: dict | None = None) -> dict:
    from . import notify
    tg = tg if tg is not None else notify.tg_settings(load_config())
    return {"enabled": bool(tg.get("enabled")), "has_token": secrets.has("TELEGRAM_BOT_TOKEN"),
            "chat_set": bool(str(tg.get("chat_id") or "").strip()), "who": tg.get("chat_name") or "",
            "bot": tg.get("bot") or "", "last": notify.last_status()}


def _set_telegram(**kv) -> None:
    def fn(raw):
        if not isinstance(raw.get("notify"), dict):
            raw["notify"] = {}
        n = raw["notify"]
        if not isinstance(n.get("telegram"), dict):
            n["telegram"] = {}
        n["telegram"].update(kv)
    _edit_config(fn)


def token_saved() -> dict:
    """Right after the token is saved: check it and remember the bot's @name for the 'open your bot' link."""
    from . import notify
    r = notify.telegram_bot()
    if r["ok"]:
        _set_telegram(bot=r["username"])
    return r


def connect() -> dict:
    """Find the chat that sent the pairing code, confirm a new chat on this computer, save it, turn alerts on and
    say hello there."""
    from . import notify
    r = notify.telegram_find_chat()
    if r.get("bot"):
        _set_telegram(bot=r["bot"])
    if not r["ok"]:
        return r
    saved = str(notify.tg_settings(load_config()).get("chat_id") or "").strip()
    if r["chat_id"] != saved:
        from .desktop.confirm import ask
        who = " ".join(str(r.get("who") or "?").split())[:60]  # a Telegram name: one short line in the dialog
        if not ask("Send Lock & Land's Telegram alerts to this chat?",
                   f"Chat: {who} ({r['chat_id']})\nOnly say Yes if you just pressed 'Find my chat' yourself."):
            return {"ok": False, "detail": "Not confirmed on this computer. Nothing was changed."}
    _set_telegram(chat_id=r["chat_id"], chat_name=r.get("who", ""), enabled=True)
    sent = notify.telegram(load_config(), "Lock & Land is connected. Alerts will arrive in this chat.", force=True)
    who = f" ({r['who']})" if r.get("who") else ""
    return {"ok": True, "sent": sent,
            "detail": f"Connected to your chat{who}. " + ("Check Telegram: a hello message is there." if sent
                                                           else "But the hello message failed: " +
                                                           notify.last_status().get("detail", ""))}


def enable(on: bool) -> dict:
    _set_telegram(enabled=bool(on))
    return {"ok": True, "enabled": bool(on)}


def test() -> dict:
    from . import notify
    cfg = load_config()
    st = state(notify.tg_settings(cfg))
    if not st["has_token"]:
        return {"ok": False, "detail": "Save the bot token first."}
    if not st["chat_set"]:
        return {"ok": False, "detail": "Press Find my chat first and send the code it shows to your bot."}
    ok = notify.telegram(cfg, "Lock & Land test message: Telegram alerts work.", force=True)
    return {"ok": ok, "detail": "Sent. Check Telegram." if ok else notify.last_status().get("detail", "Not sent")}
