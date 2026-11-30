"""Securely transfer Tigris S3 credentials into the Fly.io Sprite secrets file.

Run this script interactively in your own terminal so credentials are read via
hidden prompt (`getpass`), passed strictly over stdin (never in shell history,
CLI arguments, logs, or source files), and merged atomically into
`/home/sprite/.terraagent_secrets.env` with `chmod 600`.
"""

from __future__ import annotations

import argparse
import getpass
import json
import shutil
import subprocess
import sys
from pathlib import Path

REMOTE_MERGE_SCRIPT = """
import json
import os
import stat
import sys
from pathlib import Path

payload = json.loads(sys.stdin.read())
target = Path(payload["secrets_file"])
updates = payload["updates"]

lines = []
seen = set()
if target.is_file():
    for raw in target.read_text(encoding="utf-8").splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#") or "=" not in raw:
            lines.append(raw)
            continue
        key, _ = raw.split("=", 1)
        clean_key = key.strip()
        if clean_key in updates:
            lines.append(f"{clean_key}={updates[clean_key]}")
            seen.add(clean_key)
        else:
            lines.append(raw)
            seen.add(clean_key)

for key, value in updates.items():
    if key not in seen:
        lines.append(f"{key}={value}")
        seen.add(key)

target.parent.mkdir(parents=True, exist_ok=True)
tmp_path = target.with_name(target.name + ".tmp")
fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
try:
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write("\\n".join(lines).rstrip("\\n") + "\\n")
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
        description="Safely merge Tigris S3 credentials into /home/sprite/.terraagent_secrets.env"
    )
    parser.add_argument("--sprite", default="terragent", help="Target Sprite name")
    parser.add_argument("--bucket", default="terrabase", help="Tigris bucket name")
    parser.add_argument(
        "--endpoint",
        default="https://t3.storage.dev",
        help="S3-compatible endpoint URL",
    )
    parser.add_argument("--region", default="auto", help="AWS/Tigris region")
    parser.add_argument("--backend", default="tigris", help="STORAGE_BACKEND setting")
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
        f"Configuring private Tigris bucket '{args.bucket}' on Sprite '{args.sprite}'.\n"
        "Input is hidden and piped directly over stdin (nothing written to shell history)."
    )
    access_key = getpass.getpass("AWS_ACCESS_KEY_ID: ").strip()
    secret_key = getpass.getpass("AWS_SECRET_ACCESS_KEY: ").strip()

    if not access_key or not secret_key:
        print(
            "Error: both AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY are required.", file=sys.stderr
        )
        return 1
    if any("\n" in val or "\r" in val for val in (access_key, secret_key)):
        print("Error: credentials must not contain newlines.", file=sys.stderr)
        return 1

    payload = json.dumps(
        {
            "secrets_file": args.secrets_file,
            "updates": {
                "STORAGE_BACKEND": args.backend,
                "BUCKET_NAME": args.bucket,
                "TIGRIS_BUCKET": args.bucket,
                "AWS_ENDPOINT_URL_S3": args.endpoint,
                "AWS_REGION": args.region,
                "AWS_ACCESS_KEY_ID": access_key,
                "AWS_SECRET_ACCESS_KEY": secret_key,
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
