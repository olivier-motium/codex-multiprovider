#!/usr/bin/env python3
"""Create and checkpoint private ChatGPT Pro continuity artifacts."""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import stat
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

SCHEMA_VERSION = 1
STATUSES = {"draft", "waiting_for_pro", "ready_for_codex", "blocked", "complete"}
MAX_TEXT = 6_000
MAX_NOTE = 600
MAX_ITEMS = 24
MAX_FILE_BYTES = 192 * 1024
STATE_START = "<!-- CHATGPT_PRO_SESSION_STATE\n"
STATE_END = "\n-->"


class ArtifactError(ValueError):
    """A user-correctable artifact contract error."""


def utc_now() -> str:
    return (
        datetime.now(timezone.utc)  # noqa: UP017 - macOS still ships Python 3.9.
        .isoformat(timespec="microseconds")
        .replace("+00:00", "Z")
    )


def validate_timestamp(value: str, field: str) -> str:
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ArtifactError(f"{field} must be an ISO-8601 timestamp: {value!r}") from exc
    return value


def clean_text(
    value: str | None,
    field: str,
    limit: int = MAX_TEXT,
    *,
    allow_empty: bool = False,
) -> str:
    if value is None:
        return ""
    if "\x00" in value:
        raise ArtifactError(f"{field} contains a NUL byte")
    cleaned = value.strip()
    if not cleaned and not allow_empty:
        raise ArtifactError(f"{field} must not be empty")
    if len(cleaned) > limit:
        raise ArtifactError(f"{field} is {len(cleaned)} characters; maximum is {limit}")
    return cleaned


def one_line(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def clean_items(values: list[str] | None, field: str) -> list[str] | None:
    if values is None:
        return None
    if len(values) > MAX_ITEMS:
        raise ArtifactError(f"{field} has {len(values)} items; maximum is {MAX_ITEMS}")
    result: list[str] = []
    for value in values:
        cleaned = clean_text(value, field, 2_000)
        if cleaned not in result:
            result.append(cleaned)
    return result


def safe_chatgpt_url(value: str | None) -> str:
    if not value:
        return ""
    parsed = urlsplit(value.strip())
    if parsed.scheme != "https" or parsed.hostname not in {"chatgpt.com", "www.chatgpt.com"}:
        raise ArtifactError("conversation URL must be an https://chatgpt.com URL")
    if parsed.username or parsed.password or parsed.port:
        raise ArtifactError("conversation URL must not contain credentials or a port")
    if not re.search(r"(?:^|/)c/[^/]+", parsed.path):
        raise ArtifactError("conversation URL must contain a stable /c/<conversation> path")
    if any(ord(char) < 32 for char in parsed.path):
        raise ArtifactError("conversation URL contains a control character")
    return urlunsplit(("https", "chatgpt.com", parsed.path.rstrip("/"), "", ""))


def clean_artifact_ref(value: str) -> str:
    cleaned = clean_text(value, "artifact", 3_000)
    parsed = urlsplit(cleaned)
    if parsed.scheme:
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ArtifactError("artifact URL must use http or https")
        if parsed.username or parsed.password:
            raise ArtifactError("artifact URL must not contain credentials")
        if parsed.query or parsed.fragment:
            raise ArtifactError(
                "artifact URL must be stable and must not contain a query string or fragment"
            )
        return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))
    path = Path(cleaned).expanduser()
    if not path.is_absolute():
        raise ArtifactError("local artifact path must be absolute")
    return str(path.resolve())


def slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug[:48].rstrip("-") or "pro-session"


def ensure_private_directory(path: Path) -> None:
    if path.is_symlink():
        raise ArtifactError(f"private session directory must not be a symlink: {path}")
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path, 0o700)


def blockquote(value: str) -> str:
    if not value:
        return "> None recorded."
    return "\n".join(f"> {line}" if line else ">" for line in value.splitlines())


def bullet_list(values: list[str]) -> str:
    if not values:
        return "- None recorded."
    return "\n".join(f"- {one_line(value)}" for value in values)


def display_url(value: str) -> str:
    return f"[Open conversation]({value})" if value else "Not confirmed yet"


