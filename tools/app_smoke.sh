#!/bin/bash
# ทดสอบ Rig Dashboard โหมดแฟลชไดร์ฟบน Linux โดยไม่มี GPU จริง (nvidia-smi + SRBMiner ปลอม) แล้วเปิดค้างไว้ให้ถ่ายภาพ
set -euo pipefail
REPO=$(cd "$(dirname "$0")/.." && pwd)
T=$(mktemp -d)
mkdir -p "$T/bin" "$T/conf/data" "$T/miners/srbminer-9.9.9" "$T/data" "$T/logs"
cp "$REPO/tools/fake-nvidia-smi" "$T/bin/nvidia-smi"
cp "$REPO/tools/fake-srbminer" "$T/miners/srbminer-9.9.9/SRBMiner-MULTI"
chmod +x "$T/bin/nvidia-smi" "$T/miners/srbminer-9.9.9/SRBMiner-MULTI"
# flight sheet ตัวอย่าง แบบที่ prepare-usb.bat คัดลอกมาจาก Windows
cat > "$T/conf/data/flightsheets.json" <<'J'
[{"id":"demo","name":"PRL - HeroMiner","coin":"PRL","miner":"srbminer","algo":"pearlhash","pool":"sg.pearl.herominers.com:1200","wallet":"%WAL%.%WORKER_NAME%","wallet_id":"w1","password":"x","extra":"--disable-cpu"}]
J
cat > "$T/conf/data/wallets.json" <<'J'
[{"id":"w1","coin":"PRL","name":"ทดสอบ","address":"prl1qexampleexampleexampleexample"}]
J
echo '{"active_fs":"demo","host":"127.0.0.1","gpu_roles":{"05:00.0":"ai"}}' > "$T/conf/data/settings.json"
export RIG_FARM_OFFLINE=15 RIG_USB=1 RIG_CONF_DIR=$T/conf RIG_HIVE_DIR=$T/conf/hive-config RIG_DATA_DIR=$T/data RIG_LOG_DIR=$T/logs \
       RIG_MINERS_DIR=$T/miners RIG_RUN_INFO=$T/info.json RIG_NO_SYSTEM=1 PATH=$T/bin:$PATH FAKE_GPU_LOST=$T/gpu_lost
cd "$REPO"
python3 -m app.usb_setup
python3 - "$T" <<'P'
import re, sys
from pathlib import Path
from app import hiveconf
t = sys.argv[1]
w = hiveconf.read_conf(Path(f"{t}/conf/hive-config/rig.conf"))["WORKER_NAME"]
d = hiveconf.read_conf(Path(f"{t}/conf/dashboard.conf"))["RIG_NAME"]
assert re.fullmatch(r"rig-[0-9a-f]{4}", w) and d == w, (w, d)
print("auto name:", w, "(rig.conf = dashboard.conf)")
P
sed -i 's/^WEB_PASSWORD=.*/WEB_PASSWORD="citest"/; s/^RIG_NAME=.*/RIG_NAME="smoke rig!"/' "$T/conf/dashboard.conf"
python3 -m app.usb_setup                       # รอบสอง: ไม่นำเข้าซ้ำ + รหัส/ชื่อจาก dashboard.conf
python3 - "$T" <<'P'
import json, sys
t = sys.argv[1]
s = json.load(open(f"{t}/data/settings.json"))
assert s["host"] == "0.0.0.0" and s["web_password"] == "citest" and s["autostart_miner"] is True, s
assert s["active_fs"] == "demo" and s["gpu_roles"] == {}, s
import re
from app import hiveconf
from pathlib import Path
w = hiveconf.read_conf(Path(f"{t}/conf/hive-config/rig.conf"))["WORKER_NAME"]
assert w == "smoke-rig", w   # เว้นวรรค → "-" · ตัด ! ทิ้ง
print("name from dashboard.conf:", w)
assert json.load(open(f"{t}/data/flightsheets.json"))[0]["id"] == "demo"
print("usb_setup OK", {k: s[k] for k in ("host", "port", "active_fs", "autostart_miner")})
P
nohup python3 -m app.server --no-browser > "$T/server.log" 2>&1 &
echo $! > /tmp/rig-server.pid
# rig ปลอมในวง LAN: rig02 ประกาศตลอด · rig03 ประกาศครั้งเดียวแล้วหาย (ต้องขึ้นออฟไลน์)
nohup python3 - > "$T/peers.log" 2>&1 <<'P' &
import json, socket, time
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
def send(**kw):
    s.sendto(json.dumps({"magic": "rig-farm/1", "port": 8080, "platform": "usb", **kw}).encode(), ("127.0.0.1", 21551))
