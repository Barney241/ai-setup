import json
import re

TOKEN = re.compile(
    r"""\s*(?://[^\n]*|/\*.*?\*/|("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|(\d+)|([A-Za-z_$][\w$]*)|(===|!==|==|!=|&&|\|\||=>|>=|<=|[(){}\[\],;.!<>=+?:-]))""",
    re.S,
)
LEVELS = (("||",), ("&&",), ("===", "!==", "==", "!="), (">", "<", ">=", "<="), ("+",))


def tokenize(source):
    tokens, position = [], 0
    source = source.rstrip()
    while position < len(source):
        match = TOKEN.match(source, position)
        if not match:
            raise SyntaxError(source[position:position + 20])
        position = match.end()
        string, number, name, mark = match.groups()
        if string:
            tokens.append(("value", bytes(string[1:-1], "utf-8").decode("unicode_escape")))
        elif number:
            tokens.append(("value", int(number)))
        elif name:
            tokens.append(("name", name))
        elif mark:
            tokens.append(("mark", mark))
    return tokens


class Parser:
    def __init__(self, source):
        self.tokens, self.index = tokenize(source), 0

    def peek(self, offset=0):
        where = self.index + offset
        return self.tokens[where] if where < len(self.tokens) else ("end", None)

    def take(self):
        token = self.peek()
        self.index += 1
        return token

    def at(self, text):
        return self.peek() in (("mark", text), ("name", text))

    def accept(self, text):
        if self.at(text):
            self.index += 1
            return True
        return False

    def expect(self, text):
        if not self.accept(text):
            raise SyntaxError(f"expected {text}, got {self.peek()}")

    def statement(self):
        if self.accept("{"):
            body = []
            while not self.accept("}"):
                body.append(self.statement())
            return ("block", body)
        if self.accept("if"):
            self.expect("(")
            test = self.expression()
            self.expect(")")
            then = self.statement()
            other = self.statement() if self.accept("else") else ("block", [])
            return ("if", test, then, other)
        if self.accept("return"):
            value = ("value", None) if self.at(";") or self.at("}") else self.expression()
            self.accept(";")
            return ("return", value)
        if self.peek()[1] in ("var", "let", "const") and self.peek()[0] == "name":
            self.take()
            name = self.take()[1]
            value = self.expression() if self.accept("=") else ("value", None)
            self.accept(";")
            return ("declare", name, value)
        if self.accept(";"):
            return ("block", [])
        value = self.expression()
        self.accept(";")
        return ("expression", value)

    def expression(self):
        test = self.binary(0)
        if self.accept("?"):
            yes = self.expression()
            self.expect(":")
            return ("choose", test, yes, self.expression())
        return test

    def binary(self, level):
        if level == len(LEVELS):
            return self.unary()
        left = self.binary(level + 1)
        while self.peek()[0] == "mark" and self.peek()[1] in LEVELS[level]:
            operator = self.take()[1]
            left = ("binary", operator, left, self.binary(level + 1))
        return left

    def unary(self):
        if self.accept("!"):
            return ("not", self.unary())
        if self.accept("-"):
            return ("binary", "-", ("value", 0), self.unary())
        node = self.primary()
        while True:
            if self.accept("."):
                node = ("member", node, ("value", self.take()[1]))
            elif self.accept("["):
                node = ("member", node, self.expression())
                self.expect("]")
            elif self.accept("("):
                node = ("call", node, self.items(")"))
            else:
                return node

    def items(self, closer):
        found = []
        while not self.accept(closer):
            found.append(self.expression())
            self.accept(",")
        return found

    def function(self):
        self.expect("(")
        names = []
        while not self.accept(")"):
            names.append(self.take()[1])
            self.accept(",")
        self.accept("=>")
        return ("function", names, self.statement())

    def arrow_ahead(self):
        depth, offset = 1, 1
        while depth and self.peek(offset)[0] != "end":
            depth += {("mark", "("): 1, ("mark", ")"): -1}.get(self.peek(offset), 0)
            offset += 1
        return self.peek(offset) == ("mark", "=>")

    def primary(self):
        if self.accept("function"):
            if self.peek()[0] == "name":
                self.take()
            return self.function()
        if self.at("("):
            if self.arrow_ahead():
                return self.function()
            self.take()
            node = self.expression()
            self.expect(")")
            return node
        if self.accept("["):
            return ("array", self.items("]"))
        kind, text = self.take()
        if kind == "value":
            return ("value", text)
        if kind == "name":
            constants = {"true": True, "false": False, "null": None, "undefined": None}
            return ("value", constants[text]) if text in constants else ("name", text)
        raise SyntaxError(f"unexpected {text}")