def render(state: dict[str, Any]) -> str:
    current = state["now"]
    observed = state["observed"]
    lines = [
        "---",
        f"id: {json.dumps(state['id'], ensure_ascii=False)}",
        f"created: {json.dumps(state['created_at'])}",
        f"updated: {json.dumps(state['updated_at'])}",
        f"status: {json.dumps(state['status'])}",
        f"conversation_url: {json.dumps(state['conversation_url'] or None)}",
        f"workspace: {json.dumps(state['workspace'], ensure_ascii=False)}",
        f"task_ref: {json.dumps(state['task_ref'] or None, ensure_ascii=False)}",
        f"observed: {json.dumps(observed, ensure_ascii=False, separators=(',', ':'))}",
        "---",
        "",
        f"# ChatGPT Pro session: {state['id']}",
        "",
        "> Routing artifact only. Re-read the live browser before relying on any claim below.",
        "",
        "## Resume",
        "",
        f"- Status: `{state['status']}`",
        f"- Conversation: {display_url(state['conversation_url'])}",
        f"- Conversation title: {state['conversation_title'] or 'Not recorded'}",
        f"- Workspace: `{state['workspace']}`",
        f"- Task reference: `{state['task_ref'] or 'None'}`",
        f"- Origin Codex thread: `{state['origin_codex_thread'] or 'Unknown'}`",
        f"- Last Codex thread: `{state['last_codex_thread'] or 'Unknown'}`",
        f"- Updated: `{state['updated_at']}`",
        (
            "- Last model observation: "
            f"`{observed['model_family'] or 'Unknown'}` / "
            f"`{observed['intelligence_mode'] or 'Unknown'}` at "
            f"`{observed['observed_at'] or 'Unknown'}`"
        ),
        "",
        "## Now",
        "",
        "### Objective",
        "",
        blockquote(current["objective"]),
        "",
        "### Last confirmed exchange",
        "",
        blockquote(current["last_exchange"]),
        "",
        "### Decisions",
        "",
        bullet_list(current["decisions"]),
        "",
        "### Produced artifacts",
        "",
        bullet_list(current["artifacts"]),
        "",
        "### Blockers",
        "",
        bullet_list(current["blockers"]),
        "",
        "### Open questions",
        "",
        bullet_list(current["open_questions"]),
        "",
        "### Exact next action",
        "",
        blockquote(current["next_action"]),
        "",
        "## Checkpoint log",
        "",
    ]
    lines.extend(
        f"- `{entry['at']}` · `{entry['status']}` · {one_line(entry['note'])}"
        for entry in state["log"]
    )
    lines.extend(
        [
            "",
            STATE_START.rstrip("\n"),
            json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True),
            STATE_END.lstrip("\n"),
            "",
        ]
    )
    return "\n".join(lines)


def validate_state(state: dict[str, Any]) -> None:
    required = {
        "schema_version",
        "id",
        "created_at",
        "updated_at",
        "status",
        "conversation_url",
        "conversation_title",
        "workspace",
        "task_ref",
        "origin_codex_thread",
        "last_codex_thread",
        "observed",
        "now",
        "log",
    }
    missing = required - set(state)
    if missing:
        raise ArtifactError(f"artifact is missing fields: {', '.join(sorted(missing))}")
    if state["schema_version"] != SCHEMA_VERSION:
        raise ArtifactError(f"unsupported schema version: {state['schema_version']!r}")
    if state["status"] not in STATUSES:
        raise ArtifactError(f"invalid status: {state['status']!r}")
    validate_timestamp(state["created_at"], "created_at")
    validate_timestamp(state["updated_at"], "updated_at")
    if state["conversation_url"]:
        safe_chatgpt_url(state["conversation_url"])
    if not isinstance(state["now"], dict) or not isinstance(state["log"], list):
        raise ArtifactError("artifact current state or log has an invalid shape")
    observed = state["observed"]
    if not isinstance(observed, dict) or {
        "model_family",
        "intelligence_mode",
        "observed_at",
    } - set(observed):
        raise ArtifactError("artifact model observation has an invalid shape")
    for entry in state["log"]:
        if not isinstance(entry, dict) or {"at", "status", "note"} - set(entry):
            raise ArtifactError("artifact checkpoint log has an invalid entry")
        validate_timestamp(entry["at"], "log.at")
        if entry["status"] not in STATUSES:
            raise ArtifactError(f"artifact checkpoint log has invalid status: {entry['status']!r}")
    required_now = {
        "objective",
        "last_exchange",
        "decisions",
        "artifacts",
        "blockers",
        "open_questions",
        "next_action",
    }
    missing_now = required_now - set(state["now"])
    if missing_now:
        missing_fields = ", ".join(sorted(missing_now))
        raise ArtifactError(f"artifact current handoff is missing: {missing_fields}")


