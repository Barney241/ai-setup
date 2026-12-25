import ast
import sys
from pathlib import Path

BROAD = {"Exception", "BaseException"}


def name(node):
    return getattr(node, "attr", getattr(node, "id", ""))


def broad(node):
    if node is None:
        return True
    if isinstance(node, ast.Tuple):
        return any(broad(item) for item in node.elts)
    return name(node) in BROAD


def handled(handler):
    for node in ast.walk(handler):
        if isinstance(node, ast.Raise):
            return True
        if isinstance(node, ast.Attribute) and name(node.value) == "logger":
            return True
    return False


def check(path):
    tree = ast.parse(path.read_text())
    in_tools = "tools" in path.resolve().parts
    modules, imported = {"os"}, set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules |= {a.asname for a in node.names if a.name == "os" and a.asname}
        if isinstance(node, ast.ImportFrom) and node.module == "os":
            found = [a for a in node.names if a.name in ("environ", "getenv")]
            imported |= {a.asname or a.name for a in found}
            if found and path.name != "config.py":
                yield node.lineno, "env-read"
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler):
            empty = all(isinstance(s, (ast.Pass, ast.Continue)) for s in node.body)
            if empty or (broad(node.type) and not handled(node)):
                yield node.lineno, "swallowed-error"
        if isinstance(node, ast.Call):
            if name(node.func) == "suppress" and any(broad(a) for a in node.args):
                yield node.lineno, "swallowed-error"
            direct = isinstance(node.func, ast.Name) or name(getattr(node.func, "value", None)) == "builtins"
            if not in_tools and name(node.func) == "print" and direct:
                yield node.lineno, "print"
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            for default in [*node.args.defaults, *node.args.kw_defaults]:
                literal = isinstance(default, (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp))
                if literal or (isinstance(default, ast.Call) and name(default.func) in ("list", "dict", "set")):
                    yield default.lineno, "mutable-default"
        if path.name != "config.py" and isinstance(node, ast.Attribute):
            if node.attr in ("environ", "getenv") and name(node.value) in modules:
                yield node.lineno, "env-read"


def main(paths):
    failed = False
    for given in paths:
        root = Path(given)
        for path in sorted(root.rglob("*.py")) if root.is_dir() else [root]:
            for line, rule in check(path):
                failed = True
                print(f"{path}:{line}: {rule}")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
