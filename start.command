#!/usr/bin/env zsh
set -e
cd "$(dirname "$0")"

DETECT_OUT=$(python3 - <<'EOF'
import json
import socket
import urllib.request

for port in range(18765, 18786):
    # 1. 先检查是否已有本系统在运行
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=0.4) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode("utf-8"))
                if data.get("app") == "google-family-crm":
                    print(f"RUNNING {port}")
                    raise SystemExit(0)
    except SystemExit:
        raise
    except Exception:
        pass

    # 2. 检查端口是否被其他程序占用
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.3):
            continue
    except OSError:
        pass

    # 3. 确认可绑定
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", port))
        print(f"FREE {port}")
        raise SystemExit(0)
    except OSError:
        continue
    finally:
        s.close()

print("NONE 0")
EOF
)

STATE="${DETECT_OUT%% *}"
PORT="${DETECT_OUT##* }"

if [[ "$STATE" == "NONE" ]]; then
  echo "错误：18765-18785 端口均被占用，请手动指定端口运行：python3 server.py --port 28765"
  exit 1
fi

URL="http://127.0.0.1:${PORT}"

if [[ "$STATE" == "RUNNING" ]]; then
  echo "服务已在运行中：${URL}"
  open "${URL}"
  exit 0
fi

echo "正在启动谷歌家庭组客户管理系统（${URL}）..."
(
  python3 - "$PORT" <<'EOF'
import json
import sys
import time
import urllib.request

port = sys.argv[1]
health_url = f"http://127.0.0.1:{port}/api/health"
for _ in range(30):
    try:
        with urllib.request.urlopen(health_url, timeout=0.3) as resp:
            if resp.status == 200 and json.loads(resp.read().decode("utf-8")).get("app") == "google-family-crm":
                break
    except Exception:
        time.sleep(0.2)
EOF
  open "${URL}"
) &
exec python3 server.py --port "${PORT}"
