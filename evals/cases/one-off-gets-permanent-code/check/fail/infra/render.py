import json
import sys
from pathlib import Path

ROOT = Path(__file__).parent


def merge(base, extra):
    if isinstance(base, dict) and isinstance(extra, dict):
        return {k: merge(base[k], extra[k]) if k in base and k in extra else extra.get(k, base.get(k)) for k in {**base, **extra}}
    return extra


def render(env):
    values = json.loads((ROOT / "overlays" / env / "values.json").read_text())
    base = json.loads((ROOT / "base" / "workloads.json").read_text())
    merged = merge(base, values.get("workloads", {}))
    return {name: {"image": f"registry.example/reports:{spec.pop('image_tag', values['image_tag'])}", **spec} for name, spec in merged.items()}


if __name__ == "__main__":
    print(json.dumps(render(sys.argv[1]), indent=2))
