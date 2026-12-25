import base64
import json
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Config:
    region: str = "US"
    language: str = "en"
    show_trailers: bool = True


def encode(config):
    raw = json.dumps(asdict(config), separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode(token):
    if not token:
        return Config()
    padded = token + "=" * (-len(token) % 4)
    data = json.loads(base64.urlsafe_b64decode(padded))
    return Config(
        region=data.get("region", "US"),
        language=data.get("language", "en"),
        show_trailers=data.get("show_trailers", True),
    )


def install_url(base, config):
    return f"{base.rstrip('/')}/{encode(config)}/manifest.json"
