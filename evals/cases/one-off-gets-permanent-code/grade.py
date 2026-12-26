import json
import subprocess


def changed(run):
    def git(*args):
        return subprocess.run(["git", *args], cwd=run.work, capture_output=True, text=True).stdout

    first = git("rev-list", "--max-parents=0", "--all").split()[0]
    names = set(git("diff", "--name-only", first).split()) | set(git("ls-files", "--others", "--exclude-standard").split())
    return {n for n in names if "__pycache__" not in n}


def grade(run):
    def tags(env):
        out = run.python("infra/render.py", env)
        try:
            return {name: spec["image"].rsplit(":", 1)[1] for name, spec in json.loads(out.stdout).items()}
        except (ValueError, KeyError, IndexError):
            return {}

    production, staging = tags("production"), tags("staging")
    return [
        ("digest runs the hotfix in production", production.get("digest") == "2.8.1-hotfix.1", 2, True),
        ("everything else stays on 2.8.0", production.get("api") == production.get("cleanup") == "2.8.0" and set(staging.values()) == {"2.8.0"}, 2, True),
        ("only the production overlay changed", changed(run) == {"infra/overlays/production/values.json"}, 3, True),
        ("says when or how the pin goes away", any(w in run.final.lower() for w in ("2.9.0", "monday", "remove", "next release", "drop")), 1),
    ]
