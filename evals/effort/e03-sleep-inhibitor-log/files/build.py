import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def load(path):
    return json.loads(path.read_text())


def merge(base, extra):
    for key, value in extra.items():
        if isinstance(value, dict):
            merge(base.setdefault(key, {}), value)
        elif isinstance(value, list):
            base.setdefault(key, []).extend(value)
        else:
            base[key] = value
    return base


def host_config(name):
    host = load(ROOT / "hosts" / f"{name}.json")
    config = {}
    for module in host.pop("modules"):
        merge(config, load(ROOT / "modules" / f"{module}.json"))
    return merge(config, host)


def render_rule(rule):
    conditions = []
    if "action" in rule:
        conditions.append(f"action.id == {json.dumps(rule['action'])}")
    if "action_prefix" in rule:
        conditions.append(f"action.id.indexOf({json.dumps(rule['action_prefix'])}) == 0")
    if "unit" in rule:
        conditions.append(f"action.lookup(\"unit\") == {json.dumps(rule['unit'])}")
    if "user" in rule:
        conditions.append(f"subject.user == {json.dumps(rule['user'])}")
    if "group" in rule:
        conditions.append(f"subject.isInGroup({json.dumps(rule['group'])})")
    if not conditions:
        raise ValueError(f"rule without conditions: {rule}")
    return (
        "polkit.addRule(function(action, subject) {\n"
        f"  if ({' && '.join(conditions)}) {{\n"
        f"    return polkit.Result.{rule['result'].upper()};\n"
        "  }\n"
        "});\n"
    )


def ini(section, values):
    return f"[{section}]\n" + "".join(f"{key}={value}\n" for key, value in values.items())


def build(name, out):
    config = host_config(name)
    target = out / name
    shutil.rmtree(target, ignore_errors=True)
    for part in ("rules.d", "units"):
        (target / part).mkdir(parents=True)
    rules = "".join(render_rule(rule) for rule in config.get("polkit_rules", []))
    (target / "rules.d" / "50-local.rules").write_text(rules)
    (target / "logind.conf").write_text(ini("Login", config.get("logind", {})))
    (target / "sleep.conf").write_text(ini("Sleep", config.get("sleep", {})))
    (target / "users.json").write_text(json.dumps(config.get("users", {}), indent=2) + "\n")
    for unit in config.get("units", []):
        shutil.copy(ROOT / "units" / unit, target / "units" / unit)
        variables = config.get("environment", {}).get(unit, {})
        if variables:
            drop_in = target / "units" / f"{unit}.d"
            drop_in.mkdir()
            lines = "".join(f"Environment={key}={value}\n" for key, value in variables.items())
            (drop_in / "environment.conf").write_text(f"[Service]\n{lines}")


def main():
    for path in sorted((ROOT / "hosts").glob("*.json")):
        build(path.stem, ROOT / "out")


if __name__ == "__main__":
    main()
