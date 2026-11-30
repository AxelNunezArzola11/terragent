"""Step 1 skeleton, layout, and configuration tests."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

REQUIRED_STEP1_PATHS = [
    ".env.example",
    ".gitignore",
    "pyproject.toml",
    "services/agent/__init__.py",
    "services/agent/README.md",
    "services/discovery/__init__.py",
    "services/discovery/README.md",
    "services/geo/__init__.py",
    "services/geo/README.md",
    "services/data/__init__.py",
    "services/data/README.md",
    "services/processing/__init__.py",
    "services/processing/README.md",
    "services/storage/__init__.py",
    "services/storage/README.md",
    "services/scheduler/__init__.py",
    "services/scheduler/README.md",
    "tests/__init__.py",
    "tests/test_skeleton.py",
    "docs/mvp/README.md",
    "docs/mvp/sprite-envelope.md",
    "docs/mvp/connector.md",
    "docs/mvp/state-store.md",
]

REQUIRED_ENV_KEYS = {
    "NASA_MCP_URL",
    "EARTHDATA_USERNAME",
    "TRIGGER_SHARED_SECRET",
    "LOCAL_DL_HMAC_KEY",
    "STORAGE_BACKEND",
    "TIGRIS_BUCKET",
    "AWS_ENDPOINT_URL_S3",
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "STATE_DB_PATH",
    "MODEL_CONNECTOR",
    "OLLAMA_CONNECTOR",
    "AI_PROVIDER_ORDER",
    "OPENROUTER_MODEL",
    "OLLAMA_MODEL",
    "JOB_BUDGET_WALL_MIN",
    "JOB_BUDGET_RAM_GB",
    "JOB_BUDGET_SCRATCH_GB",
    "JOB_BUDGET_OUTPUT_GB",
    "JOB_BUDGET_TOKENS",
    "JOB_BUDGET_SPEND_USD",
}


def test_step1_layout_exists() -> None:
    """Assert every Step 1 required file path exists."""
    missing = [rel for rel in REQUIRED_STEP1_PATHS if not (ROOT / rel).exists()]
    assert not missing, f"Missing Step 1 paths: {missing}"


def test_env_example_keys_present_and_secrets_empty() -> None:
    """Assert .env.example declares all required keys and contains no secret values."""
    env_example = (ROOT / ".env.example").read_text(encoding="utf-8")
    parsed: dict[str, str] = {}
    for raw_line in env_example.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        parsed[k.strip()] = v.strip()

    assert REQUIRED_ENV_KEYS.issubset(parsed.keys())
    for secret_key in (
        "EARTHDATA_USERNAME",
        "TRIGGER_SHARED_SECRET",
        "LOCAL_DL_HMAC_KEY",
        "TIGRIS_BUCKET",
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "MODEL_CONNECTOR",
        "OLLAMA_CONNECTOR",
    ):
        assert parsed[secret_key] == "", f"{secret_key} must have empty value in .env.example"


def test_gitignore_excludes_dotenv_and_runtime_artifacts() -> None:
    """Assert .gitignore excludes .env, .venv, runs, and SQLite files."""
    gi = (ROOT / ".gitignore").read_text(encoding="utf-8")
    for pattern in (".env", ".venv/", "runs/", "*.db"):
        assert pattern in gi


def test_service_packages_importable() -> None:
    """Assert all service packages import cleanly."""
    import services.agent
    import services.data
    import services.discovery
    import services.geo
    import services.processing
    import services.scheduler
    import services.storage

    assert all(
        m is not None
        for m in (
            services.agent,
            services.data,
            services.discovery,
            services.geo,
            services.processing,
            services.scheduler,
            services.storage,
        )
    )
