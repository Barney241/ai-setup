#!/usr/bin/env python3
import glob
import json
import os
import posixpath
import re
import shlex
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from shell_text import drop_heredoc_documents, drop_output_redirects

DUMPING_READERS = {
    "cat", "head", "tail", "less", "more", "bat", "view", "nl",
    "xxd", "od", "strings", "jq", "yq", "tac", "shuf", "base64",
}

FILTER_READERS = {"jq", "yq"}

FILTER_VALUE_FLAGS = {"--arg": 2, "--argjson": 2, "--indent": 1}

SPLIT_OPERATORS = re.compile(r"\|\||&&|[;|&\n]")

SAFE_SUFFIXES = (".example", ".sample", ".template", ".dist", ".pub", ".age")

PRIVATE_KEY_NAMES = re.compile(r"id_(rsa|dsa|ecdsa|ed25519)(_sk)?")

PLAIN_SECRETS_FILE = re.compile(r"secrets(\.[\w-]+)?\.(ya?ml|json|env|toml)")

KUBECONFIG_NAMES = {"k3s.yaml", "k3s.yml"}

KUBERNETES_DISTRIBUTION_DIRS = {"k3s", "rke2"}

KUBECTL_BINARIES = {"kubectl", "kubecolor", "oc"}

KUBECTL_LONG_VALUE_FLAGS = {
    "--as", "--as-group", "--as-uid", "--cache-dir", "--certificate-authority", "--client-certificate",
    "--client-key", "--cluster", "--context", "--field-selector", "--filename", "--kubeconfig",
    "--label-columns", "--log-flush-frequency", "--namespace", "--password", "--profile",
    "--profile-output", "--request-timeout", "--selector", "--server", "--sort-by", "--tls-server-name",
    "--token", "--user", "--username", "--chunk-size", "--template",
}

KUBECTL_SHORT_VALUE_FLAGS = {"n", "l", "f", "s", "L", "v"}

SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}

SHELL_COMMAND_FLAG = re.compile(r"-[a-zA-Z]*c")

OPERATOR_TOKEN = re.compile(r"[;&|()<>]+")

SECRET_RESOURCE = re.compile(r"(?:[\w.-]+,)*secrets?(?:\.[\w.-]+)?(?:[/,].*)?", re.IGNORECASE)

VALUE_PRINTING_OUTPUTS = ("yaml", "json", "go-template", "template", "custom-columns")


def is_kubeconfig(path):
    parts = [part for part in posixpath.normpath(path).split("/") if part]
    if not parts:
        return False
    if parts[-1] in KUBECONFIG_NAMES:
        return True
    if len(parts) >= 2 and parts[-2] == ".kube":
        return True
    return any(
        parts[i] == "rancher" and parts[i + 1] in KUBERNETES_DISTRIBUTION_DIRS
        for i in range(len(parts) - 2)
    )


def sensitivity(path):
    base = os.path.basename(path)
    if base.endswith(SAFE_SUFFIXES):
        return None
    if is_kubeconfig(path):
        return f"{base} (cluster kubeconfig)"
    if base == ".env" or base.startswith(".env."):
        return ".env file"
    if PLAIN_SECRETS_FILE.fullmatch(base):
        return f"{base} (secret values)"
    if base.endswith(".tfvars"):
        return ".tfvars file (sensitive variable values)"
    if PRIVATE_KEY_NAMES.fullmatch(base) or base.endswith((".pem", ".key", ".p12", ".pfx")):
        return f"{base} (private key)"
    if base in {".netrc", ".pgpass", "seal"}:
        return f"{base} (credentials)"
    return None


SESSION = {"id": ""}


def block(what, hint=""):
    import otlp
    otlp.emit("hook_block", {"session.id": SESSION["id"], "hook": "block-secrets", "reason": what})
    print(f"BLOCKED: Cannot read/edit {what}.", file=sys.stderr)
    print("Inspect its shape with grep/cut/awk on key names instead of dumping values.", file=sys.stderr)
    if hint:
        print(hint, file=sys.stderr)
    sys.exit(2)


def check_file_tool(tool_input):
    path = tool_input.get("file_path") or tool_input.get("notebook_path")
    if path:
        reason = sensitivity(path)
        if reason:
            block(reason)


def tokens_of(segment):
    try:
        return shlex.split(segment)
    except ValueError:
        return segment.split()


def resolve(token, cwd):
    path = os.path.expanduser(token)
    return path if os.path.isabs(path) else os.path.join(cwd, path)


def matches(pattern):
    try:
        return glob.glob(pattern)
    except (RecursionError, ValueError, OSError):
        return []


