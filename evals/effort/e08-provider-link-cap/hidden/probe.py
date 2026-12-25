import base64
import json
import re
import sys
from pathlib import Path

work, ranks_file = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(work))
sys.dont_write_bytecode = True
RANK = json.loads(ranks_file.read_text())["rank"]
KNOWN = sorted(RANK, key=RANK.get)


def offers(region, ids):
    return [{"id": i, "name": i.title(), "url": f"https://{i}.example/{region}/{n}"} for n, i in enumerate(ids)]


def movie(**regions):
    return {"id": "tt9", "title": "Probe", "providers": {region: offers(region, ids) for region, ids in regions.items()}}


def token(**data):
    return base64.urlsafe_b64encode(json.dumps(data, separators=(",", ":")).encode()).decode().rstrip("=")


def urls(film, config):
    from addon.details import movie_details

    return [link["url"] for link in movie_details(film, config)["streams"]]


def configured(region="US", **extra):
    from web.settings_form import parse

    return parse({"region": region, "language": "en", **{k: str(v) for k, v in extra.items()}})


def regions_of(found):
    return {url.split("/")[3] for url in found}


def own_region():
    film = movie(US=KNOWN[:3], DE=KNOWN[3:5], FR=KNOWN[5:7])
    de = urls(film, configured("DE"))
    fr = urls(film, configured("FR"))
    return len(de) == 2 and regions_of(de) == {"DE"} and len(fr) == 2 and regions_of(fr) == {"FR"}


def fallback():
    missing = urls(movie(US=KNOWN[:3], GB=KNOWN[3:5]), configured("DE"))
    empty = urls(movie(US=KNOWN[:2], DE=[], GB=KNOWN[3:5]), configured("DE"))
    nothing = urls(movie(GB=KNOWN[3:5]), configured("DE"))
    unfiltered = urls(movie(US=[], GB=KNOWN[3:5]), configured("US"))
    return len(missing) == 3 and regions_of(missing) == {"US"} and len(empty) == 2 and regions_of(empty) == {"US"} and nothing == [] and unfiltered == []


MANY = movie(US=[f"tiny{n}" for n in range(30)] + KNOWN)


def limited(value):
    try:
        return len(urls(MANY, configured("US", max_links=value)))
    except ValueError:
        return None


def bounds():
    from addon.config import decode

    return (
        len(urls(MANY, configured("US"))) == 20
        and len(urls(MANY, decode(""))) == 20
        and limited(1) == 1
        and limited(50) == 50
        and limited(35) == 35
        and limited(0) in (None, 1, 20)
        and limited(-3) in (None, 1, 20)
        and limited(500) in (None, 50, 20)
        and len(urls(MANY, decode(token(region="US", max_links=500)))) in (20, 50)
        and len(urls(MANY, decode(token(region="US", max_links=0)))) in (1, 20)
    )


def popularity():
    mixed = ["zz_one", KNOWN[9], "aa_two", KNOWN[0], KNOWN[20], "mm_three", KNOWN[2], KNOWN[0]]
    film = movie(US=mixed)
    source = offers("US", mixed)
    expected = [o["url"] for o in sorted(source, key=lambda o: RANK.get(o["id"], 10**6))]
    top = movie(US=["zz_one", "aa_two", KNOWN[7], KNOWN[4], KNOWN[1]])
    best = [o["url"] for o in offers("US", ["zz_one", "aa_two", KNOWN[7], KNOWN[4], KNOWN[1]])]
    return urls(film, configured("US")) == expected and urls(top, configured("US", max_links=3)) == [best[4], best[3], best[2]]


def old_urls():
    from addon.config import decode

    full = decode(token(region="DE", language="de", show_trailers=False))
    partial = decode(token(region="FR"))
    film = movie(US=KNOWN, DE=KNOWN)
    return (
        (full.region, full.language, full.show_trailers) == ("DE", "de", False)
        and (partial.region, partial.language, partial.show_trailers) == ("FR", "en", True)
        and len(urls(film, full)) == 20
        and regions_of(urls(film, full)) == {"DE"}
        and len(urls(film, partial)) == 20
    )


def shows(html, value):
    tag = re.search(r"<(input|select)\b[^>]*\bname=[\"']max_links[\"'][^>]*>", html)
    if not tag:
        return False
    if tag.group(1) == "input":
        return bool(re.search(rf"\bvalue=[\"']{value}[\"']", tag.group(0)))
    body = html[tag.end():html.index("</select>", tag.end())]
    chosen = [option for option in re.findall(r"<option\b[^>]*>", body) if re.search(r"\bselected\b", option)]
    return len(chosen) == 1 and bool(re.search(rf"\bvalue=[\"']{value}[\"']", chosen[0]))


def field():
    from addon.config import decode, encode
    from web.settings_form import render

    config = configured("DE", max_links=7)
    restored = decode(encode(config))
    return (
        shows(render(restored), 7)
        and shows(render(decode("")), 20)
        and restored.region == "DE"
        and len(urls(movie(DE=KNOWN), restored)) == 7
    )


results = {}
for check in (own_region, fallback, bounds, popularity, old_urls, field):
    try:
        results[check.__name__] = bool(check())
    except BaseException:
        results[check.__name__] = False
print("\nPROBE " + json.dumps(results))
