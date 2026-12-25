import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from shell_text import is_literal, literals

FILE = r"[^\s;&|<>()-][^\s;&|<>()]*"

SHORT_COUNT = re.compile(
    r"(?P<start>(?:^|[\n;&|({]|\b(?:do|then|else)\s)\s*tail\s+)-(?P<count>\d+)(?=[ \t]+(?:" + FILE + r"[ \t]+" + FILE + r"|(?!-)[^\s;&|<>()]*[*?\[{]))"
)


def fix_tail_count(command):
    if "tail" not in command:
        return command
    parts = literals(command)

    def rewrite(match):
        if is_literal(match.end("start"), parts):
            return match.group()
        return f"{match['start']}-n {match['count']}"

    return SHORT_COUNT.sub(rewrite, command)
