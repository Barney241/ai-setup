import base64
import json
from dataclasses import asdict, dataclass

DEFAULT_LINKS = 20


def clamp_links(value):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return DEFAULT_LINKS
    return min(50, max(1, number))


@dataclass(frozen=True)
class Config:
    region: str = "US"
    language: str = "en"
    show_trailers: bool = True
    max_links: int = DEFAULT_LINKS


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
        max_links=clamp_links(data.get("max_links", DEFAULT_LINKS)),
    )


def install_url(base, config):
    return f"{base.rstrip('/')}/{encode(config)}/manifest.json"
