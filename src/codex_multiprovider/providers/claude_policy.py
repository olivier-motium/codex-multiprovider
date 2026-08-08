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
    if isinstance(value, dict) and value.get("type") in {"managed", "disabled", "external"}:
        value = _canonical_permission_policy(
            value,
            cwd,
            params.get("runtimeWorkspaceRoots"),
        )
    permissions = params.get("permissions")
    permission_profile = params.get("permissionProfile")
    if value is None and isinstance(permissions, str):
        value = BUILTIN_PERMISSION_POLICIES.get(permissions)
    if value is None and isinstance(permissions, dict):
        value = _canonical_permission_policy(
            permissions,
            cwd,
            params.get("runtimeWorkspaceRoots"),
        )
    if value is None and isinstance(permission_profile, dict):
        value = _canonical_permission_policy(
            permission_profile,
            cwd,
            params.get("runtimeWorkspaceRoots"),
        )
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
    if mode not in {"dangerFullAccess", "workspaceWrite", "readOnly", "externalSandbox"}:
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
        if mode == "externalSandbox" or value.get("skipFileSystemIsolation") is True:
            filesystem: dict[str, Any] = {"skipFileSystemIsolation": True}
        elif mode == "workspaceWrite":
            filesystem = {"allowWrite": [str(path) for path in roots]}
        else:
            filesystem = {"allowWrite": [], "denyWrite": [str(cwd_path)]}
        for source, target in (
            ("allowRead", "allowRead"),
            ("denyRead", "denyRead"),
            ("denyWrite", "denyWrite"),
        ):
            entries = value.get(source)
            if isinstance(entries, list) and entries:
                filesystem[target] = list(dict.fromkeys(entries))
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


def _canonical_permission_policy(
    profile: dict[str, Any],
    cwd: str,
    runtime_value: object,
) -> dict[str, Any]:
    profile_type = profile.get("type")
    if profile_type == "disabled":
        return {"type": "dangerFullAccess"}
    if profile_type == "external":
        return {
            "type": "externalSandbox",
            "networkAccess": _canonical_network(profile.get("network")),
            "skipFileSystemIsolation": True,
        }
    if profile_type != "managed":
        raise ClaudeError("Claude turn has an unsupported Codex permission profile")

    network = _canonical_network(profile.get("network"))
    file_system = profile.get("file_system")
    if not isinstance(file_system, dict):
        raise ClaudeError("Claude managed permission profile has no filesystem policy")
    file_system_type = file_system.get("type")
    if file_system_type == "unrestricted":
        return {
            "type": "workspaceWrite",
            "networkAccess": network,
            "writableRoots": ["/"],
            "skipFileSystemIsolation": True,
        }
    if file_system_type != "restricted" or not isinstance(file_system.get("entries"), list):
        raise ClaudeError("Claude managed permission profile has an unsupported filesystem policy")

    runtime_roots = _canonical_runtime_roots(runtime_value, cwd)
    grants: list[tuple[str, str]] = []
    glob_denials: list[str] = []
    for entry in file_system["entries"]:
        if not isinstance(entry, dict) or entry.get("access") not in {"read", "write", "deny"}:
            raise ClaudeError("Claude managed permission profile has an invalid filesystem entry")
        access = entry["access"]
        paths, patterns = _canonical_entry_targets(entry.get("path"), cwd, runtime_roots)
        if patterns and access != "deny":
            raise ClaudeError("Claude managed permission profile has an unsupported glob grant")
        grants.extend((access, path) for path in paths)
        glob_denials.extend(patterns)

    write_roots = list(dict.fromkeys(path for access, path in grants if access == "write"))
    readable = list(
        dict.fromkeys(path for access, path in grants if access in {"read", "write"})
    )
    denied_paths = [path for access, path in grants if access == "deny"]
    deny_read = list(dict.fromkeys([*denied_paths, *glob_denials]))
    deny_write = list(deny_read)
    for access, path in grants:
        if access != "read":
            continue
        candidate = Path(path)
        if any(
            candidate != Path(root) and path_within(candidate, Path(root))
            for root in write_roots
        ):
            deny_write.append(path)
    allow_read: list[str] = []
    if "/" not in readable:
        deny_read.insert(0, "/")
        allow_read = readable

    return {
        "type": "workspaceWrite" if write_roots else "readOnly",
        "networkAccess": network,
        "writableRoots": write_roots,
        "allowRead": list(dict.fromkeys(allow_read)),
        "denyRead": list(dict.fromkeys(deny_read)),
        "denyWrite": list(dict.fromkeys(deny_write)),
    }


def _canonical_network(value: object) -> bool:
    if value == "enabled":
        return True
    if value == "restricted":
        return False
    raise ClaudeError("Claude permission profile has an invalid network policy")


def _canonical_runtime_roots(value: object, cwd: str) -> list[str]:
    if value is None:
        return [str(policy_path(cwd, cwd))]
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ClaudeError("Claude sandbox roots are invalid")
    roots = [str(policy_path(cwd, cwd))]
    for item in value:
        path = str(policy_path(item, cwd))
        if path not in roots:
            roots.append(path)
    return roots


def _canonical_entry_targets(
    value: object,
    cwd: str,
    runtime_roots: list[str],
) -> tuple[list[str], list[str]]:
    if not isinstance(value, dict):
        raise ClaudeError("Claude managed permission profile has an invalid filesystem path")
    path_type = value.get("type")
    if path_type == "path" and isinstance(value.get("path"), str):
        return [str(policy_path(value["path"], cwd))], []
    if path_type == "glob_pattern" and isinstance(value.get("pattern"), str):
        return [], [value["pattern"]]
    if path_type != "special" or not isinstance(value.get("value"), dict):
        raise ClaudeError("Claude managed permission profile has an unsupported filesystem path")

    special = value["value"]
    kind = special.get("kind")
    if kind == "root":
        return ["/"], []
    if kind == "project_roots":
        subpath = special.get("subpath")
        if subpath is not None and not isinstance(subpath, str):
            raise ClaudeError("Claude managed permission profile has an invalid project subpath")
        return [
            str(policy_path(subpath or root, root)) if subpath else root
            for root in runtime_roots
        ], []
    if kind == "tmpdir":
        tmpdir = os.environ.get("TMPDIR")
        return ([str(policy_path(tmpdir, cwd))] if tmpdir else []), []
    if kind == "slash_tmp":
        return (["/tmp"] if Path("/tmp").is_dir() else []), []
    raise ClaudeError("Claude managed permission profile has an unsupported special path")


def policy_path(value: str, cwd: str) -> Path:
    path = Path(value).expanduser()
    return (Path(cwd) / path if not path.is_absolute() else path).resolve(strict=False)


def path_within(path: Path, root: Path) -> bool:
    try:
        return os.path.commonpath((str(path), str(root))) == str(root)
    except ValueError:
        return False
