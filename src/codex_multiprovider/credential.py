from __future__ import annotations

import sys

from .config import Config, valid_openrouter_api_key
from .providers.kimi import KimiConfigurationError
from .security import SecurityError


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments != ["get"]:
        print("credential helper expects exactly: get", file=sys.stderr)
        return 2
    try:
        config = Config.load()
        credential = config.openrouter_api_key
        if not valid_openrouter_api_key(credential):
            raise KimiConfigurationError("OpenRouter API key is not configured")
    except (KimiConfigurationError, OSError, SecurityError) as error:
        print(f"credential helper failed: {error}", file=sys.stderr)
        return 2
    print(credential)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
