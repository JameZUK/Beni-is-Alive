"""Run the gateway: `python -m server` (from app/gateway, with the venv)."""
import uvicorn

from server.app import create_app
from server.config import Config

if __name__ == "__main__":
    cfg = Config()
    uvicorn.run(create_app(cfg), host=cfg.bind, port=cfg.port, log_level="info", ws_ping_interval=20)
