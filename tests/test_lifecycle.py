from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from codex_multiprovider.config import Config
from codex_multiprovider.lifecycle import macos
from codex_multiprovider.paths import accounts_root, install_root, runtime_root


def _fake_codex(tmp_path: Path) -> Path:
    executable = tmp_path / "codex"
    executable.write_text(
        f"""#!{sys.executable}
import json
import sys
for line in sys.stdin:
    message = json.loads(line)
    if "id" not in message:
        continue
    method = message.get("method")
    if method == "initialize":
        result = {{"userAgent": "codex-synthetic/1"}}
    elif method == "model/list":
        result = {{"data": [{{
            "model": "gpt-synthetic",
            "displayName": "Synthetic",
            "supportedReasoningEfforts": [],
        }}]}}
    else:
        result = {{}}
    print(json.dumps({{"id": message["id"], "result": result}}), flush=True)
""",
        encoding="utf-8",
    )
    executable.chmod(0o700)
    return executable


def test_install_doctor_acceptance_and_uninstall_preserve_accounts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = tmp_path / "state"
    monkeypatch.setenv("CODEX_MULTIPROVIDER_HOME", str(state))
    monkeypatch.setattr(macos.platform, "system", lambda: "Darwin")
    Config(real_codex=str(_fake_codex(tmp_path))).save()
    accounts_root().mkdir(parents=True)
    sentinel = accounts_root() / "preserve-me"
    sentinel.write_text("synthetic", encoding="utf-8")
    installed = macos.install(install_node=False)
    assert installed["installed"] is True
    assert Path(installed["codex_cli_path"]).is_file()
    assert (install_root() / "openrouter-auth").is_file()
    assert (runtime_root() / "worker" / "claude_worker.mjs").is_file()
    assert (runtime_root() / "worker" / "package-lock.json").is_file()
    report = macos.doctor()
    assert report["checks"]["real_codex"]["ok"] is True
    assert report["checks"]["codex_protocol"]["ok"] is True
    assert report["checks"]["wrapper"]["ok"] is True
    assert macos.acceptance("openai")["passed"] is True
    removed = macos.uninstall()
    assert removed["accounts_preserved"] is True
    assert not install_root().exists()
    assert not runtime_root().exists()
    assert sentinel.read_text(encoding="utf-8") == "synthetic"


def test_install_never_arms_account_continuity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CODEX_MULTIPROVIDER_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(macos.platform, "system", lambda: "Darwin")
    Config(real_codex=str(_fake_codex(tmp_path))).save()
    macos.install(install_node=False)
    account_state = accounts_root() / "state.json"
    assert not account_state.exists()


def test_kimi_acceptance_executes_but_never_returns_credential(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CODEX_MULTIPROVIDER_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(macos.platform, "system", lambda: "Darwin")
    Config(
        real_codex=str(_fake_codex(tmp_path)),
        openrouter_credential_command="/usr/bin/printf synthetic-secret",
    ).save()
    macos.install(install_node=False)
    report = macos.acceptance("kimi")
    assert report["passed"] is True
    assert report["checks"]["openrouter_credential"]["detail"] == "credential command succeeded"
    assert "synthetic-secret" not in json.dumps(report)
