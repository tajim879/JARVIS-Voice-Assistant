"""Command policy: classify a shell command as ALLOW, CONFIRM or DENY.

Replaces the Part 11 single-regex blocklist (audit finding A-01). The command is cleaned of
quote/caret obfuscation, split into segments (; & | && ||) and every segment is analysed by tokens,
so flag order (`rm -fr /`, `rm -r -f /`, `rm --recursive --force /`) no longer matters. The most
severe verdict across all segments wins. Anything that cannot be understood (`$(...)`, backticks,
encoded PowerShell, base64 pipes) is CONFIRM, never silently allowed.

This is defence in depth, not a sandbox: the token, TLS pinning and human approval are the real controls.
"""
import os
import re
from typing import List, Set, Tuple

ALLOW, CONFIRM, DENY = "allow", "confirm", "deny"
_RANK = {ALLOW: 0, CONFIRM: 1, DENY: 2}

_SEG_SPLIT = re.compile(r"\|\||&&|[;&|\n]")
_DRIVE_ROOT = re.compile(r"^[a-z]:/?$")
_DRIVE_TOP = re.compile(r"^[a-z]:/[^/]+/?$")
_ROOT_TARGETS = {"/", "/*", "~", "~/*", "*", "$home", "$home/*", "%userprofile%", "%homepath%", "%systemroot%",
                 "/etc", "/usr", "/bin", "/home", "/var", "/boot", "/lib", "/sbin"}
_SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "fish", "cmd", "powershell", "pwsh", "iex", "python", "python3", "perl"}
_FETCHERS = {"curl", "wget", "iwr", "irm", "invoke-webrequest", "invoke-restmethod", "base64", "certutil"}
_POWER = {"shutdown", "reboot", "halt", "poweroff", "restart-computer", "stop-computer", "logoff"}
_ALWAYS_DENY = {"diskpart", "fdisk", "parted", "wipefs", "bcdedit", "vssadmin"}
_CONFIRM_CMDS = {"sudo", "su", "doas", "chmod", "chown", "chgrp", "kill", "killall", "pkill", "taskkill",
                 "mv", "move", "ren", "rename", "move-item", "rename-item", "truncate", "shred", "sc", "net",
                 "netsh", "schtasks", "crontab", "systemctl", "service", "reg", "regedit", "takeown", "icacls",
                 "nc", "ncat", "netcat", "socat", "ssh", "scp", "ftp", "tftp", "eval", "invoke-expression", "iex",
                 "set-executionpolicy", "new-service"}
_OBFUSCATION = re.compile(r"(\$\(|`|\\x[0-9a-f]{2}|\bbase64\b|-enc(odedcommand)?\b|\bfrombase64string\b|"
                          r"\binvoke-expression\b|\biex\b|\beval\b|%[a-z_]+:~)", re.I)
_QUOTE_SPLIT = re.compile(r"[A-Za-z0-9](''|\"\")[A-Za-z0-9]|[A-Za-z]\^[A-Za-z]")


def _clean(text: str) -> str:
    """Remove quote-splitting and caret escapes:  r''m -> rm,  d^el -> del."""
    text = re.sub(r"(?<=[A-Za-z0-9])(?:''|\"\")(?=[A-Za-z0-9])", "", text)
    text = re.sub(r"(?<=[A-Za-z])\^(?=[A-Za-z])", "", text)
    return text.strip()


def _tokens(segment: str) -> List[str]:
    return [t for t in (raw.strip("'\"") for raw in segment.split()) if t]


def _program(tokens: List[str]) -> Tuple[str, List[str]]:
    i = 0
    while i < len(tokens) and (re.match(r"^[a-z_][a-z0-9_]*=", tokens[i]) or
                               tokens[i] in ("command", "builtin", "nohup", "time", "start", "call", "&")):
        i += 1
    if i >= len(tokens):
        return "", []
    prog = os.path.basename(tokens[i].replace("\\", "/"))
    if prog.endswith(".exe"):
        prog = prog[:-4]
    return prog, tokens[i + 1:]