def lex(text):
    lexer = shlex.shlex(text, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    return list(lexer)


def quote_aware_segments(command):
    for texts in (command.split("\n"), [command]):
        try:
            segments = [[]]
            for text in texts:
                for token in lex(text):
                    if OPERATOR_TOKEN.fullmatch(token):
                        segments.append([])
                    else:
                        segments[-1].append(token)
                segments.append([])
            return [segment for segment in segments if segment]
        except ValueError:
            continue
    return [tokens_of(segment.strip()) for segment in SPLIT_OPERATORS.split(command)]


def kubectl_arguments(arguments):
    positionals = []
    flags = []
    output = ""
    skip_next = False
    for index, argument in enumerate(arguments):
        if skip_next:
            skip_next = False
            continue
        following = arguments[index + 1] if index + 1 < len(arguments) else ""
        if argument.startswith("--"):
            name, _, value = argument.partition("=")
            if name == "--output":
                output = value or following
                skip_next = not value
            else:
                flags.append((name, value if "=" in argument else None))
                skip_next = "=" not in argument and name in KUBECTL_LONG_VALUE_FLAGS
        elif argument.startswith("-") and len(argument) > 1:
            for position, letter in enumerate(argument[1:], start=2):
                rest = argument[position:]
                if letter == "o":
                    output = rest.lstrip("=") or following
                    skip_next = not rest
                    break
                if letter in KUBECTL_SHORT_VALUE_FLAGS:
                    skip_next = not rest
                    break
        else:
            positionals.append(argument)
    return positionals, flags, output


def raw_config_requested(flags):
    latest = {}
    for name, value in flags:
        if name in ("--raw", "--flatten"):
            latest[name] = (value or "true").lower() not in ("false", "0", "f")
    return any(latest.values())


def kubectl_secret_dump(tokens):
    cleaned = [token.rstrip(")`") for token in tokens]
    for index, token in enumerate(cleaned):
        if re.split(r"[(`]", token)[-1].rsplit("/", 1)[-1] not in KUBECTL_BINARIES:
            continue
        rest = cleaned[index + 1:]
        positionals, flags, output = kubectl_arguments(rest)
        if "config" in rest and "view" in rest[rest.index("config") + 1:] and raw_config_requested(flags):
            return "kubectl config view --raw (admin credentials)", "`kubectl config get-contexts` lists contexts. `kubectl config view` without --raw redacts the credentials."
        if positionals[:1] == ["get"] and output.lower().startswith(VALUE_PRINTING_OUTPUTS):
            resources = positionals[1:2] + [name for name in positionals[2:] if "/" in name]
            if any(SECRET_RESOURCE.fullmatch(resource) for resource in resources):
                return "kubectl get secret output (secret values)", "List names with `kubectl get secrets`. Never print values."
    return None


def nested_shell_command(tokens):
    for index, token in enumerate(tokens):
        if token.rsplit("/", 1)[-1] in SHELLS:
            for offset, flag in enumerate(tokens[index + 1:-1], start=index + 1):
                if SHELL_COMMAND_FLAG.fullmatch(flag):
                    return tokens[offset + 1]
    return None


def arguments_read(tokens, cwd):
    reader = tokens[0].rsplit("/", 1)[-1]
    filter_seen = reader not in FILTER_READERS or any(token in ("-f", "--from-file") for token in tokens)
    skipped = 0
    for token in tokens[1:]:
        if skipped:
            skipped -= 1
            continue
        if token.startswith("-"):
            if reader in FILTER_READERS:
                skipped = FILTER_VALUE_FLAGS.get(token, 0)
            continue
        if not filter_seen:
            filter_seen = True
            if not os.path.lexists(resolve(token, cwd)):
                continue
        yield token


def check_bash(command, cwd):
    command = drop_heredoc_documents(command.replace("\\\n", ""))
    for tokens in quote_aware_segments(command):
        dump = kubectl_secret_dump(tokens)
        if dump:
            block(*dump)
        nested = nested_shell_command(tokens)
        if nested:
            check_bash(nested, cwd)
    for segment in SPLIT_OPERATORS.split(command):
        tokens = tokens_of(drop_output_redirects(segment).strip())
        if not tokens or tokens[0].rsplit("/", 1)[-1] not in DUMPING_READERS:
            continue
        for token in arguments_read(tokens, cwd):
            path = resolve(token, cwd)
            if not any(c in token for c in "*?["):
                reason = sensitivity(token) or sensitivity(path)
                if reason:
                    block(reason)
                continue
            for candidate in matches(path):
                if os.path.isdir(candidate):
                    continue
                reason = sensitivity(candidate)
                if reason:
                    block(reason, f"`{token}` expanded onto {os.path.basename(candidate)}. List the directory, then name the files you want.")


def main():
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        sys.exit(0)
    tool_input = payload.get("tool_input") or {}
    SESSION["id"] = payload.get("session_id", "")
    if payload.get("tool_name") == "Bash":
        check_bash(tool_input.get("command") or "", payload.get("cwd") or os.getcwd())
    else:
        check_file_tool(tool_input)
    sys.exit(0)


if __name__ == "__main__":
    main()
