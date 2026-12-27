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
export RIG_USB=1 RIG_CONF_DIR=$T/conf RIG_HIVE_DIR=$T/conf/hive-config RIG_DATA_DIR=$T/data RIG_LOG_DIR=$T/logs \
       RIG_MINERS_DIR=$T/miners RIG_RUN_INFO=$T/info.json RIG_NO_SYSTEM=1 PATH=$T/bin:$PATH
cd "$REPO"
python3 -m app.usb_setup
sed -i 's/^WEB_PASSWORD=.*/WEB_PASSWORD="citest"/' "$T/conf/dashboard.conf"
python3 -m app.usb_setup                       # รอบสอง: ไม่นำเข้าซ้ำ + ใช้รหัสจาก dashboard.conf
python3 - "$T" <<'P'
import json, sys
t = sys.argv[1]
s = json.load(open(f"{t}/data/settings.json"))
assert s["host"] == "0.0.0.0" and s["web_password"] == "citest" and s["autostart_miner"] is True, s
assert s["active_fs"] == "demo" and s["gpu_roles"] == {}, s
assert json.load(open(f"{t}/data/flightsheets.json"))[0]["id"] == "demo"
print("usb_setup OK", {k: s[k] for k in ("host", "port", "active_fs", "autostart_miner")})
P
nohup python3 -m app.server --no-browser > "$T/server.log" 2>&1 &
echo $! > /tmp/rig-server.pid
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
code=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8080/api/state -H 'Host: 10.0.0.5')
echo "ไม่มีรหัสผ่าน (จาก LAN) → $code"; [ "$code" = 401 ]
cat "$T/server.log" | tail -n 20
echo "APP SMOKE OK"
