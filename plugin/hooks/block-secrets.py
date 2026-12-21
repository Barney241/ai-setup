#!/usr/bin/env python3
import glob
import json
import os
import posixpath
import re
import shlex
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

DUMPING_READERS = {
    "cat", "head", "tail", "less", "more", "bat", "view", "nl",
    "xxd", "od", "strings", "jq", "yq", "tac", "shuf", "base64",
}

SPLIT_OPERATORS = re.compile(r"\|\||&&|[;|&\n]")

SAFE_SUFFIXES = (".example", ".sample", ".template", ".dist", ".pub", ".age")

PRIVATE_KEY_NAMES = re.compile(r"id_(rsa|dsa|ecdsa|ed25519)(_sk)?")

PLAIN_SECRETS_FILE = re.compile(r"secrets(\.[\w-]+)?\.(ya?ml|json|env|toml)")

KUBECONFIG_NAMES = {"k3s.yaml", "k3s.yml"}

KUBERNETES_DISTRIBUTION_DIRS = {"k3s", "rke2"}

KUBECTL_BINARIES = {"kubectl", "kubecolor", "oc"}

KUBECTL_VALUE_FLAGS = {
    "--context", "--kubeconfig", "-n", "--namespace", "--cluster", "--user", "-s", "--server",
    "--token", "--as", "--as-group", "--request-timeout", "--certificate-authority",
    "--client-certificate", "--client-key", "--tls-server-name", "--cache-dir", "-l",
    "--selector", "--field-selector", "-L", "--label-columns", "-f", "--filename",
}

RAW_CONFIG_FLAG = re.compile(r"--(raw|flatten)(=(true|1|t))?", re.IGNORECASE)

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


def expand(token, cwd):
    if not any(c in token for c in "*?["):
        return [token]
    pattern = token if os.path.isabs(token) else os.path.join(cwd, token)
    return glob.glob(pattern)


def kubectl_arguments(arguments):
    positionals = []
    flags = set()
    output = ""
    skip_next = False
    for index, argument in enumerate(arguments):
        if skip_next:
            skip_next = False
            continue
        if argument in ("-o", "--output"):
            output = arguments[index + 1] if index + 1 < len(arguments) else ""
            skip_next = True
        elif argument.startswith("--output="):
            output = argument.split("=", 1)[1]
        elif argument.startswith("-o") and not argument.startswith("--"):
            output = argument[2:].lstrip("=")
        elif argument.startswith("-"):
            flags.add(argument)
            skip_next = argument in KUBECTL_VALUE_FLAGS
        else:
            positionals.append(argument)
    return positionals, flags, output


def kubectl_secret_dump(tokens):
    cleaned = [token.rstrip(")`") for token in tokens]
    for index, token in enumerate(cleaned):
        if re.split(r"[(`]", token)[-1].rsplit("/", 1)[-1] not in KUBECTL_BINARIES:
            continue
        positionals, flags, output = kubectl_arguments(cleaned[index + 1:])
        if positionals[:2] == ["config", "view"] and any(RAW_CONFIG_FLAG.fullmatch(flag) for flag in flags):
            return "kubectl config view --raw (admin credentials)", "`kubectl config get-contexts` lists contexts. `kubectl config view` without --raw redacts the credentials."
        if positionals[:1] == ["get"] and output.lower().startswith(VALUE_PRINTING_OUTPUTS):
            if any(SECRET_RESOURCE.fullmatch(resource) for resource in positionals[1:]):
                return "kubectl get secret output (secret values)", "List names with `kubectl get secrets`. Never print values."
    return None


def check_bash(command, cwd):
    for segment in SPLIT_OPERATORS.split(command):
        tokens = tokens_of(segment.strip())
        if not tokens:
            continue
        dump = kubectl_secret_dump(tokens)
        if dump:
            block(*dump)
        if tokens[0].rsplit("/", 1)[-1] not in DUMPING_READERS:
            continue
        for token in tokens[1:]:
            if token.startswith("-"):
                continue
            for candidate in expand(token, cwd):
                reason = sensitivity(candidate)
                if reason and candidate != token:
                    block(reason, f"`{token}` expanded onto {os.path.basename(candidate)}. List the directory, then name the files you want.")
                if reason:
                    block(reason)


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
