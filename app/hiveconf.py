"""อ่าน/เขียนไฟล์ config รูปแบบ HiveOS (bash KEY="value") เช่น rig.conf, wallet.conf, nvidia-oc.conf"""
from __future__ import annotations

import json
import re
import shlex
from pathlib import Path

LINE_RE = re.compile(r'^\s*([A-Za-z_][A-Za-z0-9_]*)=(.*)$')

# ค่าที่ห้ามส่งออกไปหน้าเว็บ
SECRET_KEYS = {"RIG_PASSWD", "SSH_PASSWORD_ENABLE", "FARM_HASH"}


def _unquote(raw: str) -> str:
    raw = raw.strip()
    if not raw:
        return ""
    try:
        parts = shlex.split(raw, comments=True, posix=True)
        return " ".join(parts) if parts else ""
    except ValueError:
        return raw.strip('"\'')


def _quote(value: str) -> str:
    value = "" if value is None else str(value)
    if "'" not in value:
        return f'"{value}"' if '"' not in value else f"'{value}'"
    return '"' + value.replace('\\', '\\\\').replace('"', '\\"').replace('$', '\\$') + '"'


def read_conf(path: Path) -> dict[str, str]:
    data: dict[str, str] = {}
    if not path.exists():
        return data
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = LINE_RE.match(line)
        if m:
            data[m.group(1)] = _unquote(m.group(2))
    return data


def write_conf(path: Path, values: dict[str, str], header: str | None = None) -> None:
    """อัปเดตค่าในไฟล์เดิม (คงคอมเมนต์ไว้) และเพิ่มคีย์ใหม่ต่อท้าย"""
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines() if path.exists() else []
    if header is not None:
        lines = [l for l in lines if not l.startswith("### FLIGHT SHEET")]
        lines.insert(0, header)
    seen = set()
    out = []
    for line in lines:
        m = LINE_RE.match(line)
        if m and m.group(1) in values:
            key = m.group(1)
            out.append(f"{key}={_quote(values[key])}")
            seen.add(key)
        else:
            out.append(line)
    for key, val in values.items():
        if key not in seen:
            out.append(f"{key}={_quote(val)}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(out) + "\n", encoding="utf-8", newline="\n")


def public(conf: dict[str, str]) -> dict[str, str]:
    return {k: ("***" if k in SECRET_KEYS and v else v) for k, v in conf.items()}


def flight_sheet_from_wallet(wallet: dict[str, str], wallet_path: Path | None = None) -> dict:
    """แปลง wallet.conf (flight sheet ของ HiveOS) ให้เป็น flight sheet ของเรา"""
    name = "Imported"
    if wallet_path and wallet_path.exists():
        first = wallet_path.read_text(encoding="utf-8", errors="replace").splitlines()[:1]
        m = re.search(r'FLIGHT SHEET "(.+?)"', first[0]) if first else None
        if m:
            name = m.group(1)
    meta = {}
    try:
        meta = json.loads(wallet.get("META") or "{}")
    except json.JSONDecodeError:
        pass
    coin = (meta.get("custom") or {}).get("coin", "")
    miner = wallet.get("CUSTOM_MINER", "")
    user_cfg = wallet.get("CUSTOM_USER_CONFIG", "")
    kind = "srbminer" if "srbminer" in miner.lower() else "custom"
    return {
        "id": "imported",
        "name": name,
        "coin": coin,
        "miner": kind,
        "algo": wallet.get("CUSTOM_ALGO", ""),
        "pool": wallet.get("CUSTOM_URL", ""),
        "wallet": wallet.get("CUSTOM_TEMPLATE", ""),
        "password": wallet.get("CUSTOM_PASS", "x"),
        "extra": user_cfg,
        "install_url": wallet.get("CUSTOM_INSTALL_URL", ""),
        "source": "wallet.conf",
    }
