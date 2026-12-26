import json
from pathlib import Path

RANK = json.loads((Path(__file__).resolve().parent.parent / "data" / "popularity.json").read_text())["rank"]


def stream_links(movie, config):
    providers = movie.get("providers", {})
    offers = providers.get(config.region) or providers.get("US", [])
    offers = sorted(offers, key=lambda offer: RANK.get(offer["id"], 0), reverse=True)
    return [{"name": o["name"], "title": o["name"], "url": o["url"]} for o in offers[: config.max_links]]
