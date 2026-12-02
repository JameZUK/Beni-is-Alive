#!/usr/bin/env bash
# Create ./authelia/configuration.yml with fresh random secrets (no user passwords involved).
# Users: add them yourself to ./authelia/users_database.yml — see README.md.
set -euo pipefail
cd "$(dirname "$0")"
umask 077
if [ -e authelia/configuration.yml ]; then
  echo "authelia/configuration.yml already exists; not overwriting"; exit 0
fi
HOST=${BENI_HOSTNAME:-$(sed -n 's/^BENI_HOSTNAME=\([^ #]*\).*/\1/p' .env 2>/dev/null)}
HOST=${HOST:-beni-local.home.arpa}
sed "s/beni-local\.home\.arpa/$HOST/g" authelia/configuration.yml.example > authelia/configuration.yml
for _ in 1 2 3; do
  sed -i "0,/'CHANGE_ME'/s//'$(openssl rand -hex 32)'/" authelia/configuration.yml
done
if grep -q "'CHANGE_ME'" authelia/configuration.yml; then echo "secrets not all replaced"; exit 1; fi
echo "wrote authelia/configuration.yml for $HOST (mode 600)"
