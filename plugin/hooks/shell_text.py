import re
from collections import namedtuple

Literal = namedtuple("Literal", "kind start end head")

SHELL_NAMES = r"(?:bash|sh|zsh|dash|ksh|ssh)"

HEREDOC_OPENING = re.compile(r"<<-?[ \t]*(?:'([^'\n]+)'|\"([^\"\n]+)\"|\\?([\w.-]+))")

SHELL_COMMAND = re.compile(r"(?:^|[\s;&|(/])" + SHELL_NAMES + r"(?=[\s;&|)]|$)")

OUTPUT_TARGET = re.compile(r"(?:>>?|\btee(?:\s+-a)?)\s*[\"']?([^\s\"'<>|;&]+)")

OUTPUT_REDIRECT = re.compile(r"\d*(?:&>>?|>>?\|?)(?!\()\s*(?:&\d+|'[^']*'|\"[^\"]*\"|[^\s'\"<>|;&]+)")

RUNS_ITS_ARGUMENT = re.compile(
    r"(?:^|[\s;&|(/])(?:" + SHELL_NAMES + r"\s[^;&|\n]*|eval\s+|--run\s+|--command\s+)$"
)


class Scanner:
    def __init__(self, command):
        self.command = command
        self.found = []
        self.pending = []
        self.line_start = 0

    def add(self, kind, start, end, head=""):
        self.found.append(Literal(kind, start, end, head))
        return end

    def open_heredoc(self, position):
        if self.command.startswith("<<<", position):
            return position + 3
        opening = HEREDOC_OPENING.match(self.command, position)
        if not opening:
            return None
        self.pending.append(next(group for group in opening.groups() if group))
        return opening.end()

    def start_line(self, position):
        head = self.command[self.line_start:position]
        for delimiter in self.pending:
            closing = re.compile(r"^[ \t]*" + re.escape(delimiter) + r"[ \t]*$", re.MULTILINE).search(self.command, position)
            if closing:
                self.add("heredoc", position, closing.end(), head)
                position = closing.end()
        self.pending = []
        self.line_start = position
        return position

    def single_quote(self, start):
        escapes = self.command[start - 1:start] == "$"
        position = start + 1
        while position < len(self.command) and self.command[position] != "'":
            position += 2 if escapes and self.command[position] == "\\" else 1
        return self.add("quote", start, min(position + 1, len(self.command)))

    def double_quote(self, start):
        position = start + 1
        substitution = False
        while position < len(self.command) and self.command[position] != '"':
            character = self.command[position]
            substitution = substitution or self.command.startswith("$(", position)
            opened = self.open_heredoc(position) if substitution and character == "<" else None
            if opened:
                position = opened
            elif character == "\n":
                position = self.start_line(position + 1)
            else:
                position += 2 if character == "\\" else 1
        return self.add("quote", start, min(position + 1, len(self.command)))

    def comment(self, start):
        end = self.command.find("\n", start)
        return self.add("comment", start, len(self.command) if end < 0 else end)

    def scan(self):
        position = 0
        while position < len(self.command):
            character = self.command[position]
            if character == "\\":
                position += 2
            elif character == "'":
                position = self.single_quote(position)
            elif character == '"':
                position = self.double_quote(position)
            elif character == "#" and (position == 0 or self.command[position - 1].isspace()):
                position = self.comment(position)
            elif character == "\n":
                position = self.start_line(position + 1)
            else:
                position = (self.open_heredoc(position) if character == "<" else None) or position + 1
        return self.found


def literals(command):
    return Scanner(command).scan()


def replace_spans(command, replacements):
    pieces = []
    position = 0
    for start, end, text in replacements:
        pieces += [command[position:start], text]
        position = end
    return "".join(pieces) + command[position:]


def runs_written_file(target, command):
    name = re.escape(target.rsplit("/", 1)[-1])
    directory = r"[\"']?(?:[^\s\"';&|]*/)"
    by_shell = r"(?:^|[\s;&|(])(?:" + SHELL_NAMES + r"|source|\.)(?!\s+-\w*n\b)(?:\s+-\w+)*\s+" + directory + "?" + name
    directly = r"(?:^|[\n;&|(])\s*(?:timeout\s+\S+\s+)?" + directory + name
    return bool(re.search(by_shell, command) or re.search(directly, command))


def drop_heredoc_documents(command):
    documents = [part for part in literals(command) if part.kind == "heredoc" and not SHELL_COMMAND.search(part.head)]
    remaining = replace_spans(command, [(part.start, part.end, "") for part in documents])
    for part in documents:
        if any(runs_written_file(target, remaining) for target in OUTPUT_TARGET.findall(part.head)):
            remaining += "\n" + command[part.start:part.end]
    return remaining


def is_literal(position, parts):
    return any(part.start <= position < part.end for part in parts)


def drop_output_redirects(segment):
    parts = literals(segment)
    return OUTPUT_REDIRECT.sub(lambda match: match.group() if is_literal(match.start(), parts) else " ", segment)


def executed_scripts(command):
    command = drop_heredoc_documents(command)
    replacements = []
    nested = []
    for part in literals(command):
        if part.kind == "heredoc":
            continue
        if part.kind == "quote":
            text = command[part.start + 1:part.end - 1]
            runs = RUNS_ITS_ARGUMENT.search(command[:part.start])
            if runs or (command[part.start] == '"' and ("$(" in text or "`" in text)):
                nested.append(text)
        replacements.append((part.start, part.end, "_" if part.kind == "quote" else ""))
    scripts = [replace_spans(command, replacements)]
    for script in nested:
        scripts.extend(executed_scripts(script))
    return scripts
