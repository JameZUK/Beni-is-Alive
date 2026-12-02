#!/usr/bin/env bash
# Rebuild + restart the gateway container, but NEVER while someone is driving Beni: a restart drops the
# drive session mid-stand (Beni then e-stops itself, standing). 2026-11-17: twice redeployed under a drive.
#   ./redeploy-gateway.sh           refuse if the drive is armed/paused or Beni stands
#   ./redeploy-gateway.sh --force   redeploy anyway (only when you know Beni is folded / nobody drives)
# The image is built first (minutes when requirements change), then the drive is checked, then the container
# is swapped: the check is fresh at the moment it matters. A failed build deploys nothing and exits non-zero.
set -euo pipefail
cd "$(dirname "$0")"

if ! out=$(docker compose build gateway 2>&1); then
    printf '%s\n' "$out" | tail -40 >&2
    echo "build failed: nothing deployed" >&2
    exit 1
fi

# value of a JSON field from the running gateway: the value, "down" (not running: fine to deploy), "none" (an
# HTTP error such as 404: no data yet) or "noanswer" (it didn't answer in time: busy, so maybe driving)
check() {
    local body rc=0
    body=$(curl -sf --max-time 3 "$1") || rc=$?
    case $rc in
        0) printf '%s' "$body" | python3 -c "import sys,json; d=json.load(sys.stdin); print($2)" 2>/dev/null || echo noanswer ;;
        7) echo down ;;
        22) echo none ;;
        *) echo noanswer ;;
    esac
}
state=$(check http://127.0.0.1:8770/api/drive 'd["state"]')
robot=$(check http://127.0.0.1:8770/api/state/status/robot/status '(d.get("value") or {}).get("robotState")')
if [ "${1:-}" != "--force" ]; then
    if [ "$state" = armed ] || [ "$state" = paused ] || [ "$robot" = 1 ] || [ "$robot" = 3 ] \
        || [ "$state" = noanswer ] || [ "$robot" = noanswer ]; then
        echo "refusing: drive=$state robotState=$robot (Beni is standing / being driven, or the gateway is not answering). Ask first, or --force." >&2
        exit 3
    fi
fi

if ! out=$(docker compose up -d --no-build gateway 2>&1); then
    printf '%s\n' "$out" >&2
    echo "restart failed" >&2
    exit 1
fi
printf '%s\n' "$out" | grep -E "Started|Recreated|Running" || true
s=""
for _ in $(seq 1 40); do
    s=$(curl -sf --max-time 2 http://127.0.0.1:8770/api/link | python3 -c 'import sys,json; print(json.load(sys.stdin)["state"])' 2>/dev/null || true)
    [ "$s" = ready ] && break
    sleep 1
done
echo "gateway link: ${s:-down}"
