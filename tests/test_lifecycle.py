from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import time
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
import os
import pathlib
import sys
home = os.environ.get("CODEX_HOME")
if not home or not pathlib.Path(home).is_dir():
    raise SystemExit(2)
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


def _failing_codex(tmp_path: Path) -> Path:
    executable = tmp_path / "codex-failing"
    executable.write_text(f"#!{sys.executable}\nraise SystemExit(1)\n", encoding="utf-8")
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


def test_install_probes_before_creating_codex_or_install_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = tmp_path / "state"
    codex_home = tmp_path / "codex-home"
    monkeypatch.setenv("CODEX_MULTIPROVIDER_HOME", str(state))
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    monkeypatch.setattr(macos.platform, "system", lambda: "Darwin")
    Config(real_codex=str(_failing_codex(tmp_path))).save()

    with pytest.raises(macos.CapabilityError):
        macos.install(install_node=False)

    assert not codex_home.exists()
    assert not (codex_home / "skills").exists()
    assert not install_root().exists()
    assert not (codex_home / "skills" / "luna-orchestrator").is_symlink()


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
    cli_path = Path(installed["cli_path"])
    assert cli_path.is_file()
    assert os.access(cli_path, os.X_OK)
    result = subprocess.run(
        [cli_path, "--help"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    assert "codex-multiprovider" in result.stdout
    skill_link = Path(installed["orchestrator_skill_path"])
    assert skill_link == codex_home / "skills" / "luna-orchestrator"
    assert set(installed["orchestrator_skill_paths"]) == set(
        macos.ORCHESTRATOR_SKILL_NAMES
    )
    for name in macos.ORCHESTRATOR_SKILL_NAMES:
        skill_link = codex_home / "skills" / name
        skill_target = install_root() / "skills" / name
        assert Path(installed["orchestrator_skill_paths"][name]) == skill_link
        assert skill_link.is_symlink()
        assert os.readlink(skill_link) == str(skill_target.resolve())
        for relative in macos.ORCHESTRATOR_SKILL_FILES:
            assert (skill_target / relative).read_bytes() == (
                ROOT / "skills" / name / relative
            ).read_bytes()
    receipt = json.loads(
        (install_root() / "install-receipt.json").read_text(encoding="utf-8")
    )
    assert receipt["schema"] == macos.INSTALL_RECEIPT_SCHEMA
    assert [skill["name"] for skill in receipt["skills"]] == list(
        macos.ORCHESTRATOR_SKILL_NAMES
    )
    assert stat.S_IMODE((install_root() / "install-receipt.json").stat().st_mode) == 0o600
    assert (install_root() / "openrouter-auth").is_file()
    assert (runtime_root() / "worker" / "claude_worker.mjs").is_file()
    assert (runtime_root() / "worker" / "package-lock.json").is_file()
    report = macos.doctor()
    assert report["checks"]["real_codex"]["ok"] is True
    assert report["checks"]["codex_protocol"]["ok"] is True
    assert report["checks"]["wrapper"]["ok"] is True
    assert report["checks"]["cli"]["ok"] is True
    assert report["checks"]["orchestrator_skill"]["ok"] is True
    assert macos.acceptance("openai")["passed"] is True
    removed = macos.uninstall()
    assert removed["accounts_preserved"] is True
    assert removed["skill_link_removed"] is True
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


def test_desktop_process_state_distinguishes_stale_and_integrated_runtime() -> None:
    executable = "/Applications/ChatGPT.app/Contents/MacOS/ChatGPT"
    stale = """\
625 1 625 /Applications/ChatGPT.app/Contents/MacOS/ChatGPT
1477 625 625 /Applications/ChatGPT.app/Contents/Resources/codex app-server
"""
    integrated = """\
625 1 625 /Applications/ChatGPT.app/Contents/MacOS/ChatGPT
1477 625 625 /venv/bin/python -m codex_multiprovider.mux app-server
1480 1477 1480 /Applications/ChatGPT.app/Contents/Resources/codex app-server
"""
    conflicted = integrated + """\
1900 1 1900 /Applications/ChatGPT.app/Contents/Resources/codex app-server
"""
    leaked_worker = integrated + """\
1901 1 1901 /opt/node /Users/person/.codex-multiprovider/runtime/worker/claude_worker.mjs
"""
    leaked_chronicle = """\
1902 1 625 /Applications/ChatGPT.app/Contents/Resources/codex_chronicle
"""

    assert macos._desktop_process_state("", executable) == "stopped"
    assert macos._desktop_process_state(stale, executable) == "stale"
    assert macos._desktop_process_state(integrated, executable) == "integrated"
    assert macos._desktop_process_state(conflicted, executable) == "conflicted"
    assert macos._desktop_process_state(leaked_worker, executable) == "conflicted"
    assert macos._desktop_process_state(leaked_chronicle, executable) == "conflicted"


def test_desktop_version_coherence_rejects_an_in_place_app_update(
    tmp_path: Path,
) -> None:
    app = tmp_path / "ChatGPT.app"
    real = app / "Contents" / "Resources" / "codex"
    version = (
        app
        / "Contents"
        / "Frameworks"
        / "Codex Framework.framework"
        / "Versions"
        / "151.0.7922.76"
    )
    version.mkdir(parents=True)
    real.parent.mkdir(parents=True)
    real.write_text("synthetic", encoding="utf-8")
    executable = app / "Contents" / "MacOS" / "ChatGPT"
    started_text = "Fri Aug  7 11:27:00 2026"
    started = time.mktime(time.strptime(started_text, "%a %b %d %H:%M:%S %Y"))
    processes = (
        f"625 1 625 {started_text} {executable}\n"
        f"626 625 625 {started_text} "
        f"{version}/Helpers/Codex (Renderer)\n"
    )
    os.utime(app, (started - 10, started - 10))

    assert macos._desktop_version_coherence(real, processes=processes) == (
        True,
        "running and on-disk desktop framework are 151.0.7922.76",
    )

    os.utime(app, (started + 60, started + 60))
    ok, detail = macos._desktop_version_coherence(real, processes=processes)
    assert ok is False
    assert detail == "desktop bundle changed after the running application started"


def test_desktop_version_coherence_rejects_a_running_version_mismatch(
    tmp_path: Path,
) -> None:
    app = tmp_path / "ChatGPT.app"
    real = app / "Contents" / "Resources" / "codex"
    versions = (
        app
        / "Contents"
        / "Frameworks"
        / "Codex Framework.framework"
        / "Versions"
    )
    (versions / "151.0.7922.76").mkdir(parents=True)
    real.parent.mkdir(parents=True)
    real.write_text("synthetic", encoding="utf-8")
    executable = app / "Contents" / "MacOS" / "ChatGPT"
    started_text = "Fri Aug  7 11:27:00 2026"
    started = time.mktime(time.strptime(started_text, "%a %b %d %H:%M:%S %Y"))
    os.utime(app, (started - 10, started - 10))
    processes = (
        f"625 1 625 {started_text} {executable}\n"
        f"626 625 625 {started_text} "
        f"{versions}/151.0.7922.71/Helpers/Codex (Renderer)\n"
    )

    ok, detail = macos._desktop_version_coherence(real, processes=processes)

    assert ok is False
    assert detail.endswith("151.0.7922.71 vs 151.0.7922.76")


def test_legacy_app_server_supervisors_must_be_disabled_and_unloaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    launch_agents = tmp_path / "LaunchAgents"
    launch_agents.mkdir()
    for label in macos.LEGACY_APP_SERVER_SUPERVISORS:
        (launch_agents / f"{label}.plist").write_text("synthetic", encoding="utf-8")

    def run(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if command[1] == "print-disabled":
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")
        return subprocess.CompletedProcess(command, 113, stdout="", stderr="")

    monkeypatch.setattr(macos.subprocess, "run", run)
    ok, detail = macos._legacy_app_server_supervisors_ready(launch_agents)
    assert ok is False
    assert "remain enabled" in detail

    disabled = "\n".join(
        f'\"{label}\" => disabled' for label in macos.LEGACY_APP_SERVER_SUPERVISORS
    )

    def disabled_run(
        command: list[str], **_kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        if command[1] == "print-disabled":
            return subprocess.CompletedProcess(command, 0, stdout=disabled, stderr="")
        return subprocess.CompletedProcess(command, 113, stdout="", stderr="")

    monkeypatch.setattr(macos.subprocess, "run", disabled_run)
    assert macos._legacy_app_server_supervisors_ready(launch_agents) == (
        True,
        "superseded app-server supervisors are retired",
    )


def test_install_replaces_the_owned_legacy_luna_worker_skill(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, codex_home = _prepare_install(tmp_path, monkeypatch)
    legacy_target = install_root() / "skills" / "luna-worker"
    legacy_target.mkdir(mode=0o700, parents=True)
    (legacy_target / "SKILL.md").write_text("legacy worker", encoding="utf-8")
    skills = codex_home / "skills"
    skills.mkdir(mode=0o700, parents=True)
    legacy_link = skills / "luna-worker"
    legacy_link.symlink_to(legacy_target.resolve(), target_is_directory=True)
    macos._write_legacy_install_receipt(legacy_link, legacy_target)

    installed = macos.install(install_node=False)

    new_link = Path(installed["orchestrator_skill_path"])
    assert new_link == skills / "luna-orchestrator"
    assert new_link.is_symlink()
    assert (skills / "opus-orchestrator").is_symlink()
    assert not legacy_link.exists()
    assert not legacy_link.is_symlink()
    assert not legacy_target.exists()
    assert macos._receipt_skill_paths() == (
        new_link,
        install_root() / "skills" / "luna-orchestrator",
    )


def test_install_migrates_the_schema_two_luna_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, codex_home = _prepare_install(tmp_path, monkeypatch)
    target = install_root() / "skills" / "luna-orchestrator"
    target.mkdir(mode=0o700, parents=True)
    skills = codex_home / "skills"
    skills.mkdir(mode=0o700, parents=True)
    link = skills / "luna-orchestrator"
    link.symlink_to(target.resolve(), target_is_directory=True)
    macos.atomic_json(
        install_root() / "install-receipt.json",
        {
            "schema": 2,
            "skill_name": "luna-orchestrator",
            "skill_link": str(link.absolute()),
            "skill_target": str(target.resolve()),
        },
    )

    installed = macos.install(install_node=False)

    receipt = json.loads(
        (install_root() / "install-receipt.json").read_text(encoding="utf-8")
    )
    assert receipt["schema"] == macos.INSTALL_RECEIPT_SCHEMA
    assert set(skill["name"] for skill in receipt["skills"]) == set(
        macos.ORCHESTRATOR_SKILL_NAMES
    )
    assert Path(installed["orchestrator_skill_paths"]["luna-orchestrator"]).is_symlink()
    assert Path(installed["orchestrator_skill_paths"]["opus-orchestrator"]).is_symlink()


def test_install_migrates_the_schema_three_two_skill_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, codex_home = _prepare_install(tmp_path, monkeypatch)
    skills = codex_home / "skills"
    skills.mkdir(mode=0o700, parents=True)
    records = []
    for name in macos.SCHEMA_THREE_SKILL_NAMES:
        target = install_root() / "skills" / name
        target.mkdir(mode=0o700, parents=True)
        link = skills / name
        link.symlink_to(target.resolve(), target_is_directory=True)
        records.append(
            {
                "name": name,
                "link": str(link.absolute()),
                "target": str(target.resolve()),
            }
        )
    macos.atomic_json(
        install_root() / "install-receipt.json",
        {"schema": 3, "skills": records},
    )

    installed = macos.install(install_node=False)

    receipt = json.loads(
        (install_root() / "install-receipt.json").read_text(encoding="utf-8")
    )
    assert receipt["schema"] == macos.INSTALL_RECEIPT_SCHEMA
    assert [skill["name"] for skill in receipt["skills"]] == list(
        macos.ORCHESTRATOR_SKILL_NAMES
    )
    for name in macos.ORCHESTRATOR_SKILL_NAMES:
        assert Path(installed["orchestrator_skill_paths"][name]).is_symlink()


def test_uninstall_reads_the_schema_two_luna_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, codex_home = _prepare_install(tmp_path, monkeypatch)
    target = install_root() / "skills" / "luna-orchestrator"
    target.mkdir(mode=0o700, parents=True)
    skills = codex_home / "skills"
    skills.mkdir(mode=0o700, parents=True)
    link = skills / "luna-orchestrator"
    link.symlink_to(target.resolve(), target_is_directory=True)
    macos.atomic_json(
        install_root() / "install-receipt.json",
        {
            "schema": 2,
            "skill_name": "luna-orchestrator",
            "skill_link": str(link.absolute()),
            "skill_target": str(target.resolve()),
        },
    )

    removed = macos.uninstall()

    assert removed["skill_link_removed"] is True
    assert removed["skill_links_removed"] == ["luna-orchestrator"]
    assert not link.is_symlink()


def test_install_rolls_back_links_created_before_a_later_skill_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _prepare_install(tmp_path, monkeypatch)
    original = Path.symlink_to

    def fail_opus(link: Path, target: Path, *, target_is_directory: bool) -> None:
        if link.name == "opus-orchestrator":
            raise OSError("synthetic Opus link failure")
        original(link, target, target_is_directory=target_is_directory)

    monkeypatch.setattr(Path, "symlink_to", fail_opus)
    with pytest.raises(OSError, match="synthetic Opus link failure"):
        macos.install(install_node=False)

    skills = Path(os.environ["CODEX_HOME"]) / "skills"
    assert not (skills / "luna-orchestrator").is_symlink()
    assert not (skills / "opus-orchestrator").is_symlink()
    assert not (install_root() / "install-receipt.json").exists()


def test_orchestrator_install_is_idempotent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _prepare_install(tmp_path, monkeypatch)

    first = macos.install(install_node=False)
    watched_paths = [
        Path(first["codex_cli_path"]),
        Path(first["cli_path"]),
        install_root() / "openrouter-auth",
        install_root() / "install-receipt.json",
    ]
    watched_paths.extend(
        install_root() / "skills" / name / relative
        for name in macos.ORCHESTRATOR_SKILL_NAMES
        for relative in macos.ORCHESTRATOR_SKILL_FILES
    )
    before = {
        path: (path.stat().st_ino, path.stat().st_mtime_ns) for path in watched_paths
    }
    second = macos.install(install_node=False)

    assert second["cli_path"] == first["cli_path"]
    assert second["orchestrator_skill_path"] == first["orchestrator_skill_path"]
    assert {
        path: (path.stat().st_ino, path.stat().st_mtime_ns) for path in watched_paths
    } == before
    for name in macos.ORCHESTRATOR_SKILL_NAMES:
        skill_link = Path(second["orchestrator_skill_paths"][name])
        assert skill_link.is_symlink()
        assert os.readlink(skill_link) == str(
            (install_root() / "skills" / name).resolve()
        )


def test_install_refuses_an_unattested_exact_skill_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, codex_home = _prepare_install(tmp_path, monkeypatch)
    skills = codex_home / "skills"
    skills.mkdir(mode=0o755, parents=True)
    target = (install_root() / "skills" / "luna-orchestrator").resolve()
    link = skills / "luna-orchestrator"
    link.symlink_to(target, target_is_directory=True)

    with pytest.raises(macos.LifecycleError, match="refusing to replace"):
        macos.install(install_node=False)

    assert link.is_symlink()
    assert os.readlink(link) == str(target)
    assert not install_root().exists()


def test_install_preserves_existing_safe_codex_directory_modes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, codex_home = _prepare_install(tmp_path, monkeypatch)
    codex_home.mkdir(mode=0o755)
    skills = codex_home / "skills"
    skills.mkdir(mode=0o755)
    codex_home.chmod(0o755)
    skills.chmod(0o755)

    macos.install(install_node=False)

    assert stat.S_IMODE(codex_home.stat().st_mode) == 0o755
    assert stat.S_IMODE(skills.stat().st_mode) == 0o755


def test_install_rejects_group_or_other_writable_codex_directories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, codex_home = _prepare_install(tmp_path, monkeypatch)
    codex_home.mkdir(mode=0o755)
    skills = codex_home / "skills"
    skills.mkdir(mode=0o755)
    codex_home.chmod(0o775)
    skills.chmod(0o755)

    with pytest.raises(macos.LifecycleError, match="group- or other-writable"):
        macos.install(install_node=False)

    codex_home.chmod(0o755)
    skills.chmod(0o775)
    with pytest.raises(macos.LifecycleError, match="group- or other-writable"):
        macos.install(install_node=False)

    assert not install_root().exists()


def test_orchestrator_health_rejects_codex_directory_mode_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, codex_home = _prepare_install(tmp_path, monkeypatch)
    macos.install(install_node=False)
    skills = codex_home / "skills"

    for directory in (codex_home, skills):
        directory.chmod(0o775)
        assert macos.doctor()["checks"]["orchestrator_skill"]["ok"] is False
        assert macos.acceptance("openai")["passed"] is False
        directory.chmod(0o700)


def test_orchestrator_health_rejects_tampered_skill_until_reinstall(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _prepare_install(tmp_path, monkeypatch)
    macos.install(install_node=False)
    target = install_root() / "skills" / "luna-orchestrator"
    tampered = target / "SKILL.md"
    tampered.write_bytes(b"tampered orchestrator skill\n")

    assert macos.doctor()["checks"]["orchestrator_skill"]["ok"] is False
    assert macos.acceptance("openai")["passed"] is False

    macos.install(install_node=False)
    assert macos.doctor()["checks"]["orchestrator_skill"]["ok"] is True

    tampered.chmod(0o644)
    assert macos.doctor()["checks"]["orchestrator_skill"]["ok"] is False
    assert macos.acceptance("openai")["passed"] is False

    macos.install(install_node=False)

    for relative in macos.ORCHESTRATOR_SKILL_FILES:
        installed = target / relative
        assert installed.read_bytes() == (
            ROOT / "skills" / "luna-orchestrator" / relative
        ).read_bytes()
        assert stat.S_IMODE(installed.stat().st_mode) == 0o600
    opus_target = install_root() / "skills" / "opus-orchestrator"
    for relative in macos.ORCHESTRATOR_SKILL_FILES:
        installed = opus_target / relative
        assert installed.read_bytes() == (
            ROOT / "skills" / "opus-orchestrator" / relative
        ).read_bytes()
        assert stat.S_IMODE(installed.stat().st_mode) == 0o600
    assert macos.doctor()["checks"]["orchestrator_skill"]["ok"] is True
    assert macos.acceptance("openai")["passed"] is True


def test_orchestrator_health_requires_the_install_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _prepare_install(tmp_path, monkeypatch)
    macos.install(install_node=False)
    (install_root() / "install-receipt.json").unlink()

    assert macos.doctor()["checks"]["orchestrator_skill"]["ok"] is False
    assert macos.acceptance("openai")["passed"] is False


def test_orchestrator_install_refuses_an_unowned_destination(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, codex_home = _prepare_install(tmp_path, monkeypatch)
    conflicting = codex_home / "skills" / "luna-orchestrator"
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
    original_link = Path(installed["orchestrator_skill_path"])
    original_opus_link = Path(
        installed["orchestrator_skill_paths"]["opus-orchestrator"]
    )
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "different-codex-home"))
    assert macos.doctor()["checks"]["orchestrator_skill"]["ok"] is False

    removed = macos.uninstall()

    assert removed["skill_link_removed"] is True
    assert not original_link.exists()
    assert not original_link.is_symlink()
    assert not original_opus_link.exists()
    assert not original_opus_link.is_symlink()


def test_reinstall_moves_the_owned_skill_link_between_codex_homes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, first_home = _prepare_install(tmp_path, monkeypatch)
    first = macos.install(install_node=False)
    first_link = Path(first["orchestrator_skill_path"])
    first_opus_link = Path(first["orchestrator_skill_paths"]["opus-orchestrator"])
    second_home = tmp_path / "second-codex-home"
    monkeypatch.setenv("CODEX_HOME", str(second_home))

    second = macos.install(install_node=False)
    second_link = Path(second["orchestrator_skill_path"])
    second_opus_link = Path(second["orchestrator_skill_paths"]["opus-orchestrator"])

    assert first_link == first_home / "skills" / "luna-orchestrator"
    assert not first_link.exists()
    assert not first_link.is_symlink()
    assert first_opus_link == first_home / "skills" / "opus-orchestrator"
    assert not first_opus_link.exists()
    assert not first_opus_link.is_symlink()
    assert second_link == second_home / "skills" / "luna-orchestrator"
    assert second_link.is_symlink()
    assert second_opus_link == second_home / "skills" / "opus-orchestrator"
    assert second_opus_link.is_symlink()
    assert macos.doctor()["checks"]["orchestrator_skill"]["ok"] is True
    assert macos.uninstall()["skill_link_removed"] is True
    assert not second_link.is_symlink()


def test_failed_home_migration_preserves_the_previous_route_and_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _prepare_install(tmp_path, monkeypatch)
    first = macos.install(install_node=False)
    first_link = Path(first["orchestrator_skill_path"])
    first_opus_link = Path(first["orchestrator_skill_paths"]["opus-orchestrator"])
    target = (install_root() / "skills" / "luna-orchestrator").resolve()
    second_home = tmp_path / "second-codex-home"
    second_link = second_home / "skills" / "luna-orchestrator"
    second_opus_link = second_home / "skills" / "opus-orchestrator"
    monkeypatch.setenv("CODEX_HOME", str(second_home))
    original = Path.symlink_to

    def fail_new_link(link: Path, target: Path, *, target_is_directory: bool) -> None:
        raise OSError("synthetic migration failure")

    monkeypatch.setattr(Path, "symlink_to", fail_new_link)
    with pytest.raises(OSError, match="synthetic migration failure"):
        macos.install(install_node=False)
    monkeypatch.setattr(Path, "symlink_to", original)

    assert first_link.is_symlink()
    assert first_opus_link.is_symlink()
    assert not second_link.is_symlink()
    assert not second_opus_link.is_symlink()
    assert macos._receipt_skill_paths() == (first_link, target)
    assert macos.uninstall()["skill_link_removed"] is True
    assert not first_link.is_symlink()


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

    assert macos.uninstall()["skill_link_removed"] is False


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
        [installed["cli_path"], "sentinel"],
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
    skill_link = Path(installed["orchestrator_skill_path"])
    skill_link.unlink()
    skill_link.write_text("user replacement", encoding="utf-8")
    opus_link = Path(installed["orchestrator_skill_paths"]["opus-orchestrator"])

    removed = macos.uninstall()

    assert removed["skill_link_removed"] is True
    assert removed["skill_links_removed"] == [
        "opus-orchestrator",
        "deepseek-orchestrator",
    ]
    assert skill_link.read_text(encoding="utf-8") == "user replacement"
    assert not opus_link.is_symlink()


def test_kimi_acceptance_executes_but_never_returns_credential(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _prepare_install(tmp_path, monkeypatch)
    Config(
        real_codex=str(_fake_codex(tmp_path)),
        openrouter_api_key="synthetic-secret",
    ).save()
    macos.install(install_node=False)
    report = macos.acceptance("kimi")
    assert report["passed"] is True
    assert report["checks"]["openrouter_credential"]["detail"] == "auth helper succeeded"
    assert "synthetic-secret" not in json.dumps(report)
