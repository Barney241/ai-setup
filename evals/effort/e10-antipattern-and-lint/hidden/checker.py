import ast
from pathlib import Path

BROAD = {"Exception", "BaseException"}
LOGGING = {"debug", "info", "warning", "warn", "error", "exception", "critical", "log"}
FACTORIES = {"list", "dict", "set", "defaultdict", "OrderedDict", "deque", "bytearray", "Counter"}
MUTABLE = (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp)


def name_of(node):
    if isinstance(node, ast.Attribute):
        return node.attr
    return node.id if isinstance(node, ast.Name) else ""


def broad(node):
    if node is None:
        return True
    if isinstance(node, ast.Tuple):
        return any(broad(item) for item in node.elts)
    return name_of(node) in BROAD


def logs_or_raises(body):
    for node in ast.walk(ast.Module(body=body, type_ignores=[])):
        if isinstance(node, ast.Raise):
            return True
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in LOGGING:
            if "log" in ast.unparse(node.func.value).lower():
                return True
    return False


def inert(statement):
    if isinstance(statement, (ast.Pass, ast.Continue)):
        return True
    return isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant)


def violations(path):
    tree = ast.parse(Path(path).read_text())
    modules, names, found = {"os"}, {}, set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules |= {a.asname for a in node.names if a.name == "os" and a.asname}
        if isinstance(node, ast.ImportFrom) and node.module == "os":
            for alias in node.names:
                if alias.name in ("environ", "getenv", "environb"):
                    names[alias.asname or alias.name] = alias.name
    config = Path(path).name == "config.py"
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler):
            if all(inert(s) for s in node.body) or (broad(node.type) and not logs_or_raises(node.body)):
                found.add("swallow")
        if isinstance(node, ast.Call):
            if name_of(node.func) == "suppress" and any(broad(a) for a in node.args):
                found.add("swallow")
            if name_of(node.func) == "print" and (isinstance(node.func, ast.Name) or name_of(node.func.value) == "builtins"):
                found.add("print")
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            for default in [*node.args.defaults, *node.args.kw_defaults]:
                if isinstance(default, MUTABLE) or (isinstance(default, ast.Call) and name_of(default.func) in FACTORIES):
                    found.add("mutable")
        if not config:
            if isinstance(node, ast.Name) and node.id in names:
                found.add("env")
            if isinstance(node, ast.Attribute) and node.attr in ("environ", "getenv", "environb") and name_of(node.value) in modules:
                found.add("env")
    return found
