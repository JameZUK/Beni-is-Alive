#!/usr/bin/env bash
# Add (or replace) an Authelia login for Beni Local. Run it YOURSELF in a terminal: Authelia's own argon2id
# tool asks for the password (no echo, confirmed twice), and only the hash is written to
# ./authelia/users_database.yml (mode 600). The password never touches disk or a command line.
# ./authelia is owned by root (the container chowns it), so reads/writes go through the Authelia image.
#   ./add-user.sh alice "Alice"
set -euo pipefail
cd "$(dirname "$0")"
user=${1:?usage: $0 <username> [display name]}
display=${2:-$user}
[[ "$user" =~ ^[a-z0-9_]+$ ]] || { echo "username: lowercase letters, digits, _"; exit 1; }
[ "$user" != "authelia" ] || { echo "pick another name (authelia is the demo account name)"; exit 1; }
IMG=authelia/authelia:4.39
[ -t 0 ] && [ -e /dev/tty ] || { echo "run this in a terminal: Authelia asks for the password itself"; exit 1; }
echo "Authelia now asks for the password for $user (twice; at least 10 characters, please). It is typed into"
echo "Authelia's own prompt in the container, so it never appears on a command line or in a file."
# -it: Authelia reads it from the terminal. Its prompts reach the screen through tee; only "Digest:" is kept.
hash=$(docker run --rm -it "$IMG" authelia crypto hash generate argon2 | tee /dev/tty | tr -d '\r' \
        | sed -n 's/^Digest: //p')
[ -n "$hash" ] || { echo "hashing failed"; exit 1; }
existing=$(docker run --rm -v "$PWD/authelia:/config" --entrypoint sh "$IMG" -c 'cat /config/users_database.yml 2>/dev/null || true')
# The users file arrives on stdin and the script is a quoted heredoc: nothing in it (or in the display name)
# is ever pasted into code. Each user's other settings (groups lists, email...) are kept line for line.
new=$(printf '%s' "$existing" | python3 - "$user" "$display" "$hash" <<'PY'
import sys
user, display, h = sys.argv[1:4]
blocks, order, cur = {}, [], None
for l in sys.stdin.read().splitlines():
    s = l.strip()
    if l.startswith("  ") and not l.startswith("   ") and s.endswith(":") and not s.startswith("-"):
        cur = s[:-1]
        order.append(cur)
        blocks[cur] = []
    elif cur is not None and (l.startswith("   ") or not s):
        blocks[cur].append(l)
blocks.pop("authelia", None)                    # never keep the generated demo account
order = [u for u in order if u != "authelia"]
keep = [l for l in blocks.get(user, []) if l.strip() and not l.strip().startswith(("displayname:", "password:"))]
blocks[user] = ["    displayname: '%s'" % display.replace("'", "''"), "    password: '%s'" % h] + keep
if user not in order:
    order.append(user)
out = ["users:"]
for u in order:
    out.append("  %s:" % u)
    out += [l for l in blocks[u] if l.strip()]
print("\n".join(out))
PY
)
printf '%s\n' "$new" | docker run --rm -i -v "$PWD/authelia:/config" --entrypoint sh "$IMG" \
  -c 'umask 077; cat > /config/users_database.yml.tmp && mv /config/users_database.yml.tmp /config/users_database.yml'
echo "wrote authelia/users_database.yml for '$user'. Start/restart: docker compose up -d"
