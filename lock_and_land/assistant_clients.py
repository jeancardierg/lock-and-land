"""Connect Claude Desktop to Lock & Land: add (or remove) the `lock-and-land` entry in Claude Desktop's own
claude_desktop_config.json, so Claude starts the `lock-and-land-mcp` helper when it needs it.

Only that one entry is touched. Everything else in the file (your other MCP servers, Claude's own settings) is kept,
a dated copy of the file is saved first, and a file that isn't valid JSON is left alone (you get a message instead).
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

from .config import FROZEN, HOME, ROOT

ENTRY = "lock-and-land"
HELPER = "lock-and-land-mcp.exe" if sys.platform == "win32" else "lock-and-land-mcp"


class ConfigProblem(Exception):
    """Claude Desktop's settings file can't be changed safely (shown to you as it is)."""


def config_paths() -> list[Path]:
    """Where Claude Desktop keeps claude_desktop_config.json. On Windows the Microsoft Store build keeps it in its
    own package folder; both are returned when both exist. The first is used when none exists yet."""
    if sys.platform == "win32":
        appdata = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
        local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        out = [appdata / "Claude" / "claude_desktop_config.json"]
        pk = local / "Packages"
        try:
            for d in sorted(pk.glob("Claude_*")):
                out.append(d / "LocalCache" / "Roaming" / "Claude" / "claude_desktop_config.json")
        except OSError:
            pass
        return out
    if sys.platform == "darwin":
        return [Path.home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"]
    return [Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "Claude" / "claude_desktop_config.json"]


def _targets() -> list[Path]:
    paths = config_paths()
    there = [p for p in paths if p.parent.exists()]
    return there or paths[:1]


def claude_installed() -> bool:
    return any(p.parent.exists() for p in config_paths())


def server_entry() -> dict:
    """What Claude Desktop runs: the helper next to the app (installed app), or this Python (running from source).
    LOCK_AND_LAND_HOME points it at the same data folder as the app, wherever that was moved to. Linux AppImage: the
    AppImage file with --mcp (its AppRun starts the helper), since the app's own folder is a temporary mount."""
    from .hostenv import appimage
    env = {"LOCK_AND_LAND_HOME": str(HOME)}
    img = appimage()
    if img is not None:
        return {"command": str(img), "args": ["--mcp"], "env": env}
    if FROZEN:
        return {"command": str(Path(sys.executable).resolve().parent / HELPER), "args": [], "env": env}
    return {"command": sys.executable, "args": ["-m", "lock_and_land.mcp_stdio"],
            "env": {**env, "PYTHONPATH": str(ROOT)}}


def _read(p: Path) -> dict:
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig") or "{}")
    except (OSError, ValueError) as e:
        raise ConfigProblem(f"Claude Desktop's settings file could not be read, so it was left as it is: {p} "
                            f"({type(e).__name__}). Fix or remove it, then try again.") from e
    if not isinstance(data, dict) or not isinstance(data.get("mcpServers", {}), dict):
        raise ConfigProblem(f"Claude Desktop's settings file has an unexpected shape, so it was left as it is: {p}")
    return data


def _write(p: Path, data: dict) -> Path | None:
    p.parent.mkdir(parents=True, exist_ok=True)
    backup = None
    if p.exists():
        backup = p.with_name(f"{p.name}.bak-{datetime.now().strftime('%Y%m%d-%H%M%S')}")
        shutil.copy2(p, backup)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, p)
    return backup


def status() -> dict:
    found, current = [], False
    for p in config_paths():
        try:
            e = (_read(p).get("mcpServers") or {}).get(ENTRY)
        except ConfigProblem:
            e = None
        if e:
            found.append(str(p))
            current = current or e == server_entry()   # moved data folder or reinstalled elsewhere: connect again
    helper = Path(server_entry()["command"])
    return {"installed": claude_installed(), "connected": bool(found), "files": found, "current": current,
            "helper_ok": helper.exists(), "entry": {ENTRY: server_entry()}}


def connect() -> dict:
    files, backups = [], []
    entry = server_entry()
    for p in _targets():
        data = _read(p)
        servers = dict(data.get("mcpServers") or {})
        servers[ENTRY] = entry
        data["mcpServers"] = servers
        b = _write(p, data)
        files.append(str(p))
        if b:
            backups.append(str(b))
    return {"files": files, "backups": backups}


def disconnect() -> dict:
    files = []
    for p in config_paths():
        if not p.exists():
            continue
        data = _read(p)
        servers = dict(data.get("mcpServers") or {})
        if ENTRY in servers:
            del servers[ENTRY]
            data["mcpServers"] = servers
            _write(p, data)
            files.append(str(p))
    return {"files": files}
