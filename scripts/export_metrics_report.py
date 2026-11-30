"""Generate a sanitized aggregate execution & cost metrics report from SQLite state."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from services.agent.context import StateStore  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export sanitized TerraAgent execution metrics.")
    parser.add_argument("--db-path", default=None, help="Path to SQLite state database.")
    parser.add_argument("--limit", type=int, default=100, help="Max recent metric rows to print.")
    args = parser.parse_args(argv)

    secrets_file = Path(
        os.getenv("TERRAAGENT_SECRETS_FILE", "/home/sprite/.terraagent_secrets.env")
    )
    if secrets_file.is_file():
        load_dotenv(secrets_file, override=False)

    store = StateStore(db_path=args.db_path)
    try:
        payload = {
            "summary": store.summarize_metrics(),
            "records": store.list_metrics(limit=args.limit),
        }
        print(json.dumps(payload, indent=2))
        return 0
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
