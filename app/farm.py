"""ฟาร์ม: rig ทุกเครื่องในวง LAN เดียวกันเห็นกันเอง (ไม่ต้องกรอก IP ไม่ต้องมีเครื่องกลาง)

ทุก BEACON_EVERY วินาที แต่ละเครื่องประกาศสรุปสถานะของตัวเองแบบ UDP broadcast ที่พอร์ต FARM_PORT
และฟังประกาศของเครื่องอื่น → /api/farm คืนตารางทุกเครื่อง (รวมตัวเอง)

ข้อมูลที่ประกาศ = สถิติอย่างเดียว (ชื่อ worker, แรงขุด, อุณหภูมิ, กำลังไฟ, algo, เหรียญ)
ไม่มี wallet / pool / รหัสผ่าน · หน้าเว็บของแต่ละเครื่องยังต้องใช้รหัสผ่านตามเดิม
"""
from __future__ import annotations

import json
import os
import socket
import threading
import time
import uuid
from pathlib import Path

FARM_PORT = int(os.environ.get("RIG_FARM_PORT", 21551))
BEACON_EVERY = 10
OFFLINE_AFTER = float(os.environ.get("RIG_FARM_OFFLINE", 60))   # ไม่ได้ยินเกินนี้ = ออฟไลน์
FORGET_AFTER = 6 * 3600                                         # ออฟไลน์นานเกินนี้ = ลบออกจากตาราง
MAX_PEERS = 200
MAGIC = "rig-farm/1"


def _num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _txt(v, n=64) -> str:
    return str(v or "")[:n]


class Farm:
    def __init__(self, data_dir: Path, summary, on_event=None):
        """summary() → dict สถานะของเครื่องนี้ · on_event(level, msg) แจ้งเครื่องอื่นออฟไลน์/กลับมา"""
        self.summary = summary
        self.on_event = on_event or (lambda *a: None)
        self.peers: dict[str, dict] = {}
        self.lock = threading.Lock()
        self.listening = False
        self.error = ""
        idf = data_dir / "farm_id"
        try:
            self.id = idf.read_text().strip()
        except OSError:
            self.id = ""
        if len(self.id) < 8:
            self.id = uuid.uuid4().hex[:12]
            try:
                idf.write_text(self.id)
            except OSError:
                pass

    # ---------- ส่ง ----------
    def beacon(self) -> dict:
        s = self.summary()
        return {"magic": MAGIC, "id": self.id, **s, "ts": time.time()}

    def _sender(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        while True:
            try:
                data = json.dumps(self.beacon(), ensure_ascii=False).encode("utf-8")
                for dest in ("255.255.255.255", "127.255.255.255"):
                    try:
                        sock.sendto(data, (dest, FARM_PORT))
                    except OSError:
                        pass
            except Exception as e:  # noqa: BLE001
                self.error = f"ส่งประกาศไม่ได้: {e}"
            time.sleep(BEACON_EVERY)

    # ---------- รับ ----------
    def _listener(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("", FARM_PORT))
        except OSError as e:
            self.error = f"เปิดพอร์ตฟาร์ม {FARM_PORT} ไม่ได้: {e}"
            return
        self.listening = True
        while True:
            try:
                data, (ip, _) = sock.recvfrom(4096)
                self.receive(data, ip)
            except Exception:  # noqa: BLE001  แพ็กเก็ตเสีย/แปลก → ข้าม
                continue

    def receive(self, data: bytes, ip: str) -> None:
        j = json.loads(data.decode("utf-8", "replace"))
        if not isinstance(j, dict) or j.get("magic") != MAGIC:
            return
        pid = _txt(j.get("id"), 32)
        if not pid or pid == self.id:
            return
        peer = {
            "id": pid, "ip": ip, "port": int(_num(j.get("port"), 8080)),
            "worker": _txt(j.get("worker")), "platform": _txt(j.get("platform"), 16),
            "running": bool(j.get("running")), "state": _txt(j.get("state"), 24),
            "hashrate": _num(j.get("hashrate")), "algo": _txt(j.get("algo"), 32), "coin": _txt(j.get("coin"), 16),
            "gpus": int(_num(j.get("gpus"))), "max_temp": _num(j.get("max_temp"), None),
            "mining_gpus": int(_num(j.get("mining_gpus"))) if j.get("mining_gpus") is not None else None,
            "power": _num(j.get("power")), "accepted": int(_num(j.get("accepted"))),
            "rejected": int(_num(j.get("rejected"))), "mining_for": _num(j.get("mining_for")),
            "uptime": _num(j.get("uptime")), "pair": _txt(j.get("pair"), 16), "ver": _txt(j.get("ver"), 16), "seen": time.time(),
            "lost": [_txt(x, 48) for x in j.get("lost")[:8]] if isinstance(j.get("lost"), list) else [],
        }
        with self.lock:
            old = self.peers.get(pid)
            if old is None and len(self.peers) >= MAX_PEERS:
                return
            peer["offline_noted"] = False
            self.peers[pid] = peer   # 31/12/2026: อัปเดตตารางก่อนแจ้ง event (event พัง = ตารางต้องไม่ค้าง)
            if old and peer["seen"] - old["seen"] > OFFLINE_AFTER:
                self.on_event("info", f"ฟาร์ม: {peer['worker'] or ip} กลับมาออนไลน์")
            elif old is None:
                self.on_event("info", f"ฟาร์ม: พบเครื่อง {peer['worker'] or ip} ({ip})")

    # ---------- ตาราง ----------
    def table(self) -> dict:
        now = time.time()
        me = {**self.beacon(), "id": self.id, "ip": "", "seen": now, "self": True, "online": True}
        rows = [me]
        with self.lock:
            for pid, p in list(self.peers.items()):
                age = now - p["seen"]
                if age > FORGET_AFTER:
                    del self.peers[pid]
                    continue
                online = age <= OFFLINE_AFTER
                if not online and not p.get("offline_noted"):
                    p["offline_noted"] = True
                    self.on_event("danger", f"ฟาร์ม: {p['worker'] or p['ip']} ออฟไลน์ (ไม่ได้ยินมา {int(age)} วินาที)")
                rows.append({**p, "age": age, "online": online, "self": False})
        rows.sort(key=lambda r: (not r.get("self"), (r.get("worker") or "").lower()))
        return {"rows": rows, "listening": self.listening, "error": self.error,
                "port": FARM_PORT, "offline_after": OFFLINE_AFTER}

    def watch_offline(self):
        """เรียก table() เป็นระยะ ให้ event 'ออฟไลน์' เกิดแม้ไม่มีใครเปิดแท็บฟาร์ม"""
        while True:
            time.sleep(15)
            try:
                self.table()
            except Exception:  # noqa: BLE001
                pass

    def start(self):
        for fn in (self._listener, self._sender, self.watch_offline):
            threading.Thread(target=fn, daemon=True).start()
