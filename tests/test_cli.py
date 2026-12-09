"""The `recheck` command: declared entry point, clear exit when the key or the folder is missing (no model call)."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from auditor import __main__ as cli, config  # noqa: E402


def test_console_entry_point_declared():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'recheck = "auditor.__main__:main"' in text


def test_env_example_lists_the_evaluated_key_only():
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert "ANTHROPIC_API_KEY=\n" in text and "GEMINI" not in text


def test_missing_key_exits_with_instructions(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "PROVIDER", "anthropic")
    monkeypatch.setattr(config, "DEV_CACHE_ONLY", False)
    monkeypatch.delenv(config.ANTHROPIC_API_KEY_ENV, raising=False)
    monkeypatch.setattr(cli, "load_env", lambda: None)
    monkeypatch.setattr(sys, "argv", ["recheck", "run", str(tmp_path)])
    with pytest.raises(SystemExit, match="ANTHROPIC_API_KEY is not set. Copy .env.example to .env"):
        cli.main()


def test_missing_folder_exits(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "PROVIDER", "anthropic")
    monkeypatch.setenv(config.ANTHROPIC_API_KEY_ENV, "x")
    monkeypatch.setattr(cli, "load_env", lambda: None)
    monkeypatch.setattr(sys, "argv", ["recheck", "run", str(tmp_path / "nope")])
    with pytest.raises(SystemExit, match="folder not found"):
        cli.main()
