from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from .accounts.continuity import AccountContinuity, ContinuityError
from .accounts.registry import Registry, RegistryError
from .adviser.fable import FableError
from .adviser.fable import run as run_fable
from .config import Config
from .lifecycle.macos import LifecycleError, acceptance, doctor, install, uninstall
from .luna_worker import cancel as cancel_luna_worker
from .luna_worker import start as start_luna_worker
from .luna_worker import status as luna_worker_status
from .security import SecurityError


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="codex-multiprovider")
    root.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    commands = root.add_subparsers(dest="command", required=True)

    config = commands.add_parser("config")
    config_commands = config.add_subparsers(dest="config_command", required=True)
    config_commands.add_parser("show")
    set_config = config_commands.add_parser("set")
    set_config.add_argument("key")
    set_config.add_argument("value")

    install_parser = commands.add_parser("install")
    install_parser.add_argument("--skip-node", action="store_true")
    commands.add_parser("doctor")
    commands.add_parser("uninstall")
    acceptance_parser = commands.add_parser("acceptance")
    acceptance_parser.add_argument(
        "--provider", choices=("openai", "kimi", "claude"), required=True
    )

    adviser = commands.add_parser("adviser")
    adviser_commands = adviser.add_subparsers(dest="adviser_command", required=True)
    fable = adviser_commands.add_parser("fable")
    source = fable.add_mutually_exclusive_group(required=True)
    source.add_argument("--prompt")
    source.add_argument("--prompt-file", type=Path)
    fable.add_argument("--cwd", type=Path, default=Path.cwd())

    worker = commands.add_parser("worker")
    worker_commands = worker.add_subparsers(dest="worker_command", required=True)
    luna = worker_commands.add_parser("luna")
    luna_commands = luna.add_subparsers(dest="luna_command", required=True)
    luna_start = luna_commands.add_parser("start")
    luna_start.add_argument("--cwd", type=Path, required=True)
    luna_start.add_argument("--prompt-file", type=Path, required=True)
    for command in ("status", "cancel"):
        luna_command = luna_commands.add_parser(command)
        luna_command.add_argument("--cwd", type=Path, required=True)

    accounts = commands.add_parser("accounts")
    account_commands = accounts.add_subparsers(dest="accounts_command", required=True)
    register = account_commands.add_parser("register")
    register.add_argument("--name", required=True)
    register.add_argument("--auth-file", type=Path, required=True)
    account_commands.add_parser("list")
    account_commands.add_parser("status")
    arm = account_commands.add_parser("arm")
    arm.add_argument("--use-banked-reset", action="store_true")
    arm.add_argument("--confirm", required=True, help="must be 'independent-accounts'")
    account_commands.add_parser("disarm")
    activate = account_commands.add_parser("activate")
    activate.add_argument("name")
    activate.add_argument("--confirm-account-mutation", action="store_true", required=True)
    proof = account_commands.add_parser("prove-switch-and-restore")
    proof.add_argument("--target", required=True)
    proof.add_argument("--restart-desktop", action="store_true")
    proof.add_argument("--confirm-account-mutation", action="store_true", required=True)
    cycle = account_commands.add_parser("cycle")
    cycle.add_argument("--restart-desktop", action="store_true")
    watch = account_commands.add_parser("watch")
    watch.add_argument("--interval", type=int, default=60)
    watch.add_argument("--once", action="store_true")
    watch.add_argument("--restart-desktop", action="store_true")
    return root


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    json_requested = "--json" in arguments
    arguments = [value for value in arguments if value != "--json"]
    args = parser().parse_args(arguments)
    args.json = json_requested
    try:
        result = dispatch(args)
    except (
        ContinuityError,
        FableError,
        LifecycleError,
        RegistryError,
        SecurityError,
        OSError,
        ValueError,
    ) as error:
        if args.json:
            print(json.dumps({"ok": False, "error": str(error)}, separators=(",", ":")))
        else:
            print(f"error: {error}", file=sys.stderr)
        return 2
    if result is not None:
        emit(result, as_json=args.json)
    return 0


def dispatch(args: argparse.Namespace) -> Any:
    if args.command == "config":
        config = Config.load()
        if args.config_command == "show":
            return config.public_view()
        updated = config.with_value(args.key, args.value)
        updated.save()
        return updated.public_view()
    if args.command == "install":
        return install(install_node=not args.skip_node)
    if args.command == "doctor":
        return doctor()
    if args.command == "uninstall":
        return uninstall()
    if args.command == "acceptance":
        return acceptance(args.provider)
    if args.command == "adviser":
        config = Config.load()
        if not config.claude_cli or not config.claude_config_dir:
            raise FableError("Claude CLI and config directory must be configured")
        prompt = (
            args.prompt if args.prompt is not None else args.prompt_file.read_text(encoding="utf-8")
        )
        return run_fable(
            prompt,
            claude_cli=config.claude_cli,
            claude_config_dir=config.claude_config_dir,
            cwd=args.cwd.resolve(strict=True),
        ).public()
    if args.command == "worker" and args.worker_command == "luna":
        if args.luna_command == "start":
            return start_luna_worker(cwd=args.cwd, prompt_file=args.prompt_file)
        if args.luna_command == "status":
            return luna_worker_status(cwd=args.cwd)
        if args.luna_command == "cancel":
            return cancel_luna_worker(cwd=args.cwd)
        raise ValueError("unknown Luna worker command")
    if args.command == "accounts":
        return account_dispatch(args)
    raise ValueError("unknown command")


def account_dispatch(args: argparse.Namespace) -> Any:
    registry = Registry()
    if args.accounts_command == "register":
        return registry.register(args.name, args.auth_file).public()
    if args.accounts_command == "list":
        with registry.locked():
            state = registry.read()
            return {
                "profiles": [profile.public() for profile in registry.profiles(state).values()],
                "policy": dict(state["policy"]),
            }
    if args.accounts_command == "arm":
        if args.confirm != "independent-accounts":
            raise RegistryError("arming requires --confirm independent-accounts")
        return registry.arm(use_banked_reset=args.use_banked_reset)
    if args.accounts_command == "disarm":
        return registry.disarm()
    continuity = AccountContinuity(
        registry=registry,
        restart_desktop=getattr(args, "restart_desktop", False),
    )
    if args.accounts_command == "status":
        return continuity.status()
    if args.accounts_command == "activate":
        return continuity.activate(args.name)
    if args.accounts_command == "prove-switch-and-restore":
        return continuity.prove_switch_and_restore(args.target)
    if args.accounts_command == "cycle":
        return continuity.cycle()
    if args.accounts_command == "watch":
        if not 10 <= args.interval <= 3600:
            raise ValueError("watch interval must be between 10 and 3600 seconds")
        last: dict[str, Any] | None = None
        while True:
            last = continuity.cycle()
            emit(last, as_json=True)
            if args.once:
                return None
            time.sleep(args.interval)
    raise ValueError("unknown accounts command")


def emit(value: Any, *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(value, sort_keys=True, separators=(",", ":")))
    elif isinstance(value, dict) and "text" in value and isinstance(value["text"], str):
        print(value["text"])
        metadata = {key: item for key, item in value.items() if key != "text"}
        print(json.dumps(metadata, sort_keys=True), file=sys.stderr)
    else:
        print(json.dumps(value, indent=2, sort_keys=True))


if __name__ == "__main__":
    raise SystemExit(main())
