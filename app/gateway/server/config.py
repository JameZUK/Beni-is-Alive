"""Gateway configuration from environment variables (no secrets are ever returned by the API)."""
from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field


def _list(v: str) -> list[str]:
    return [x.strip() for x in v.split(",") if x.strip()]


@dataclass
class Config:
    mode: str = os.environ.get("BENI_GATEWAY_MODE", "live")              # live | sim
    beni_hosts: list[str] = field(default_factory=lambda: _list(os.environ.get(
        "BENI_HOSTS", "beni.home.arpa,host-192-168-1-50.home.arpa,192.168.1.50")))
    beni_port: int = int(os.environ.get("BENI_PORT", "9007"))
    beni_sn: str = os.environ.get("BENI_SN", "RAARDXXXXXXXXXXX")
    pair_file: str = os.environ.get("BENI_PAIR_FILE", os.path.expanduser("~/.config/beni-gateway/pair.json"))
    data_dir: str = os.environ.get("BENI_DATA_DIR", os.path.expanduser("~/.local/share/beni-gateway"))
    bind: str = os.environ.get("BENI_GATEWAY_BIND", "127.0.0.1")
    port: int = int(os.environ.get("BENI_GATEWAY_PORT", "8770"))   # 8765 often clashes with other local services
    web_dist: str = os.environ.get("BENI_WEB_DIST", os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", "..", "web", "dist"))
    # Serve the shared onboarding bundle (Beni's pairing + hotspot creds) so enrolled phones onboard Beni
    # WITHOUT their own BLE pairing. NB this returns a pairing PRIVATE KEY via the API (gated by Authelia/TLS);
    # unlike the rest of the gateway it does expose a secret. Set BENI_ONBOARD_SHARE=0 to disable.
    # Hand the brain's Claude key to the Android app for away mode (GET /api/pocket/claude-key, behind Authelia).
    share_claude_key: bool = os.environ.get("BENI_SHARE_CLAUDE_KEY", "1").lower() not in ("0", "false", "no", "")
    # The phone's away mode: a per-start token every request must carry (server/app.py AccessToken). Never exposed.
    access_token: str = os.environ.get("BENI_ACCESS_TOKEN", "")
    onboard_share: bool = os.environ.get("BENI_ONBOARD_SHARE", "1").lower() not in ("0", "false", "no", "")

    def public(self) -> dict:
        d = asdict(self)
        d["pair_file_present"] = os.path.exists(self.pair_file)
        d.pop("pair_file")                       # path to a private key: not exposed
        d.pop("access_token")
        return d