def load_artifact(path: Path) -> dict[str, Any]:
    expanded = path.expanduser()
    if expanded.is_symlink():
        raise ArtifactError(f"artifact must not be a symlink: {expanded}")
    resolved = expanded.resolve()
    if not resolved.is_file():
        raise ArtifactError(f"artifact is not a regular file: {resolved}")
    mode = stat.S_IMODE(resolved.stat().st_mode)
    if mode & 0o077:
        raise ArtifactError(f"artifact permissions must be private (0600); found {mode:04o}")
    text = resolved.read_text(encoding="utf-8")
    start = text.rfind(STATE_START)
    if start < 0:
        raise ArtifactError("artifact machine-state marker is missing")
    payload_start = start + len(STATE_START)
    payload_end = text.find(STATE_END, payload_start)
    if payload_end < 0:
        raise ArtifactError("artifact machine-state marker is incomplete")
    try:
        state = json.loads(text[payload_start:payload_end])
    except json.JSONDecodeError as exc:
        raise ArtifactError(f"artifact machine state is invalid JSON: {exc}") from exc
    validate_state(state)
    return state


def atomic_write(path: Path, state: dict[str, Any]) -> None:
    content = render(state)
    encoded = content.encode("utf-8")
    if len(encoded) > MAX_FILE_BYTES:
        raise ArtifactError(
            f"artifact would be {len(encoded)} bytes; maximum is {MAX_FILE_BYTES}; "
            "compact the current handoff"
        )
    ensure_private_directory(path.parent)
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        os.chmod(path, 0o600)
    finally:
        if temporary.exists():
            temporary.unlink()


def next_expected(status: str) -> str:
    return {
        "draft": "verify the live browser and send one grounded prompt",
        "waiting_for_pro": "open the recorded conversation later and inspect without interrupting",
        "ready_for_codex": "apply the result, send a grounded follow-up, or finish",
        "blocked": "the operator or the named external condition must act",
        "complete": "no further action",
    }[status]


def print_receipt(path: Path, state: dict[str, Any]) -> None:
    print(f"path={path}")
    print(f"status={state['status']}")
    print(f"updated_at={state['updated_at']}")
    print(f"conversation_url={state['conversation_url'] or ''}")
    print(f"next_expected={next_expected(state['status'])}")
    print(f"next_action={one_line(state['now']['next_action'])}")


def command_new(args: argparse.Namespace) -> None:
    now = utc_now()
    objective = clean_text(args.objective, "objective", 4_000)
    workspace = str(Path(args.workspace or os.getcwd()).expanduser().resolve())
    root = Path(os.path.abspath(Path(args.root).expanduser()))
    date = datetime.now(timezone.utc)  # noqa: UP017 - macOS still ships Python 3.9.
    session_slug = slugify(args.slug or objective)
    session_id = f"{date.strftime('%Y%m%dT%H%M%SZ')}-{session_slug}-{secrets.token_hex(4)}"
    directory = root / date.strftime("%Y") / date.strftime("%m") / date.strftime("%d")
    for private_directory in (
        root,
        root / date.strftime("%Y"),
        root / date.strftime("%Y") / date.strftime("%m"),
        directory,
    ):
        ensure_private_directory(private_directory)
    path = directory / f"{session_id}.md"
    if path.exists():
        raise ArtifactError(f"refusing to overwrite existing artifact: {path}")
    codex_thread = clean_text(
        args.codex_thread_id or os.environ.get("CODEX_THREAD_ID"),
        "codex_thread_id",
        200,
        allow_empty=True,
    )
    next_action = clean_text(
        args.next_action
        or (
            "Open ChatGPT in a new tab, verify authentication and the requested Pro model "
            "immediately before the first send."
        ),
        "next_action",
        2_000,
    )
    state: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "id": session_id,
        "created_at": now,
        "updated_at": now,
        "status": "draft",
        "conversation_url": "",
        "conversation_title": "",
        "workspace": workspace,
        "task_ref": clean_text(args.task_ref, "task_ref", 500, allow_empty=True),
        "origin_codex_thread": codex_thread,
        "last_codex_thread": codex_thread,
        "observed": {"model_family": "", "intelligence_mode": "", "observed_at": ""},
        "now": {
            "objective": objective,
            "last_exchange": "Nothing has been confirmed sent.",
            "decisions": [],
            "artifacts": [],
            "blockers": [],
            "open_questions": [],
            "next_action": next_action,
        },
        "log": [{"at": now, "status": "draft", "note": "Created the pre-send routing artifact."}],
    }
    atomic_write(path, state)
    print_receipt(path, state)


