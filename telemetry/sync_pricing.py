#!/usr/bin/env python3
import argparse
import json
import os
import re
import sys
import urllib.parse
import urllib.request

OPENROUTER_URL = "https://openrouter.ai/api/v1/models"
DEFAULT_CLICKHOUSE_URL = "http://127.0.0.1:8123"

FALLBACK_RATES = {
    "gemini-4-neon": (3.0, 0.15, 0.0833, 15.0),
    "gemini-4-argon": (4.0, 0.2, 0.375, 20.0),
    "gemini-4-carbon": (4.0, 0.2, 0.375, 20.0),
    "gemini-4-hydrogen": (1.5, 0.075, 0.0833, 7.5),
    "gpt-6.2-sol": (2.0, 0.1, 2.5, 10.0),
    "gpt-6.1-sol": (2.0, 0.1, 2.5, 10.0),
    "gpt-6-sol": (2.0, 0.2, 2.5, 10.0),
    "gpt-6-luna": (0.1, 0.01, 0.125, 0.5),
    "gpt-5.6-luna": (0.2, 0.02, 0.25, 1.2),
    "claude-opus-5.5": (4.0, 0.2, 5.0, 20.0),
    "claude-sonnet-5.5": (2.0, 0.1, 2.5, 10.0),
    "claude-haiku-5.5": (0.1, 0.01, 0.125, 0.5),
    "claude-fable-5.2": (8.0, 0.2, 10.0, 40.0),
}

HARNESS_ALIASES = {
    "codex-auto-review": ("gpt-6.1-sol", "gpt-6.2-sol"),
}


def parse_per_million(pricing, key):
    raw = pricing.get(key)
    if raw in (None, ""):
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    if val < 0:
        return None
    return round(val * 1_000_000.0, 6)


def fetch_openrouter_models():
    req = urllib.request.Request(
        OPENROUTER_URL,
        headers={"User-Agent": "ai-setup-pricing/1.0", "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    return payload.get("data") or []


def build_rows(models):
    rows_by_key = {}

    def put(model_key, rates, source, overwrite=False):
        key = model_key.strip().lower()
        if not key:
            return
        if not overwrite and key in rows_by_key:
            return
        in_m, cr_m, cw_m, out_m = rates
        rows_by_key[key] = {
            "model": key,
            "input_per_m": in_m,
            "cached_per_m": cr_m,
            "cache_write_per_m": cw_m,
            "output_per_m": out_m,
            "source": source,
        }

    for entry in models:
        mid = str(entry.get("id") or "").strip().lower()
        if not mid or mid.startswith("~") or ":" in mid:
            continue
        pricing = entry.get("pricing") or {}
        in_m = parse_per_million(pricing, "prompt")
        out_m = parse_per_million(pricing, "completion")
        if in_m is None or out_m is None or (in_m == 0 and out_m == 0):
            continue
        cr_m = parse_per_million(pricing, "input_cache_read")
        if cr_m is None:
            cr_m = round(in_m * 0.1, 6)
        cw_m = parse_per_million(pricing, "input_cache_write")
        if cw_m is None:
            cw_m = round(in_m * (1.25 if mid.startswith("anthropic/") else 1.0), 6)
        rates = (in_m, cr_m, cw_m, out_m)
        put(mid, rates, "openrouter", overwrite=True)
        if "/" in mid:
            slug = mid.split("/", 1)[1]
            put(slug, rates, "openrouter", overwrite=True)
            hyphenated = re.sub(r"(\d)\.(\d)", r"\1-\2", slug)
            if hyphenated != slug:
                put(hyphenated, rates, "openrouter", overwrite=False)

    for key, rates in FALLBACK_RATES.items():
        put(key, rates, "fallback", overwrite=False)
        hyphenated = re.sub(r"(\d)\.(\d)", r"\1-\2", key)
        if hyphenated != key:
            put(hyphenated, rates, "fallback", overwrite=False)

    for alias, candidates in HARNESS_ALIASES.items():
        for target in candidates:
            if target in rows_by_key:
                src = rows_by_key[target]
                put(
                    alias,
                    (src["input_per_m"], src["cached_per_m"], src["cache_write_per_m"], src["output_per_m"]),
                    src["source"],
                    overwrite=True,
                )
                break

    return list(rows_by_key.values())


def insert_clickhouse(ch_url, rows):
    if not rows:
        return
    body = "\n".join(json.dumps(row, separators=(",", ":")) for row in rows).encode("utf-8")
    query = urllib.parse.urlencode({"query": "INSERT INTO ai.model_pricing FORMAT JSONEachRow"})
    req = urllib.request.Request(
        f"{ch_url.rstrip('/')}/?{query}",
        data=body,
        headers={"Content-Type": "application/x-ndjson"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        resp.read()


def main():
    parser = argparse.ArgumentParser(description="Sync live OpenRouter model pricing into ClickHouse ai.model_pricing.")
    parser.add_argument("--clickhouse-url", default=os.environ.get("CLICKHOUSE_URL", DEFAULT_CLICKHOUSE_URL))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    models = []
    source_note = "openrouter"
    try:
        models = fetch_openrouter_models()
    except Exception as exc:
        source_note = f"fallback-only ({exc})"

    rows = build_rows(models)
    if args.dry_run:
        print(f"Prepared {len(rows)} pricing rows ({source_note})")
        sample = ("gemini-4-neon", "gemini-4-argon", "gemini-4-hydrogen", "gpt-6.1-sol", "gpt-6.2-sol", "codex-auto-review", "claude-opus-5-5")
        by_key = {r["model"]: r for r in rows}
        for k in sample:
            r = by_key.get(k)
            if r:
                print(f"  {k:22s} in={r['input_per_m']} cr={r['cached_per_m']} cw={r['cache_write_per_m']} out={r['output_per_m']} ({r['source']})")
        return 0

    insert_clickhouse(args.clickhouse_url, rows)
    print(f"Synced {len(rows)} model pricing rows into ai.model_pricing ({source_note})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
