from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_launcher_smoke_test_cli() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "trade_copier.launcher", "--smoke-test"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    assert len(lines) == 1, f"Expected single-line JSON output, got: {proc.stdout!r}"
    payload = json.loads(lines[0])
    assert payload["success"] is True
    assert payload["name"] == "Master Trade Copier"
    assert payload["version"] == "2.0.0"
    assert payload["symbols"] >= 15
    assert payload["paper_roundtrip"] is True
    assert payload["assets_ok"] is True


def test_packaging_and_release_metadata() -> None:
    pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "[build-system]" in pyproject
    assert 'requires = ["setuptools>=77"]' in pyproject
    assert 'build-backend = "setuptools.build_meta"' in pyproject
    assert 'version = "2.0.0"' in pyproject
    assert 'license = "MIT"' in pyproject
    assert 'master-trade-copier = "trade_copier.launcher:main"' in pyproject
    assert "[tool.setuptools.packages.find]" in pyproject
    assert 'include = ["trade_copier*"]' in pyproject

    spec_path = REPO_ROOT / "Master Trade Copier.spec"
    assert spec_path.is_file()
    spec_text = spec_path.read_text(encoding="utf-8")
    assert "trade_copier/launcher.py" in spec_text
    assert '("web", "web")' in spec_text
    assert '("MTC Logo.png", ".")' in spec_text
    assert 'collect_submodules("telethon")' in spec_text
    assert "MetaTrader5" in spec_text

    workflow_path = REPO_ROOT / ".github" / "workflows" / "build.yml"
    assert workflow_path.is_file()
    wf_text = workflow_path.read_text(encoding="utf-8")
    for job_name in ("verify:", "package-macos:", "package-windows:", "publish-release:"):
        assert job_name in wf_text
    assert wf_text.count('.[dev,telegram,mt5]') == 1
    macos_block = wf_text.split("package-macos:", 1)[1].split("package-windows:", 1)[0]
    windows_block = wf_text.split("package-windows:", 1)[1].split("publish-release:", 1)[0]
    assert '.[dev]' in macos_block and "mt5" not in macos_block
    assert '.[dev,telegram,mt5]' in windows_block


def test_frozen_macos_data_dir_and_browser_url(monkeypatch) -> None:
    from trade_copier import launcher, runtime_config

    monkeypatch.setattr(runtime_config.sys, "frozen", True, raising=False)
    monkeypatch.setattr(runtime_config.sys, "platform", "darwin")
    data_dir = runtime_config.default_data_dir({})
    assert data_dir.as_posix().endswith("Library/Application Support/MasterTradeCopier")

    assert launcher._browser_url("0.0.0.0", 9000) == "http://127.0.0.1:9000"
    assert launcher._browser_url("::", 9001) == "http://127.0.0.1:9001"
    assert launcher._browser_url("::1", 9002) == "http://[::1]:9002"
    assert launcher._browser_url("127.0.0.1", 8787) == "http://127.0.0.1:8787"
