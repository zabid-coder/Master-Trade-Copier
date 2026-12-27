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
    assert 'version = "2.0.0"' in pyproject
    assert 'master-trade-copier = "trade_copier.launcher:main"' in pyproject

    spec_path = REPO_ROOT / "Master Trade Copier.spec"
    assert spec_path.is_file()
    spec_text = spec_path.read_text(encoding="utf-8")
    assert "trade_copier/launcher.py" in spec_text
    assert '("web", "web")' in spec_text
    assert '("MTC Logo.png", ".")' in spec_text

    workflow_path = REPO_ROOT / ".github" / "workflows" / "build.yml"
    assert workflow_path.is_file()
    wf_text = workflow_path.read_text(encoding="utf-8")
    for job_name in ("verify:", "package-macos:", "package-windows:", "publish-release:"):
        assert job_name in wf_text
