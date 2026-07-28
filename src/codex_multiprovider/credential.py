from __future__ import annotations

import sys

from .config import Config
from .providers.kimi import KimiConfigurationError, OpenRouterRuntime
from .security import SecurityError


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments != ["get"]:
        print("credential helper expects exactly: get", file=sys.stderr)
        return 2
    try:
        config = Config.load()
        if not config.openrouter_credential_command:
            raise KimiConfigurationError("OpenRouter credential command is not configured")
        credential = OpenRouterRuntime(
            config.openrouter_base_url,
            config.openrouter_credential_command,
        ).credential()
    except (KimiConfigurationError, OSError, SecurityError) as error:
        print(f"credential helper failed: {error}", file=sys.stderr)
        return 2
    print(credential)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
