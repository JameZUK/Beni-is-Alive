# Deploying Beni Local

Four containers: `beni-gateway` (API + PWA + brain), `beni-authelia` (login), `beni-go2rtc` (WebRTC live
video) and `beni-proxy` (nginx, HTTPS on `:3001`, private LAN only).

New here? The [quick start](../../docs/quick-start.md) walks through a first setup on one machine. Every
setting is in [configuration.md](../../docs/configuration.md); Claude and voice in
[ai-and-voice.md](../../docs/ai-and-voice.md). This page adds the details and the remote-container workflow.

Run it on any Linux host on the same LAN as Beni (a VM or an LXC container works well). To deploy this
directory to a remote container:

```sh
./push-lxc.sh              # build the PWA, push, rebuild the gateway (refuses while Beni stands / is driven)
./push-lxc.sh --all        # also apply compose / nginx / go2rtc changes
```

Set `BENI_LXC_HOST` (default `root@beni-local.home.arpa`) to your container, and `BENI_BUILD_CONTEXT=./src` in
the container's `.env` (the script pushes the source there). The container keeps its own
`.env`, `authelia/`, `data/` and `/srv/beni-local/secrets` (pairing identity, Anthropic key); nothing the
script pushes overwrites them.

**Beni accepts ONE app session.** Run only one gateway against a given Beni at a time.

## One-off setup

1. **Pairing identity.** Skip this if you onboard Beni with the Android app: the gateway then uses the
   pairing the app shares with it. Otherwise `scripts/beni/beni_secure_pair.py` writes it as `.beni_pair.json`
   (it holds a private key, so keep it 0600); set `BENI_PAIR_FILE_HOST` in `.env` to it:
   ```sh
   install -d -m 700 ~/.config/beni-gateway
   cp /path/to/pair.json ~/.config/beni-gateway/pair.json && chmod 600 ~/.config/beni-gateway/pair.json
   ```
2. **Config:** `cp .env.example .env` (no secrets in it), then set your host names, paths and Beni's
   serial number (`BENI_SN`; `.env.example` shows how to read it from Beni).
3. **TLS:** `./make-cert.sh` → `tls/cert.pem` + `tls/key.pem` (SANs, serverAuth, CA:TRUE, 800 days).
   Trust `tls/cert.pem` on every client **before** installing the PWA — Safari checks `wss://`
   separately and service workers need a trusted cert:
   - Android: Settings → Security → Encryption & credentials → Install a certificate → CA certificate.
   - iOS: AirDrop/mail the cert, install the profile, then Settings → General → About → Certificate
     Trust Settings → enable it.
   - macOS: `sudo security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain tls/cert.pem`
4. **Authelia:** `./init-authelia.sh` (random secrets). Create a login with `./add-user.sh <name>`
   (prompts, argon2id). Authelia refuses to start until a users file exists (otherwise it would generate
   a demo account). The manual way:
   ```sh
   docker run --rm -it authelia/authelia:4.39 authelia crypto hash generate argon2
   ```
   ```yaml
   users:
     alice:
       displayname: 'Alice'
       password: '<the $argon2id$… hash>'
   ```
   `chmod 600 authelia/users_database.yml`. You can also reuse an existing Authelia users file.
5. **Build the PWA:** `cd ../web && npm ci && npm run build` (creates `app/web/dist`, baked into the image).
6. **Start:** `docker compose up -d --build`, then `docker compose logs -f gateway`.

Simulator instead of the real Beni: `BENI_GATEWAY_MODE=sim docker compose up -d`.

## Claude Code (MCP)

From `app/gateway`:

```sh
claude mcp add beni --env BENI_GATEWAY_URL=http://127.0.0.1:8770 -- "$PWD/.venv/bin/python" -m beni_mcp
```

Or over HTTP on the LAN: `python -m beni_mcp --http --host 127.0.0.1 --port 8771` (Streamable HTTP at `/mcp`).

Tools: `beni_status`, `beni_look` (a photo), `beni_device_info`, `beni_list_commands`, `beni_query` (read-only),
`beni_command` (the gateway still demands `confirm` for destructive commands), `beni_record`, `beni_track`,
`beni_horn`, `beni_pre_record`, `beni_intercom`, `beni_body` (stand / sit / e-stop), `beni_stunt`, `beni_drive`,
`beni_sound`, `beni_stream`, `beni_list_streams`, `beni_events`, `beni_reconnect`.

## Checks

```sh
curl -sk https://<your-host>:3001/manifest.webmanifest | head -c 200   # PWA metadata, no login
curl -s http://127.0.0.1:8770/api/health                                # gateway (host only)
curl -s http://127.0.0.1:8770/api/link | python3 -m json.tool | head
```

## Gotchas

- **Manifest without cookies:** browsers fetch the web-app manifest without credentials; nginx
  exempts `/manifest.webmanifest` and `/icons/*` from Authelia, otherwise "Install app" fails.
- **Gateway port** is 8770 (8765 often clashes with other local services).
- **Beni's DNS name:** give Beni a DHCP reservation and a name (e.g. `beni` → `192.168.1.50`). Until
  `beni.home.arpa` resolves, the gateway falls back to `host-192-168-1-50.home.arpa`, then the IP.
  Set these in `BENI_HOSTS`.
- **Self-signed cert + WebSockets:** browsers refuse `wss://` to an untrusted cert even after the page's
  warning is accepted (close 1006, "Gateway unreachable"). Use a cert your clients trust.