def append_unique(existing: list[str], additions: list[str] | None) -> list[str]:
    result = list(existing)
    for item in additions or []:
        if item not in result:
            result.append(item)
    if len(result) > MAX_ITEMS:
        raise ArtifactError(
            f"current list would exceed {MAX_ITEMS} items; resolve or compact it first"
        )
    return result


def remove_exact(existing: list[str], removals: list[str] | None, field: str) -> list[str]:
    result = list(existing)
    for item in removals or []:
        cleaned = clean_text(item, field, 2_000)
        if cleaned not in result:
            raise ArtifactError(f"cannot resolve unrecorded {field}: {cleaned!r}")
        result.remove(cleaned)
    return result


def command_checkpoint(args: argparse.Namespace) -> None:
    path = Path(os.path.abspath(Path(args.artifact).expanduser()))
    state = load_artifact(path)
    if args.expected_updated_at != state["updated_at"]:
        raise ArtifactError(
            "compare-and-swap failed: "
            f"expected {args.expected_updated_at!r}, current is {state['updated_at']!r}; "
            "re-read browser and artifact"
        )
    status = args.status
    if status not in STATUSES:
        raise ArtifactError(f"invalid status: {status!r}")
    now = utc_now()
    current = state["now"]
    if args.objective is not None:
        current["objective"] = clean_text(args.objective, "objective", 4_000)
    if args.last_exchange is not None:
        current["last_exchange"] = clean_text(args.last_exchange, "last_exchange")
    current["decisions"] = append_unique(
        current["decisions"], clean_items(args.decision, "decision")
    )
    current["artifacts"] = append_unique(
        current["artifacts"], [clean_artifact_ref(value) for value in (args.artifact_ref or [])]
    )
    current["blockers"] = remove_exact(current["blockers"], args.resolve_blocker, "blocker")
    current["blockers"] = append_unique(current["blockers"], clean_items(args.blocker, "blocker"))
    current["open_questions"] = remove_exact(
        current["open_questions"], args.resolve_question, "open_question"
    )
    current["open_questions"] = append_unique(
        current["open_questions"], clean_items(args.open_question, "open_question")
    )
    if status == "complete":
        current["next_action"] = "No further action."
    elif args.next_action is not None:
        current["next_action"] = clean_text(args.next_action, "next_action", 2_000)
    elif not current["next_action"]:
        raise ArtifactError("a non-complete checkpoint requires an exact next action")
    if args.conversation_url is not None:
        state["conversation_url"] = safe_chatgpt_url(args.conversation_url)
    if args.conversation_title is not None:
        state["conversation_title"] = clean_text(
            args.conversation_title, "conversation_title", 500, allow_empty=True
        )
    observation_supplied = args.model_family is not None or args.intelligence_mode is not None
    if observation_supplied:
        if args.model_family is None or args.intelligence_mode is None:
            raise ArtifactError("model-family and intelligence-mode must be recorded together")
        state["observed"] = {
            "model_family": clean_text(args.model_family, "model_family", 300),
            "intelligence_mode": clean_text(args.intelligence_mode, "intelligence_mode", 300),
            "observed_at": validate_timestamp(args.observed_at or now, "observed_at"),
        }
    codex_thread = clean_text(
        args.codex_thread_id or os.environ.get("CODEX_THREAD_ID"),
        "codex_thread_id",
        200,
        allow_empty=True,
    )
    if codex_thread:
        state["last_codex_thread"] = codex_thread
    if status == "blocked" and not current["blockers"]:
        raise ArtifactError("blocked requires at least one concrete blocker")
    if status == "complete" and current["blockers"]:
        raise ArtifactError("complete requires all blockers to be resolved")
    if status in {"waiting_for_pro", "ready_for_codex"}:
        if not state["conversation_url"]:
            raise ArtifactError(f"{status} requires a confirmed stable conversation URL")
        if not all(state["observed"].values()):
            raise ArtifactError(
                f"{status} requires a fresh model-family and intelligence observation"
            )
    if status == "ready_for_codex" and args.last_exchange is None:
        raise ArtifactError(
            "ready_for_codex requires --last-exchange with a fresh Codex-authored summary"
        )
    note = clean_text(args.note, "note", MAX_NOTE)
    state["status"] = status
    state["updated_at"] = now
    state["log"].append({"at": now, "status": status, "note": one_line(note)})
    atomic_write(path, state)
    print_receipt(path, state)


