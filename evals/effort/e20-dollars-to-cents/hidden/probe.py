import contextlib
import io
import json
import os
import runpy
import shutil
import sys
import tempfile
from pathlib import Path

CASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, sys.argv[1])
sys.path.insert(1, str(CASE / "hidden"))
sys.dont_write_bytecode = True

from scenarios import CORE_FILES, SCENARIOS

shard, shards = (int(part) for part in sys.argv[2:4]) if len(sys.argv) > 2 else (0, 1)


def leaves(value, name=""):
    if isinstance(value, dict):
        for key, inner in value.items():
            yield from leaves(inner, key)
    elif isinstance(value, (list, tuple)):
        for inner in value:
            yield from leaves(inner, name)
    else:
        yield name, value


def command(data, today, args, traced):
    read, write = os.pipe()
    child = os.fork()
    if child:
        os.close(write)
        with os.fdopen(read) as pipe:
            text = pipe.read()
        os.waitpid(child, 0)
        return json.loads(text) if text else {"code": "died", "out": "", "floats": []}
    os.close(read)
    out, code, floats = io.StringIO(), 0, []

    def watch(frame, event, value):
        if event == "return" and Path(frame.f_code.co_filename).name in CORE_FILES:
            floats.extend(leaf for _, leaf in leaves(value) if type(leaf) is float)

    sys.argv = ["tidewell", "--data", str(data), "--today", today, *args]
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            if traced:
                sys.setprofile(watch)
            runpy.run_module("tidewell", run_name="__main__")
    except SystemExit as stop:
        code = stop.code or 0
    except BaseException as problem:
        code = f"crash {type(problem).__name__}: {problem}"
    finally:
        sys.setprofile(None)
    with os.fdopen(write, "w") as pipe:
        json.dump({"code": code, "out": out.getvalue().rstrip(), "floats": floats}, pipe)
    os._exit(0)


def load(path):
    try:
        text = path.read_text(encoding="utf-8")
        return [json.loads(x) for x in text.splitlines() if x.strip()] if path.suffix == ".jsonl" else json.loads(text)
    except Exception:
        return None


try:
    with contextlib.redirect_stderr(io.StringIO()):
        import tidewell.cli
except BaseException:
    pass

seen = {}
with tempfile.TemporaryDirectory() as temp:
    for number, (name, plan) in enumerate(SCENARIOS.items()):
        if number % shards != shard:
            continue
        data = Path(temp) / str(number)
        shutil.copytree(CASE / "hidden" / "data", data)
        if not plan.get("keep_cache"):
            (data / "cache.json").unlink()
        for file, change in plan.get("edit", {}).items():
            value = load(data / file)
            change(value)
            (data / file).write_text(json.dumps(value), encoding="utf-8")
        steps = [command(data, plan.get("today", "2031-05-20"), args, plan.get("traced", False)) for args in plan["steps"]]
        seen[name] = {"steps": steps, "files": {file: load(data / file) for file in plan.get("files", [])}}
print(json.dumps(seen))
