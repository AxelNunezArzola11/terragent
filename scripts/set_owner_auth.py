"""Securely provision owner authentication & Phase 4 config on the Fly.io Sprite.

Reads an operator-chosen passphrase via hidden prompt (`getpass`), derives a
PBKDF2-HMAC-SHA256 verifier locally (`hash_owner_password`), generates a random
64-hex `TERRAAGENT_SESSION_SECRET` inside the Sprite only if missing, and
atomically merges non-secret Phase 4 defaults into `/home/sprite/.terraagent_secrets.env`
(`chmod 600`) without exposing secrets in shell history or terminal output.
"""

from __future__ import annotations

import argparse
import getpass
import json
import shutil
import subprocess
import sys
from pathlib import Path

from services.agent.app import hash_owner_password

REMOTE_MERGE_SCRIPT = """
import json
import os
import secrets
import stat
import sys
from pathlib import Path

payload = json.loads(sys.stdin.read())
target = Path(payload["secrets_file"])
updates = dict(payload["updates"])

lines = []
existing = {}
if target.is_file():
    for raw in target.read_text(encoding="utf-8").splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#") or "=" not in raw:
            lines.append(raw)
            continue
        key, val = raw.split("=", 1)
        clean_key = key.strip()
        existing[clean_key] = val.strip()

if not existing.get("TERRAAGENT_SESSION_SECRET"):
    updates["TERRAAGENT_SESSION_SECRET"] = secrets.token_hex(32)

out_lines = []
seen = set()
if target.is_file():
    for raw in target.read_text(encoding="utf-8").splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#") or "=" not in raw:
            out_lines.append(raw)
            continue
        key, _ = raw.split("=", 1)
        clean_key = key.strip()
        if clean_key in updates:
            out_lines.append(f"{clean_key}={updates[clean_key]}")
        else:
            out_lines.append(raw)
        seen.add(clean_key)

for key, value in updates.items():
    if key not in seen:
        out_lines.append(f"{key}={value}")
        seen.add(key)

target.parent.mkdir(parents=True, exist_ok=True)
tmp_path = target.with_name(target.name + ".tmp")
fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
try:
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write("\\n".join(out_lines).rstrip("\\n") + "\\n")
    os.chmod(tmp_path, 0o600)
    os.replace(tmp_path, target)
    os.chmod(target, 0o600)
finally:
    if tmp_path.exists():
        tmp_path.unlink()

mode = stat.S_IMODE(target.stat().st_mode)
present_keys = sorted(
    line.split("=", 1)[0].strip()
    for line in target.read_text(encoding="utf-8").splitlines()
    if line.strip() and not line.strip().startswith("#") and "=" in line
)
print(json.dumps({"secrets_file": str(target), "mode": oct(mode), "keys": present_keys}))
""".strip()


def find_sprite_cli() -> str:
    """Locate the Fly.io `sprite` CLI without mutating keyring state."""
    found = shutil.which("sprite")
    if found:
        return found
    candidate = Path.home() / ".local" / "bin" / "sprite"
    if candidate.is_file():
        return str(candidate)
    raise FileNotFoundError("Could not find `sprite` CLI in PATH or ~/.local/bin/sprite")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Provision owner password hash and Phase 4 env keys into Sprite secrets."
    )
    parser.add_argument("--sprite", default="terragent", help="Target Sprite name")
    parser.add_argument(
        "--owner-id",
        default="nunez-arzola-axel",
        help="Authenticated principal identifier stored in session cookies",
    )
    parser.add_argument(
        "--cors-origin",
        default="https://terragent-b6zq4.sprites.app",
        help="Allowed origin for credentialed CORS",
    )
    parser.add_argument(
        "--secrets-file",
        default="/home/sprite/.terraagent_secrets.env",
        help="Target env file inside the Sprite",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    sprite_bin = find_sprite_cli()

    print(
        f"Provisioning owner authentication on Sprite '{args.sprite}' "
        f"for owner principal '{args.owner_id}'.\n"
        "Input is hidden and hashed locally with PBKDF2-HMAC-SHA256 before stdin transfer."
    )
    first = getpass.getpass("Owner passphrase (min 16 chars): ")
    second = getpass.getpass("Confirm owner passphrase: ")

    if first != second:
        print("Error: passphrases do not match.", file=sys.stderr)
        return 1
    if len(first) < 16 or any(ch in first for ch in ("\n", "\r")):
        print("Error: passphrase must be at least 16 chars without newlines.", file=sys.stderr)
        return 1

    pw_hash = hash_owner_password(first)
    del first, second

    payload = json.dumps(
        {
            "secrets_file": args.secrets_file,
            "updates": {
                "TERRAAGENT_OWNER_USER_ID": args.owner_id.strip(),
                "TERRAAGENT_OWNER_PASSWORD_HASH": pw_hash,
                "TERRAAGENT_REQUIRE_SIGNED_AUTH": "true",
                "TERRAAGENT_COOKIE_SECURE": "true",
                "CORS_ALLOW_ORIGINS": args.cors_origin.strip(),
                "OPENROUTER_MODEL": "particle-ai/particle-1:free",
                "OPENROUTER_FALLBACK_MODELS": "baidu/ernie-5.5-flash-preview:free",
            },
        }
    )

    proc = subprocess.run(
        [sprite_bin, "exec", "-s", args.sprite, "--", "python3", "-c", REMOTE_MERGE_SCRIPT],
        input=payload,
        text=True,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        print(f"Sprite update failed (exit {proc.returncode}).", file=sys.stderr)
        if proc.stderr:
            print(proc.stderr.strip(), file=sys.stderr)
        return proc.returncode

    print(proc.stdout.strip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
