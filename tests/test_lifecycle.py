from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from codex_multiprovider.config import Config
from codex_multiprovider.lifecycle import macos
from codex_multiprovider.paths import accounts_root, install_root, runtime_root

ROOT = Path(__file__).resolve().parents[1]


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


def _prepare_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path]:
    state = tmp_path / "state"
    codex_home = tmp_path / "codex-home"
    monkeypatch.setenv("CODEX_MULTIPROVIDER_HOME", str(state))
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    monkeypatch.setattr(macos.platform, "system", lambda: "Darwin")
    Config(real_codex=str(_fake_codex(tmp_path))).save()
    return state, codex_home


def test_install_doctor_acceptance_and_uninstall_preserve_accounts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, codex_home = _prepare_install(tmp_path, monkeypatch)
    accounts_root().mkdir(parents=True)
    sentinel = accounts_root() / "preserve-me"
    sentinel.write_text("synthetic", encoding="utf-8")
    installed = macos.install(install_node=False)
    assert installed["installed"] is True
    assert Path(installed["codex_cli_path"]).is_file()
    worker_cli = Path(installed["worker_cli_path"])
    assert worker_cli.is_file()
    assert os.access(worker_cli, os.X_OK)
    result = subprocess.run(
        [worker_cli, "--help"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    assert "codex-multiprovider" in result.stdout
    skill_link = Path(installed["luna_skill_path"])
    skill_target = install_root() / "skills" / "luna-worker"
    assert skill_link == codex_home / "skills" / "luna-worker"
    assert skill_link.is_symlink()
    assert os.readlink(skill_link) == str(skill_target.resolve())
    for relative in macos.LUNA_SKILL_FILES:
        assert (skill_target / relative).read_bytes() == (
            ROOT / "skills" / "luna-worker" / relative
        ).read_bytes()
    assert stat.S_IMODE((install_root() / "install-receipt.json").stat().st_mode) == 0o600
    assert (install_root() / "openrouter-auth").is_file()
    assert (runtime_root() / "worker" / "claude_worker.mjs").is_file()
    assert (runtime_root() / "worker" / "package-lock.json").is_file()
    report = macos.doctor()
    assert report["checks"]["real_codex"]["ok"] is True
    assert report["checks"]["codex_protocol"]["ok"] is True
    assert report["checks"]["wrapper"]["ok"] is True
    assert report["checks"]["luna_worker_cli"]["ok"] is True
    assert report["checks"]["luna_skill"]["ok"] is True
    assert macos.acceptance("openai")["passed"] is True
    removed = macos.uninstall()
    assert removed["accounts_preserved"] is True
    assert removed["luna_skill_link_removed"] is True
    assert not skill_link.exists()
    assert not skill_link.is_symlink()
    assert not install_root().exists()
    assert not runtime_root().exists()
    assert sentinel.read_text(encoding="utf-8") == "synthetic"


def test_install_never_arms_account_continuity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _prepare_install(tmp_path, monkeypatch)
    macos.install(install_node=False)
    account_state = accounts_root() / "state.json"
    assert not account_state.exists()


def test_luna_install_is_idempotent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _prepare_install(tmp_path, monkeypatch)

    first = macos.install(install_node=False)
    second = macos.install(install_node=False)

    assert second["worker_cli_path"] == first["worker_cli_path"]
    assert second["luna_skill_path"] == first["luna_skill_path"]
    skill_link = Path(second["luna_skill_path"])
    assert skill_link.is_symlink()
    assert os.readlink(skill_link) == str((install_root() / "skills" / "luna-worker").resolve())


def test_luna_install_refuses_an_unowned_destination(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, codex_home = _prepare_install(tmp_path, monkeypatch)
    conflicting = codex_home / "skills" / "luna-worker"
    codex_home.mkdir(mode=0o755)
    codex_home.chmod(0o755)
    (codex_home / "skills").mkdir(mode=0o755)
    (codex_home / "skills").chmod(0o755)
    conflicting.mkdir(parents=True)
    sentinel = conflicting / "preserve-me"
    sentinel.write_text("user-owned", encoding="utf-8")

    with pytest.raises(macos.LifecycleError, match="refusing to replace"):
        macos.install(install_node=False)

    assert sentinel.read_text(encoding="utf-8") == "user-owned"
    assert not install_root().exists()
    assert stat.S_IMODE(codex_home.stat().st_mode) == 0o755
    assert stat.S_IMODE((codex_home / "skills").stat().st_mode) == 0o755


def test_uninstall_uses_receipt_after_codex_home_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _prepare_install(tmp_path, monkeypatch)
    installed = macos.install(install_node=False)
    original_link = Path(installed["luna_skill_path"])
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "different-codex-home"))
    assert macos.doctor()["checks"]["luna_skill"]["ok"] is False

    removed = macos.uninstall()

    assert removed["luna_skill_link_removed"] is True
    assert not original_link.exists()
    assert not original_link.is_symlink()


def test_reinstall_moves_the_owned_skill_link_between_codex_homes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, first_home = _prepare_install(tmp_path, monkeypatch)
    first = macos.install(install_node=False)
    first_link = Path(first["luna_skill_path"])
    second_home = tmp_path / "second-codex-home"
    monkeypatch.setenv("CODEX_HOME", str(second_home))

    second = macos.install(install_node=False)
    second_link = Path(second["luna_skill_path"])

    assert first_link == first_home / "skills" / "luna-worker"
    assert not first_link.exists()
    assert not first_link.is_symlink()
    assert second_link == second_home / "skills" / "luna-worker"
    assert second_link.is_symlink()
    assert macos.doctor()["checks"]["luna_skill"]["ok"] is True
    assert macos.uninstall()["luna_skill_link_removed"] is True
    assert not second_link.is_symlink()


def test_install_receipt_precedes_skill_link_creation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _prepare_install(tmp_path, monkeypatch)
    original = Path.symlink_to

    def fail_after_receipt(link: Path, target: Path, *, target_is_directory: bool) -> None:
        assert (install_root() / "install-receipt.json").is_file()
        raise OSError("synthetic symlink failure")

    monkeypatch.setattr(Path, "symlink_to", fail_after_receipt)
    with pytest.raises(OSError, match="synthetic symlink failure"):
        macos.install(install_node=False)
    monkeypatch.setattr(Path, "symlink_to", original)

    assert macos.uninstall()["luna_skill_link_removed"] is False


def test_launcher_handles_shell_metacharacters_in_the_interpreter_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _prepare_install(tmp_path, monkeypatch)
    actual_python = sys.executable
    interpreter = tmp_path / "venv-$HOME" / "python"
    interpreter.parent.mkdir()
    interpreter.write_text(
        f"#!{actual_python}\n"
        "import sys\n"
        "print('|'.join(sys.argv[1:]))\n",
        encoding="utf-8",
    )
    interpreter.chmod(0o700)
    monkeypatch.setattr(macos.sys, "executable", str(interpreter))

    installed = macos.install(install_node=False)
    result = subprocess.run(
        [installed["worker_cli_path"], "sentinel"],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0
    assert result.stdout.strip() == "-m|codex_multiprovider.cli|sentinel"


def test_uninstall_preserves_a_replaced_skill_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _prepare_install(tmp_path, monkeypatch)
    installed = macos.install(install_node=False)
    skill_link = Path(installed["luna_skill_path"])
    skill_link.unlink()
    skill_link.write_text("user replacement", encoding="utf-8")

    removed = macos.uninstall()

    assert removed["luna_skill_link_removed"] is False
    assert skill_link.read_text(encoding="utf-8") == "user replacement"


def test_kimi_acceptance_executes_but_never_returns_credential(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _prepare_install(tmp_path, monkeypatch)
    Config(
        real_codex=str(_fake_codex(tmp_path)),
        openrouter_credential_command="/usr/bin/printf synthetic-secret",
    ).save()
    macos.install(install_node=False)
    report = macos.acceptance("kimi")
    assert report["passed"] is True
    assert report["checks"]["openrouter_credential"]["detail"] == "credential command succeeded"
    assert "synthetic-secret" not in json.dumps(report)