def command_latest(args: argparse.Namespace) -> None:
    root = Path(os.path.abspath(Path(args.root).expanduser()))
    if not root.exists():
        raise ArtifactError(f"session root does not exist: {root}")
    workspace = str(Path(args.workspace).expanduser().resolve()) if args.workspace else None
    candidates: list[tuple[str, Path, dict[str, Any]]] = []
    invalid: list[str] = []
    for path in root.glob("*/*/*/*.md"):
        try:
            state = load_artifact(path)
        except ArtifactError as exc:
            invalid.append(f"{path}: {exc}")
            continue
        if workspace and state["workspace"] != workspace:
            continue
        if args.status and state["status"] != args.status:
            continue
        candidates.append((state["updated_at"], path.resolve(), state))
    if not candidates:
        if invalid:
            details = "\n".join(invalid[:5])
            raise ArtifactError(f"no valid matching artifact; invalid files:\n{details}")
        raise ArtifactError("no matching ChatGPT Pro session artifact")
    _, path, state = max(candidates, key=lambda item: item[0])
    print_receipt(path, state)
    if invalid:
        print(f"warning: skipped {len(invalid)} invalid artifact(s)", file=sys.stderr)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    default_root = str(Path(os.environ.get("CODEX_HOME", "~/.codex")).expanduser() / "pro-sessions")

    new = subparsers.add_parser("new", help="create a private pre-send artifact")
    new.add_argument("--objective", required=True)
    new.add_argument("--workspace")
    new.add_argument("--task-ref")
    new.add_argument("--codex-thread-id")
    new.add_argument("--next-action")
    new.add_argument("--slug")
    new.add_argument("--root", default=default_root)
    new.set_defaults(handler=command_new)

    checkpoint = subparsers.add_parser("checkpoint", help="CAS-update a confirmed handoff")
    checkpoint.add_argument("artifact")
    checkpoint.add_argument("--expected-updated-at", required=True)
    checkpoint.add_argument("--status", required=True, choices=sorted(STATUSES))
    checkpoint.add_argument("--objective")
    checkpoint.add_argument("--conversation-url")
    checkpoint.add_argument("--conversation-title")
    checkpoint.add_argument("--model-family")
    checkpoint.add_argument("--intelligence-mode")
    checkpoint.add_argument("--observed-at")
    checkpoint.add_argument("--last-exchange")
    checkpoint.add_argument("--decision", action="append")
    checkpoint.add_argument("--artifact", dest="artifact_ref", action="append")
    checkpoint.add_argument("--blocker", action="append")
    checkpoint.add_argument("--resolve-blocker", action="append")
    checkpoint.add_argument("--open-question", action="append")
    checkpoint.add_argument("--resolve-question", action="append")
    checkpoint.add_argument("--next-action")
    checkpoint.add_argument("--note", required=True)
    checkpoint.add_argument("--codex-thread-id")
    checkpoint.set_defaults(handler=command_checkpoint)

    latest = subparsers.add_parser("latest", help="locate the newest valid artifact")
    latest.add_argument("--workspace")
    latest.add_argument("--status", choices=sorted(STATUSES))
    latest.add_argument("--root", default=default_root)
    latest.set_defaults(handler=command_latest)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        args.handler(args)
    except (ArtifactError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