time.sleep(4)
send(id="peer03", worker="rig03", running=False, state="stopped", gpus=6, max_temp=48, power=95, uptime=900)
while True:
    send(id="peer02", worker="rig02", running=True, state="mining", hashrate=4.2e9, algo="pearlhash", coin="PRL",
         gpus=8, max_temp=71, power=1650, accepted=812, rejected=3, mining_for=7300, uptime=7400)
    time.sleep(3)
P
for i in $(seq 1 30); do curl -fsS -u x:citest http://127.0.0.1:8080/api/state -o /tmp/state.json && break; sleep 1; done
sleep 15   # autostart 8 วิ + เก็บสถิติ
curl -fsS -u x:citest http://127.0.0.1:8080/api/state -o /tmp/state.json
python3 - <<'P'
import json
s = json.load(open("/tmp/state.json"))
print("platform", s["rig"]["platform"], "running", s["miner"]["running"], "total", s["stats"]["total"],
      "gpus", [(g["index"], g["role"], g["hashrate"]) for g in s["gpus"]])
assert s["rig"]["platform"] == "usb"
assert s["miner"]["running"], "autostart ไม่ทำงาน"
assert s["stats"]["total"] > 0 and all(g["role"] == "mine" for g in s["gpus"])
P
sleep 8   # ให้ rig03 เงียบเกิน RIG_FARM_OFFLINE
curl -fsS -u x:citest http://127.0.0.1:8080/api/farm -o /tmp/farm.json
python3 - <<'P'
import json
f = json.load(open("/tmp/farm.json"))
rows = {r["worker"]: r for r in f["rows"]}
print("farm:", [(r["worker"], r["online"], r.get("state"), r.get("self")) for r in f["rows"]], "listening", f["listening"])
assert f["listening"], f
assert rows["rig02"]["online"] and rows["rig02"]["running"]
assert not rows["rig03"]["online"], "rig03 ต้องออฟไลน์"
assert sum(1 for r in f["rows"] if r.get("self")) == 1
P
# จับคู่กับเครื่องแม่: รับกุญแจครั้งเดียว · กุญแจใช้แทนรหัสผ่านได้ · ครั้งที่สองต้องปฏิเสธ
KEY=0123456789abcdef0123456789abcdef0123456789abcdef
r1=$(curl -s -o /dev/null -w '%{http_code}' -X POST -H 'X-Hive: 1' -H 'Content-Type: application/json' -d "{\"key\":\"$KEY\"}" http://127.0.0.1:8080/api/farm/pair)
r2=$(curl -s -o /dev/null -w '%{http_code}' -X POST -H 'X-Hive: 1' -H 'Content-Type: application/json' -d '{"key":"ffffffffffffffffffffffffffffffffffffffffffffffff"}' http://127.0.0.1:8080/api/farm/pair)
k1=$(curl -s -o /dev/null -w '%{http_code}' -H 'Host: 10.0.0.5' -H "X-Farm-Key: $KEY" http://127.0.0.1:8080/api/state)
k2=$(curl -s -o /dev/null -w '%{http_code}' -H 'Host: 10.0.0.5' -H "X-Farm-Key: ffffffffffffffffffffffffffffffffffffffffffffffff" http://127.0.0.1:8080/api/state)
echo "pair: first=$r1 second=$r2 · key ok=$k1 wrong=$k2"
[ "$r1" = 200 ] && [ "$r2" = 409 ] && [ "$k1" = 200 ] && [ "$k2" = 401 ]
grep -q "^FARM_KEY=\"$KEY\"" "$T/conf/dashboard.conf" && echo "FARM_KEY saved to dashboard.conf"
sleep 11
curl -fsS -u x:citest http://127.0.0.1:8080/api/farm | python3 -c "import json,sys,hashlib;f=json.load(sys.stdin);me=[r for r in f['rows'] if r.get('self')][0];want=hashlib.sha256(b'$KEY').hexdigest()[:10];print('beacon pair',me.get('pair'),'want',want);assert me.get('pair')==want"
curl -fsS -u x:citest http://127.0.0.1:8080/api/ai/pool?pool=sg.pearl.herominers.com:1200 | head -c 300; echo
# 31/12/2026: การ์ดหลุด 1 ใบ (Xid 79) → miner ตาย → ต้องซ่อนใบนั้นแล้วขุดต่อด้วยใบที่เหลือ + ประกาศให้เครื่องแม่รู้
#             การ์ดกลับมา → ขุดครบทุกใบเอง
lost_check() {   # $1 = lost | ok
  python3 - "$1" <<'P'
import base64, json, sys, urllib.request
def get(path):
    req = urllib.request.Request("http://127.0.0.1:8080" + path,
                                 headers={"Authorization": "Basic " + base64.b64encode(b"x:citest").decode()})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())
want = sys.argv[1]
s, log, farm = get("/api/state"), get("/api/log"), get("/api/farm")
me = [r for r in farm["rows"] if r.get("self")][0]
lines = log if isinstance(log, list) else log.get("log") or log.get("lines") or []
env = [l for l in lines if "CUDA_VISIBLE_DEVICES=" in l]
last_env = env[-1].split("CUDA_VISIBLE_DEVICES=", 1)[1].strip() if env else None
events = " | ".join(e["msg"] for e in s["events"][:15])
print(want, "running", s["miner"]["running"], "gpus", len(s["gpus"]), "env", last_env, "lost", me.get("lost"))
ok = s["miner"]["running"] and last_env is not None
if want == "lost":
    ok = ok and len(s["gpus"]) == 1 and last_env == "GPU-fake-3090-0000" and me.get("lost") and "การ์ดหลุด" in events
    lay = s.get("layout") or []   # แผนผัง: ใบที่หลุดยังอยู่ในช่องเดิม (ลำดับตาม PCI bus)
    ok = ok and [x["bus"] for x in lay] == ["05:00.0", "07:00.0"] and lay[1]["lost"] and lay[1]["name"] == "RTX 3060"
else:
    ok = ok and len(s["gpus"]) == 2 and last_env == "" and not me.get("lost") and "การ์ดกลับมา" in events
sys.exit(0 if ok else 1)
P
}
touch "$T/gpu_lost"
pkill -f "srbminer-9.9.9/SRBMiner-MULTI" || true
ok=0; for i in $(seq 1 20); do sleep 3; if lost_check lost; then ok=1; break; fi; done
[ $ok = 1 ] || { echo "GPU LOST: ไม่ได้ขุดต่อด้วยใบที่เหลือ"; tail -n 40 "$T/server.log"; exit 1; }
echo "GPU LOST OK: ซ่อนใบที่หลุดแล้วขุดต่อ"
rm -f "$T/gpu_lost"
ok=0; for i in $(seq 1 20); do sleep 3; if lost_check ok; then ok=1; break; fi; done
[ $ok = 1 ] || { echo "GPU BACK: ไม่กลับมาขุดครบทุกใบ"; tail -n 40 "$T/server.log"; exit 1; }
echo "GPU BACK OK: ขุดครบทุกใบ"
# อัปเดตจากเครื่องแม่ (OTA): ไฟล์ดี → ติดตั้ง · Python เสีย → ปฏิเสธทั้งชุด
python3 - "$KEY" <<'P'
import base64, json, sys, urllib.request
from pathlib import Path
sys.path.insert(0, ".")
from app import farmctl
key = sys.argv[1]
def post(files):
    req = urllib.request.Request("http://127.0.0.1:8080/api/system/update", method="POST",
        data=json.dumps({"files": files}).encode(), headers={"Content-Type": "application/json", "X-Hive": "1",
        "X-Farm-Key": key, "Host": "10.0.0.5"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r: return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read() or b"{}")
files = {k: base64.b64encode(v).decode() for k, v in farmctl.bundle_files(Path(".")).items()}
bad = dict(files); bad["app/zz.py"] = base64.b64encode(b"def (").decode()
c1, j1 = post(bad); c2, j2 = post(files)
print("OTA broken:", c1, j1.get("error", "")[:60], "| OTA good:", c2, j2)
assert c1 == 400 and c2 == 200 and j2.get("ok")
P
code=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8080/api/state -H 'Host: 10.0.0.5')
echo "ไม่มีรหัสผ่าน (จาก LAN) → $code"; [ "$code" = 401 ]
cat "$T/server.log" | tail -n 20
echo "APP SMOKE OK"
