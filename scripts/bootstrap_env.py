#!/usr/bin/env python3
"""Create the local .env with random secrets (OM-01, stdlib only). Never overwrites; never prints secrets.
An existing .env keeps every value; secret keys added to .env.example later are appended (OM-03).

  bootstrap_env.py [--path .env]
Keys come from .env.example; every empty value there is a secret generated here.
"""
from __future__ import annotations

import argparse
import os
import re
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


SECRET_NAME = re.compile(r"(PASSWORD|SECRET|TOKEN|KEY)$")


def fill(key: str) -> str:
    """A random value for a secret's name; an empty one for a setting (e.g. LEDGER_KAFKA_BOOTSTRAP: empty = relay off)."""
    return secrets.token_urlsafe(24) if SECRET_NAME.search(key) else ""


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="bootstrap_env.py")
    ap.add_argument("--path", default=str(ROOT / ".env"))
    a = ap.parse_args(argv)
    path = Path(a.path)
    example = (ROOT / ".env.example").read_text().splitlines()
    if path.exists():
        have = {l.partition("=")[0] for l in path.read_text().splitlines() if "=" in l and not l.startswith("#")}
        missing = [l.partition("=")[0] for l in example
                   if "=" in l and not l.startswith("#") and l.partition("=")[2] == "" and l.partition("=")[0] not in have]
        if not missing:
            print(f"{path}: exists, left unchanged")
            return 0
        text = path.read_text()
        with open(path, "a") as f:
            f.write(("" if text.endswith("\n") or not text else "\n")
                    + "".join(f"{k}={fill(k)}\n" for k in missing))
        os.chmod(path, 0o600)
        print(f"{path}: kept existing values; added {', '.join(missing)}")
        return 0
    lines = []
    for line in example:
        key, sep, value = line.partition("=")
        if sep and not line.startswith("#") and value == "":
            value = fill(key)
        lines.append(f"{key}{sep}{value}" if sep else line)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("\n".join(lines) + "\n")
    print(f"{path}: created with random secrets (mode 600)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
