"""จัดการโปรแกรมขุด (ดาวน์โหลด / เริ่ม / หยุด / อ่านสถิติ) บน Windows และ Linux (แฟลชไดร์ฟ)"""
from __future__ import annotations

import collections
import hashlib
import io
import json
import os
import shlex
import signal
import subprocess
import tarfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

from .plat import EXE, LOGS, MINERS, NO_WINDOW, WINDOWS

API_PORT = 21550
ANSI_RE = __import__("re").compile(r"\[[0-9;?]*[A-Za-z]")
UA = {"User-Agent": "rig-dashboard"}


def _http_json(url: str, timeout: float = 5):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", errors="replace"))


CORE_FLAGS = {"--algorithm", "--pool", "--wallet", "--password", "--worker"}


def strip_flags(args: list[str], flags: set[str]) -> list[str]:
    """ตัด flag ที่ระบุพร้อมค่าที่ตามมา (รองรับทั้ง '--pool x' และ '--pool=x')"""
    out, skip = [], False
    for a in args:
        if skip:
            skip = False
            continue
        if a in flags:
            skip = True
            continue
        if a.split("=", 1)[0] in flags and "=" in a:
            continue
        out.append(a)
    return out


def clean_extra(extra: str) -> str:
    """เอา --algorithm/--pool/--wallet/--password ออกจาก Extra config (ค่าพวกนี้อยู่ในช่องของมันแล้ว)"""
    try:
        parts = shlex.split(extra or "", posix=True)
    except ValueError:
        return extra
    return shlex.join(strip_flags(parts, CORE_FLAGS))


def migrate_flight_sheet(fs: dict) -> bool:
    """ย้ายค่า --algorithm/--pool/--wallet/--password จาก Extra config (แบบ CUSTOM_USER_CONFIG ของ HiveOS)
    ไปไว้ในช่องของมัน โดยยึดค่าใน Extra (= ค่าที่ miner ใช้จริงอยู่ก่อนหน้า) แล้วลบออกจาก Extra"""
    try:
        parts = shlex.split(fs.get("extra") or "", posix=True)
    except ValueError:
        return False
    found = {}
    for i, a in enumerate(parts):
        key, _, inline = a.partition("=")
        if key in CORE_FLAGS:
            val = inline if inline else (parts[i + 1] if i + 1 < len(parts) else "")
            found[key] = val
    if not found:
        return False
    for flag, field in (("--algorithm", "algo"), ("--pool", "pool"), ("--wallet", "wallet"), ("--password", "password")):
        if found.get(flag):
            fs[field] = found[flag]
    fs["extra"] = clean_extra(fs.get("extra", ""))
    return True


def bus_key(bus) -> str:
    """PCI bus เป็นรูปแบบเดียวกัน: nvidia-smi '00000000:05:00.0' / SRBMiner '0000:05:00.0' → '05:00.0'"""
    s = str(bus or "").strip().lower()
    parts = s.split(":")
    return ":".join(parts[-2:]) if len(parts) >= 2 else s


GPU_SELECT_FLAGS = {"--gpu-id"}


def version_from_url(url: str) -> str | None:
    # .../releases/download/3.8.2/srbminer_custom-3.8.2.tar.gz -> 3.8.2
    parts = url.split("/releases/download/")
    return parts[1].split("/")[0] if len(parts) == 2 else None


