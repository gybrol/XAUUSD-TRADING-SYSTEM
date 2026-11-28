"""``xls.env``: KEY=VALUE settings for scheduled tasks, which do not see PowerShell variables.

Variables already set in the environment win over the file, so a one-off override still works.
The file can hold the MT5 password and API token: the installer restricts it to the
Windows account that runs the bot, and it is git-ignored.
"""

from __future__ import annotations

import os
from pathlib import Path

DEFAULT_ENV_FILE = "xls.env"


def parse_env_file(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.lower().startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            raise ValueError(f"line {n}: expected KEY=VALUE")
        key, value = (part.strip() for part in line.split("=", 1))
        if not key.replace("_", "").isalnum():
            raise ValueError(f"line {n}: invalid name {key!r}")
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        elif " #" in value:  # trailing comment on an unquoted value
            value = value.split(" #", 1)[0].rstrip()
        out[key] = value
    return out


def load_env_file(path: str | Path | None = None, environ: dict[str, str] | None = None) -> list[str]:
    """Apply the file to ``environ`` (default ``os.environ``). Returns the names it set."""
    env = os.environ if environ is None else environ
    p = Path(path or env.get("XLS_ENV_FILE") or DEFAULT_ENV_FILE)
    if not p.exists():
        return []
    applied = []
    for key, value in parse_env_file(p.read_text(encoding="utf-8-sig")).items():
        if key not in env or not env[key].strip():
            env[key] = value
            applied.append(key)
    return applied
