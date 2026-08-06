from __future__ import annotations

import os
from pathlib import Path
from typing import Any


class ClaudeError(RuntimeError):
    pass


BUILTIN_PERMISSION_POLICIES: dict[str, dict[str, Any]] = {
    ":danger-full-access": {"type": "dangerFullAccess"},
    ":workspace": {
        "type": "workspaceWrite",
        "networkAccess": False,
        "writableRoots": [],
    },
    ":read-only": {"type": "readOnly", "networkAccess": False},
}


def permission_contract(params: dict[str, Any], cwd: str) -> dict[str, Any]:
    value = params.get("sandboxPolicy")
    if value is None and isinstance(params.get("permissions"), str):
        value = BUILTIN_PERMISSION_POLICIES.get(params["permissions"])
    if value is None and isinstance(params.get("sandbox"), str):
        value = {
            "danger-full-access": {"type": "dangerFullAccess"},
            "workspace-write": {
                "type": "workspaceWrite",
                "networkAccess": False,
                "writableRoots": [],
            },
            "read-only": {"type": "readOnly", "networkAccess": False},
        }.get(params["sandbox"])
    if not isinstance(value, dict):
        raise ClaudeError("Claude turn has no translatable Codex sandbox policy")
    mode = value.get("type")
    if mode not in {"dangerFullAccess", "workspaceWrite", "readOnly"}:
        raise ClaudeError("Claude turn has an unsupported Codex sandbox policy")
    approval = params.get("approvalPolicy")
    if approval not in {"never", "on-request", "untrusted"}:
        raise ClaudeError("Claude turn has an unsupported Codex approval policy")
    network = value.get("networkAccess", False)
    if type(network) is not bool:
        raise ClaudeError("Claude sandbox network access is invalid")
    writable = value.get("writableRoots", [])
    runtime_value = params.get("runtimeWorkspaceRoots")
    runtime = [] if runtime_value is None else runtime_value
    if not isinstance(writable, list) or not isinstance(runtime, list):
        raise ClaudeError("Claude sandbox roots are invalid")
    if any(not isinstance(item, str) for item in [*writable, *runtime]):
        raise ClaudeError("Claude sandbox roots are invalid")
    cwd_path = policy_path(cwd, cwd)
    roots: list[Path] = [cwd_path]
    if mode == "workspaceWrite":
        for item in [*writable, *runtime]:
            path = policy_path(item, cwd)
            if path not in roots:
                roots.append(path)
    if mode == "dangerFullAccess":
        sdk = {"enabled": False}
    else:
        filesystem = (
            {"allowWrite": [str(path) for path in roots]}
            if mode == "workspaceWrite"
            else {"allowWrite": [], "denyWrite": [str(cwd_path)]}
        )
        sdk = {
            "enabled": True,
            "failIfUnavailable": True,
            "autoAllowBashIfSandboxed": False,
            "allowUnsandboxedCommands": False,
            "excludedCommands": [],
            "filesystem": filesystem,
            "network": (
                {"allowLocalBinding": False, "allowUnixSockets": []}
                if network
                else {
                    "allowedDomains": [],
                    "strictAllowlist": True,
                    "allowLocalBinding": False,
                    "allowUnixSockets": [],
                }
            ),
        }
    return {
        "mode": mode,
        "approval": approval,
        "network_access": mode == "dangerFullAccess" or network,
        "writable_roots": [str(path) for path in roots] if mode == "workspaceWrite" else [],
        "sdk": sdk,
    }


def policy_path(value: str, cwd: str) -> Path:
    path = Path(value).expanduser()
    return (Path(cwd) / path if not path.is_absolute() else path).resolve(strict=False)


def path_within(path: Path, root: Path) -> bool:
    try:
        return os.path.commonpath((str(path), str(root))) == str(root)
    except ValueError:
        return False