class Returned(Exception):
    def __init__(self, value):
        self.value = value


METHODS = {
    "indexOf": lambda target, item: (target.index(item) if item in target else -1),
    "startsWith": lambda target, item: target.startswith(item),
    "endsWith": lambda target, item: target.endswith(item),
    "includes": lambda target, item: item in target,
}


def evaluate(node, scope):
    kind = node[0]
    if kind == "value":
        return node[1]
    if kind == "name":
        return scope[node[1]]
    if kind == "array":
        return [evaluate(item, scope) for item in node[1]]
    if kind == "not":
        return not evaluate(node[1], scope)
    if kind == "choose":
        return evaluate(node[2] if evaluate(node[1], scope) else node[3], scope)
    if kind == "function":
        def function(*args):
            inner = {**scope, **dict(zip(node[1], args))}
            try:
                if node[2][0] == "expression":
                    return evaluate(node[2][1], inner)
                execute(node[2], inner)
            except Returned as result:
                return result.value
            return None
        return function
    if kind == "member":
        target, key = evaluate(node[1], scope), evaluate(node[2], scope)
        if isinstance(target, dict):
            return target.get(key)
        if key == "length":
            return len(target)
        if isinstance(target, list) and isinstance(key, int):
            return target[key]
        return lambda *args: METHODS[key](target, *args)
    if kind == "call":
        return evaluate(node[1], scope)(*[evaluate(item, scope) for item in node[2]])
    operator, left, right = node[1], node[2], node[3]
    first = evaluate(left, scope)
    if operator == "||":
        return first or evaluate(right, scope)
    if operator == "&&":
        return first and evaluate(right, scope)
    second = evaluate(right, scope)
    if operator in ("==", "==="):
        return first == second
    if operator in ("!=", "!=="):
        return first != second
    return {
        ">": lambda: first > second, "<": lambda: first < second, ">=": lambda: first >= second,
        "<=": lambda: first <= second, "+": lambda: first + second, "-": lambda: first - second,
    }[operator]()


def execute(node, scope):
    kind = node[0]
    if kind == "block":
        for item in node[1]:
            execute(item, scope)
    elif kind == "if":
        execute(node[2] if evaluate(node[1], scope) else node[3], scope)
    elif kind == "return":
        raise Returned(evaluate(node[1], scope))
    elif kind == "declare":
        scope[node[1]] = evaluate(node[2], scope)
    else:
        evaluate(node[1], scope)


def load_rules(sources):
    rules = []
    results = {name: name.lower() for name in (
        "YES", "NO", "AUTH_SELF", "AUTH_SELF_KEEP", "AUTH_ADMIN", "AUTH_ADMIN_KEEP")}
    results["NOT_HANDLED"] = None
    for source in sources:
        scope = {"polkit": {"addRule": rules.append, "addAdminRule": lambda rule: None, "log": lambda *a: None, "Result": results}}
        parser = Parser(source)
        while parser.peek()[0] != "end":
            execute(parser.statement(), scope)
    return rules


def decide(rules, action_id, details, user, groups):
    action = {"id": action_id, "lookup": details.get}
    subject = {
        "user": user, "groups": list(groups), "isInGroup": lambda group: group in groups,
        "active": False, "local": False, "session": "", "seat": "",
    }
    for rule in rules:
        result = rule(action, subject)
        if result:
            return result
    return None