def _flags_targets(args: List[str]) -> Tuple[Set[str], List[str]]:
    flags: Set[str] = set()
    targets: List[str] = []
    for a in args:
        if a.startswith("--"):
            flags.add(a)
        elif a.startswith("-") and len(a) > 1 and not a[1].isdigit():
            flags.add(a)
            if a[1:].isalpha() and len(a) <= 5:          # short-flag cluster:  -rf  ->  -r -f
                flags.update("-" + c for c in a[1:])
        elif re.fullmatch(r"/[a-z]", a):                 # cmd.exe switch  /s  /q
            flags.add(a)
        else:
            targets.append(a)
    return flags, targets


def _norm_target(t: str) -> str:
    t = t.strip("'\"").lower().replace("\\", "/")
    return t.rstrip("/") or "/"


def _is_root_target(t: str) -> bool:
    n = _norm_target(t)
    return n in _ROOT_TARGETS or bool(_DRIVE_ROOT.match(n if n.endswith("/") else n + "/")) and len(n) <= 3


def _is_top_level(t: str) -> bool:
    return bool(_DRIVE_TOP.match(t.strip("'\"").lower().replace("\\", "/")))


def _worse(a: Tuple[str, str], b: Tuple[str, str]) -> Tuple[str, str]:
    return b if _RANK[b[0]] > _RANK[a[0]] else a


def _segment(prog: str, args: List[str]) -> Tuple[str, str]:
    flags, targets = _flags_targets(args)
    recursive = bool(flags & {"-r", "--recursive", "-recurse", "/s"})
    root_hit = any(_is_root_target(t) for t in targets)
    top_hit = any(_is_top_level(t) for t in targets)

    if prog in _POWER:
        return DENY, "power control command (%s)" % prog
    if prog in _ALWAYS_DENY or prog.startswith("mkfs"):
        return DENY, "disk/boot-level command (%s)" % prog
    if prog == "format" and any(re.fullmatch(r"[a-z]:", t) for t in targets):
        return DENY, "format of a drive"
    if prog == "dd" and any(t.startswith("if=") or t.startswith("of=/dev") for t in args):
        return DENY, "raw disk copy (dd)"
    if prog == "cipher" and "/w" in flags:
        return DENY, "cipher /w wipes free space"
    if prog == "reg" and args and args[0] == "delete":
        return DENY, "registry delete"
    if prog in ("rm", "rmdir", "unlink", "shred"):
        if recursive and root_hit:
            return DENY, "recursive delete of a system or home root"
        return CONFIRM, "deletes files"
    if prog in ("del", "erase", "rd"):
        if recursive and (root_hit or top_hit):
            return DENY, "recursive delete of a drive root or top-level folder"
        return CONFIRM, "deletes files"
    if prog in ("remove-item", "ri"):
        if "-recurse" in flags and (root_hit or top_hit):
            return DENY, "recursive Remove-Item of a root folder"
        return CONFIRM, "Remove-Item (deletes files)"
    if prog == "git":
        if re.search(r"\bpush\b.*(-f\b|--force)|\breset\b.*--hard|\bclean\b", " ".join(args)):
            return CONFIRM, "destructive git command"
        return ALLOW, ""
    if prog in _CONFIRM_CMDS:
        return CONFIRM, "needs approval (%s)" % prog
    return ALLOW, ""


def classify(command: str) -> Tuple[str, str]:
    """Return (ALLOW | CONFIRM | DENY, human-readable reason)."""
    original = command or ""
    text = _clean(original)
    if not text:
        return DENY, "empty command"
    low = text.lower()
    if re.search(r":\(\)\s*\{", low):
        return DENY, "fork bomb"
    result: Tuple[str, str] = (ALLOW, "")
    if _OBFUSCATION.search(low) or _QUOTE_SPLIT.search(original):
        result = (CONFIRM, "command is obfuscated or encoded and cannot be inspected")

    progs: List[str] = []
    for seg in (s for s in _SEG_SPLIT.split(low) if s.strip()):
        prog, args = _program(_tokens(seg))
        if not prog:
            continue
        progs.append(prog)
        result = _worse(result, _segment(prog, args))
        if prog in ("powershell", "pwsh", "cmd", "sh", "bash", "zsh") and len(args) >= 2:
            inner = " ".join(args[1:]).strip("'\"")
            if inner:
                result = _worse(result, classify(inner))
    for i in range(len(progs) - 1):
        if progs[i] in _FETCHERS and progs[i + 1] in _SHELLS:
            result = _worse(result, (CONFIRM, "downloads or decodes code and runs it"))
    return result
