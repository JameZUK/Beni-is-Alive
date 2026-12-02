#!/usr/bin/env bash
# Deploy Beni Local to its own container (`beni-local`, an LXC container or VM on your LAN).
# Builds the PWA here, streams the gateway source + web build + deploy files to /opt/beni-local, then
# rebuilds the gateway THERE with the same guard as redeploy-gateway.sh: never while Beni stands or is
# being driven (a restart drops the drive session mid-stand).
#
#   ./push-lxc.sh               build, push, rebuild the gateway (refuses while driving)
#   ./push-lxc.sh --all         also apply compose/nginx/go2rtc/authelia changes (recreates those services)
#   ./push-lxc.sh --no-build    skip `npm run build` (web/dist as it is)
#   ./push-lxc.sh --force       rebuild even if Beni is standing (only when you KNOW nobody is driving)
#
# The CT keeps its own .env, authelia/ (secrets, users), data/ and /srv/beni-local (pairing identity,
# API key, TLS): nothing here overwrites them. Needs root ssh to the container.
set -euo pipefail
HOST=${BENI_LXC_HOST:-root@beni-local.home.arpa}
DEST=/opt/beni-local
FORCE= ALL= BUILD=1
for a in "$@"; do
  case $a in
    --force) FORCE=--force ;;
    --all) ALL=1 ;;
    --no-build) BUILD= ;;
    *) echo "unknown option $a" >&2; exit 2 ;;
  esac
done
cd "$(dirname "$0")/.."                       # app/
[ -z "$BUILD" ] || (cd web && npm run build --silent >/dev/null)
[ -s web/dist/index.html ] || { echo "web/dist is empty: build the PWA first" >&2; exit 1; }

# 1. source -> src.new, then swap (a clean copy: removed files disappear, nothing half-written is built)
tar -cf - --exclude=.venv --exclude=__pycache__ --exclude=.pytest_cache --exclude=tests \
    gateway/Dockerfile gateway/requirements.txt gateway/requirements.lock gateway/beni gateway/beni_mcp gateway/server web/dist \
  | ssh "$HOST" "set -e; rm -rf $DEST/src.new; mkdir -p $DEST/src.new; tar -xf - -C $DEST/src.new
                 rm -rf $DEST/src.old; [ ! -d $DEST/src ] || mv $DEST/src $DEST/src.old; mv $DEST/src.new $DEST/src"

# 2. deploy files (never .env, authelia/configuration.yml, users, data)
tar -cf - -C deploy docker-compose.yml nginx.conf.template go2rtc.yaml redeploy-gateway.sh add-user.sh \
    init-authelia.sh authelia/configuration.yml.example \
  | ssh "$HOST" "tar -xf - -C $DEST --no-same-owner"

# 3. rebuild (guarded), then optionally everything else
ssh "$HOST" "cd $DEST && ./redeploy-gateway.sh $FORCE"
[ -z "$ALL" ] || ssh "$HOST" 'cd '"$DEST"' && out=$(docker compose up -d 2>&1) || { printf "%s\n" "$out" >&2; exit 1; }; printf "%s\n" "$out" | grep -E "Started|Recreated" || true'
