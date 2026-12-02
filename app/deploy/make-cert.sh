#!/usr/bin/env bash
# Self-signed TLS cert for Beni Local:
# SANs (Safari validates wss:// separately and needs them), serverAuth EKU, CA:TRUE so it can be
# trusted directly on a phone, and <=825 days (Apple rejects longer).
set -euo pipefail
cd "$(dirname "$0")"
env_val() { sed -n "s/^$1=\([^ #]*\).*/\1/p" .env 2>/dev/null; }     # from ./.env unless set in the shell
HOST=${BENI_HOSTNAME:-$(env_val BENI_HOSTNAME)}; HOST=${HOST:-beni-local.home.arpa}
SHORT=${HOST%%.*}
IP=${BENI_HOST_IP:-$(env_val BENI_HOST_IP)}; IP=${IP:-192.168.1.50}
mkdir -p tls
openssl req -x509 -nodes -newkey rsa:2048 -sha256 -days 800 \
  -keyout tls/key.pem -out tls/cert.pem \
  -subj "/O=Beni Local/CN=${HOST}" \
  -addext "subjectAltName=DNS:${HOST},DNS:${SHORT},IP:${IP}" \
  -addext "extendedKeyUsage=serverAuth" -addext "basicConstraints=critical,CA:TRUE" \
  -addext "nameConstraints=critical,permitted;DNS:${HOST},permitted;DNS:${SHORT},permitted;IP:${IP}/255.255.255.255"
# nameConstraints: the devices trust this as a root, so its key must not be able to vouch for any other name
chmod 644 tls/cert.pem
chmod 600 tls/key.pem            # nginx's master process (root) reads it
openssl x509 -in tls/cert.pem -noout -subject -ext subjectAltName -enddate
echo "Trust tls/cert.pem on each client (phone/desktop) before installing the PWA."
