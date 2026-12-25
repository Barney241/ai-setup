import json
from pathlib import Path

RANK = json.loads((Path(__file__).resolve().parent.parent / "data" / "popularity.json").read_text())["rank"]


def stream_links(movie, config):
    providers = movie.get("providers", {})
    region = config.region if providers.get(config.region) else "US"
    offers = sorted(providers.get(region, []), key=lambda offer: RANK.get(offer["id"], float("inf")))
    return [
        {"name": offer["name"], "title": f"{offer['name']} ({region})", "url": offer["url"]}
        for offer in offers[: config.max_links]
    ]