class Miner:
    def __init__(self, base: Path):
        self.base = base
        self.miners_dir = MINERS
        self.log_path = LOGS / "miner.log"
        self.proc: subprocess.Popen | None = None
        self.lines: collections.deque[str] = collections.deque(maxlen=600)
        self.started_at: float | None = None
        self.cmdline: list[str] = []
        self.lock = threading.Lock()
        self.restarts = 0
        self.download_state = {"busy": False, "msg": ""}
        self.gpu_ids: list[int] | None = None  # การ์ดที่สั่งขุดอยู่ (None = ทุกใบ)
        self._devices: dict[str, int] | None = None
        # 31/12/2026: การ์ดหลุด 1 ใบ → SRBMiner ปิดตัวทันทีตอนเตรียมการ์ด (exit 1) ทั้งเครื่องไม่ขุด
        # → ระบุ UUID ของใบที่ยังดีใน CUDA_VISIBLE_DEVICES (ไดรเวอร์ NVIDIA ใช้กับ OpenCL ด้วย) · None = เห็นทุกใบตามเดิม
        self.visible: list[str] | None = None

    def env(self) -> dict | None:
        if not self.visible:
            return None
        return {**os.environ, "CUDA_VISIBLE_DEVICES": ",".join(self.visible)}

    def set_visible(self, uuids: list[str] | None) -> bool:
        """เปลี่ยนชุดการ์ดที่ miner มองเห็น · คืน True ถ้าเปลี่ยนจริง (ผู้เรียกต้องเริ่ม miner ใหม่)"""
        uuids = sorted(uuids) if uuids else None
        if uuids == self.visible:
            return False
        self.visible = uuids
        self._devices = None   # เลขการ์ดของ SRBMiner เปลี่ยนตามชุดที่มองเห็น → ถามใหม่
        return True

    # ---------- เลือกการ์ด ----------
    def list_devices(self, refresh: bool = False) -> dict[str, int]:
        """{PCI bus: รหัสการ์ดของ SRBMiner} จาก --list-devices (ลำดับของ SRBMiner อาจไม่ตรงกับ nvidia-smi
        จึงจับคู่ด้วย PCI bus) · จำผลไว้ ถามใหม่เมื่อ refresh"""
        if self._devices is not None and not refresh:
            return self._devices
        exe = self.find_srbminer()
        found: dict[str, int] = {}
        if exe:
            import re
            try:
                out = subprocess.run([str(exe), "--list-devices"], cwd=str(exe.parent), capture_output=True,
                                     timeout=60, creationflags=NO_WINDOW, env=self.env()).stdout.decode("utf-8", "replace")
                for m in re.finditer(r"GPU(\d+)\s+\[[^\]]*\]\[\d+\]\s+\[([0-9a-fA-F:.]+)\]", out):
                    found[bus_key(m.group(2))] = int(m.group(1))
            except Exception:  # noqa: BLE001
                found = {}
        self._devices = found
        return found

    # ---------- ติดตั้ง ----------
    def find_srbminer(self) -> Path | None:
        found = [p for p in self.miners_dir.glob(f"**/SRBMiner-MULTI{EXE}") if p.is_file()]
        # เรียงตามเลขเวอร์ชันจริง (3.10.0 > 3.9.0) ไม่ใช่ตัวอักษร
        def ver(p: Path):
            import re
            m = re.search(r"(\d+)[.-](\d+)[.-](\d+)", str(p.relative_to(self.miners_dir)))
            return tuple(int(x) for x in m.groups()) if m else (0, 0, 0)
        found.sort(key=ver, reverse=True)
        return found[0] if found else None

    def download_srbminer(self, version: str = "3.8.2") -> None:
        def job():
            st = self.download_state
            st.update(busy=True, msg=f"กำลังค้นหา SRBMiner-Multi {version} สำหรับ {'Windows' if WINDOWS else 'Linux'}…")
            try:
                rel = _http_json(f"https://api.github.com/repos/doktor83/SRBMiner-Multi/releases/tags/{version}", 15)
                assets = {a["name"]: a["browser_download_url"] for a in rel.get("assets", [])}
                tag = "win64" if WINDOWS else "Linux"
                zname = next((n for n in assets if tag in n and n.endswith((".zip", ".tar.gz", ".tar.xz"))
                              and not n.startswith("srbminer_custom")), None)
                if not zname:
                    raise RuntimeError(f"ไม่พบไฟล์ {tag} ใน release นี้")
                st["msg"] = f"กำลังดาวน์โหลด {zname}…"
                with urllib.request.urlopen(urllib.request.Request(assets[zname], headers=UA), timeout=120) as r:
                    data = r.read()
                md5name = next((n for n in assets if tag in n and n.endswith(".md5")), "")
                if md5name:
                    with urllib.request.urlopen(urllib.request.Request(assets[md5name], headers=UA), timeout=30) as r:
                        expect = r.read().decode().split()[0].strip().lower()
                    got = hashlib.md5(data).hexdigest()
                    if got != expect:
                        raise RuntimeError(f"MD5 ไม่ตรง (ได้ {got}, ควรเป็น {expect})")
                dest = self.miners_dir / f"srbminer-{version}"
                dest.mkdir(parents=True, exist_ok=True)
                if zname.endswith(".zip"):
                    with zipfile.ZipFile(io.BytesIO(data)) as z:
                        for m in z.infolist():
                            target = (dest / m.filename).resolve()
                            if not str(target).startswith(str(dest.resolve())):
                                raise RuntimeError("zip มี path ไม่ปลอดภัย")
                        z.extractall(dest)
                else:
                    with tarfile.open(fileobj=io.BytesIO(data)) as t:
                        t.extractall(dest, filter="data")  # filter=data กัน path ไม่ปลอดภัย และคงสิทธิ์รันไฟล์
                exe = self.find_srbminer()
                if exe and not WINDOWS:
                    exe.chmod(0o755)
                self._devices = None
                st["msg"] = f"ติดตั้งเสร็จ: {exe}" if exe else (
                    "แตกไฟล์แล้วแต่ไม่พบ SRBMiner-MULTI.exe (อาจถูก Windows Defender ลบ)" if WINDOWS
                    else "แตกไฟล์แล้วแต่ไม่พบ SRBMiner-MULTI")
            except Exception as e:  # noqa: BLE001
                st["msg"] = f"ดาวน์โหลดไม่สำเร็จ: {e}"
            finally:
                st["busy"] = False

        if not self.download_state["busy"]:
            threading.Thread(target=job, daemon=True).start()

    # ---------- คำสั่ง ----------
    def build_command(self, fs: dict, worker: str, gpu_ids: list[int] | None = None) -> list[str]:
        """gpu_ids = รหัสการ์ด SRBMiner ที่ให้ขุด (None = ทุกใบ ตามเดิม) · ใช้กับ SRBMiner เท่านั้น"""
        cmd = self._build_command(fs, worker)
        if gpu_ids is not None and fs.get("miner") != "custom":
            cmd = [cmd[0], *strip_flags(cmd[1:], GPU_SELECT_FLAGS), "--gpu-id", ",".join(str(i) for i in gpu_ids)]
        return cmd

    def _build_command(self, fs: dict, worker: str) -> list[str]:
        def sub(s: str) -> str:
            return (s or "").replace("%WORKER_NAME%", worker)

        if fs.get("miner") == "custom":
            exe = fs.get("exe_path", "").strip().strip('"')
            if not exe:
                raise RuntimeError("flight sheet แบบ custom ต้องระบุ path ของโปรแกรมขุด")
            return [exe, *shlex.split(sub(fs.get("extra", "")), posix=True)]

        exe = self.find_srbminer()
        if not exe:
            raise RuntimeError("ยังไม่ได้ติดตั้ง SRBMiner-Multi — กดปุ่ม 'ติดตั้ง miner' ก่อน")
        extra = shlex.split(sub(fs.get("extra", "")), posix=True)
        args: list[str] = []
        have_fields = all(fs.get(k) for k in ("algo", "pool", "wallet"))
        if have_fields:
            # ช่อง Algorithm/Pool/Wallet คือค่าจริงเสมอ — ตัดค่าซ้ำใน Extra config ทิ้ง
            args += ["--algorithm", fs["algo"], "--pool", sub(fs["pool"]),
                     "--wallet", sub(fs["wallet"]), "--password", fs.get("password") or "x"]
            extra = strip_flags(extra, CORE_FLAGS)
        cleaned = strip_flags(extra, {"--api-port", "--api-rig-name"})
        cleaned = [a for a in cleaned if a != "--api-enable"]
        args += cleaned + ["--api-enable", "--api-port", str(API_PORT), "--api-rig-name", worker]
        return [str(exe), *args]

    # ---------- process ----------
    def kill_orphans(self) -> int:
        """ปิด miner ที่ค้างจากการเปิดโปรแกรมรอบก่อน (เฉพาะ exe ในโฟลเดอร์ miners ของโปรแกรมนี้)
        ไม่ปิด = ตอน autostart จะมี miner 2 ตัวแย่งการ์ดและพอร์ต API เดียวกัน"""
        if not WINDOWS:
            return self._kill_orphans_posix()
        root = str(self.miners_dir.resolve()).lower()
        ps = ("Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath } | "
              "ForEach-Object { \"$($_.ProcessId)|$($_.ExecutablePath)\" }")
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True,
                                 timeout=30, creationflags=NO_WINDOW).stdout
        except Exception:  # noqa: BLE001
            return 0
        killed = 0
        for line in out.splitlines():
            pid, _, path = line.partition("|")
            if path.lower().startswith(root) and pid.strip().isdigit():
                subprocess.run(["taskkill", "/PID", pid.strip(), "/T", "/F"], capture_output=True,
                               creationflags=NO_WINDOW)
                killed += 1
        return killed

    def _kill_orphans_posix(self) -> int:
        root = str(self.miners_dir.resolve())
        mine = self.proc.pid if self.proc else None
        killed = 0
        for d in Path("/proc").iterdir():
            if not d.name.isdigit() or int(d.name) in (os.getpid(), mine):
                continue
            try:
                exe = os.readlink(d / "exe")
            except OSError:
                continue
            if exe.startswith(root + "/"):
                try:
                    os.kill(int(d.name), signal.SIGKILL)
                    killed += 1
                except OSError:
                    pass
        return killed

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    # ---------- สถิติจากข้อความของ SRBMiner (ใช้เมื่อ API ไม่ตอบ) ----------
    _UNITS = {"H": 1, "KH": 1e3, "MH": 1e6, "GH": 1e9, "TH": 1e12, "PH": 1e15}
    _RE_GPU = __import__("re").compile(r"^#(\d+)\s+.+?\s+([\d.]+)\s+([KMGTP]?H)/s\s+[\d.]+W")
    _RE_TOTAL = __import__("re").compile(r"^Hashrate\s+([\d.]+)\s+([KMGTP]?H)/s")
    _RE_SHARES = __import__("re").compile(r"^Shares:\s+A:\s*(\d+)\s+R:\s*(\d+)\s+HW:\s*(\d+)")
    _RE_POOL = __import__("re").compile(r"^Pool:\s+(\S+)")
    _RE_ALGO = __import__("re").compile(r"\[ A\d+ - ([\w.-]+) \]")
    _RE_STAMPS = __import__("re").compile(r"^(\[[\d: -]+\]\s*)+")

    def _parse_stats_line(self, line: str) -> None:
        body = self._RE_STAMPS.sub("", line).strip()   # ตัด [เวลา] นำหน้าทุกชั้น (SRBMiner ใส่เอง 1 ชั้น)
        ls = self.__dict__.setdefault("log_stats", {})
        if m := self._RE_GPU.match(body):
            ls.setdefault("per_gpu", {})[int(m.group(1))] = {"hashrate": float(m.group(2)) * self._UNITS[m.group(3)],
                                                             "bus": None}
        elif m := self._RE_TOTAL.match(body):
            ls.update(total=float(m.group(1)) * self._UNITS[m.group(2)], t=time.time())
        elif m := self._RE_SHARES.match(body):
            ls.update(accepted=int(m.group(1)), rejected=int(m.group(2)), hw_errors=int(m.group(3)))
        elif m := self._RE_POOL.match(body):
            ls["pool"] = m.group(1)
        elif m := self._RE_ALGO.search(body):
            ls["algo"] = m.group(1)

    @property
    def log_stats(self) -> dict:
        return self.__dict__.setdefault("log_stats", {})

    def _reader(self, proc: subprocess.Popen):
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.log_path, "a", encoding="utf-8", errors="replace") as f:
            for raw in iter(proc.stdout.readline, b""):
                # ตัดรหัสสี ANSI ของ SRBMiner (เดิมติดมาในหน้า log / ข้อความเหตุการณ์เป็น "[1;37m...")
                line = ANSI_RE.sub("", raw.decode("utf-8", errors="replace")).rstrip()
                if not line:
                    continue
                self._parse_stats_line(line)
                stamp = time.strftime("%H:%M:%S")
                self.lines.append(f"[{stamp}] {line}")
                f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {line}\n")
                f.flush()
        code = proc.poll()
        self.lines.append(f"[{time.strftime('%H:%M:%S')}] *** miner ปิดตัว (exit code {code})")

    def start(self, fs: dict, worker: str, gpu_ids: list[int] | None = None) -> None:
        with self.lock:
            if self.running:
                return
            # 04/12/2026: เจอ miner กำพร้า 2 ตัว (ไม่ใช่ลูกของโปรแกรมนี้) ขุดค้างตอน Create-ai ใช้การ์ด → งานสร้างคลิปช้า/ล้ม
            # และหน้าเว็บขึ้น "ไม่ได้ขุด" → ก่อนเริ่มทุกครั้ง ปิด miner ตัวอื่นในโฟลเดอร์ miners ให้หมด (มีได้ทีละตัว)
            n = self.kill_orphans()
            if n:
                self.lines.append(f"[{time.strftime('%H:%M:%S')}] *** ปิด miner ที่ค้างอยู่ {n} ตัวก่อนเริ่ม")
                time.sleep(2)
            cmd = self.build_command(fs, worker, gpu_ids)
            self.gpu_ids = gpu_ids
            self.cmdline = cmd
            shown = subprocess.list2cmdline(cmd) if WINDOWS else shlex.join(cmd)
            self.lines.append(f"[{time.strftime('%H:%M:%S')}] > {shown}"
                              + (f"  (CUDA_VISIBLE_DEVICES = {len(self.visible)} ใบที่ยังดี)" if self.visible else ""))
            try:
                self.proc = subprocess.Popen(
                    cmd, cwd=str(Path(cmd[0]).parent), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL, creationflags=NO_WINDOW, env=self.env(),
                    start_new_session=not WINDOWS,  # Linux: แยกกลุ่มโปรเซส → หยุดได้ทั้งกลุ่ม
                )
            except OSError as e:
                if WINDOWS and (getattr(e, "winerror", None) == 225 or not Path(cmd[0]).exists()):
                    raise RuntimeError(
                        "Windows Defender บล็อกหรือลบโปรแกรมขุด — คลิกขวา add-defender-exclusion.bat > "
                        "Run as administrator แล้วกด 'ติดตั้ง miner' ใหม่"
                    ) from e
                raise
            self.started_at = time.time()
            threading.Thread(target=self._reader, args=(self.proc,), daemon=True).start()

    def stop(self) -> None:
        with self.lock:
            if self.proc and self.proc.poll() is None:
                if WINDOWS:
                    subprocess.run(["taskkill", "/PID", str(self.proc.pid), "/T", "/F"],
                                   capture_output=True, creationflags=NO_WINDOW)
                else:
                    try:
                        os.killpg(self.proc.pid, signal.SIGTERM)  # ให้ miner ปิดตัวเรียบร้อยก่อน
                    except OSError:
                        pass
                try:
                    self.proc.wait(10)
                except subprocess.TimeoutExpired:
                    if not WINDOWS:
                        try:
                            os.killpg(self.proc.pid, signal.SIGKILL)
                        except OSError:
                            pass
                    self.proc.kill()
                self.lines.append(f"[{time.strftime('%H:%M:%S')}] *** หยุด miner แล้ว")
            self.proc = None
            self.started_at = None

    def restart(self, fs: dict, worker: str, gpu_ids: list[int] | None = None) -> None:
        self.stop()
        time.sleep(2)
        self.restarts += 1
        self.start(fs, worker, gpu_ids)

    # ---------- สถิติจาก API ของ SRBMiner ----------
    def stats(self) -> dict:
        out = {"ok": False, "total": 0.0, "per_gpu": {}, "accepted": 0, "rejected": 0,
               "pool": "", "algo": "", "version": "", "uptime": 0, "hw_errors": 0}
        if not self.running:
            return out
        try:
            j = _http_json(f"http://127.0.0.1:{API_PORT}/", 3)
        except Exception as e:  # noqa: BLE001
            # 30/12: บน rig Saiwasan API ของ SRBMiner เงียบไปหลังขุด ~1 วัน (ขุดได้ปกติ) → หน้าเว็บขึ้น 0
            # → ใช้ตารางสถิติที่ SRBMiner พิมพ์ลง log ทุก ~1 นาทีแทน และจดสาเหตุไว้ดู
            out["api_error"] = f"{type(e).__name__}: {e}"[:200]
            ls = self.log_stats
            if ls.get("t") and time.time() - ls["t"] < 180:
                out.update({k: v for k, v in ls.items() if k != "t"}, ok=True, source="log")
            return out
        out["ok"] = True
        out["version"] = j.get("miner_version", "")
        out["uptime"] = j.get("mining_time", 0)
        devices = {d.get("id"): d for d in (j.get("gpu_devices") or []) if isinstance(d, dict)}
        for a in j.get("algorithms") or []:
            out["algo"] = a.get("name", "")
            pool = a.get("pool") or {}
            out["pool"] = pool.get("pool", "") if isinstance(pool, dict) else str(pool)
            sh = a.get("shares") or {}
            out["accepted"] += int(sh.get("accepted", 0) or 0)
            out["rejected"] += int(sh.get("rejected", 0) or 0)
            ce = a.get("gpu_compute_errors") or {}
            out["hw_errors"] += sum(int(v or 0) for v in ce.values()) if isinstance(ce, dict) else 0
            hr = a.get("hashrate") or {}
            gpu = hr.get("gpu") if isinstance(hr.get("gpu"), dict) else {}
            out["total"] += float(gpu.get("total", 0) or 0)
            for k, v in gpu.items():
                if k.startswith("gpu"):
                    try:
                        gid = int(k[3:])
                    except ValueError:
                        continue
                    bus = (devices.get(gid) or {}).get("bus_id")
                    out["per_gpu"][gid] = {"hashrate": float(v or 0), "bus": bus}
        return out

    def tail(self, n: int = 200) -> list[str]:
        return list(self.lines)[-n:]
