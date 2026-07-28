from __future__ import annotations

from typing import Any

KIMI_MODEL = "moonshotai/kimi-k3"
CLAUDE_MODELS = {
    "claude-sonnet-5": "Claude Sonnet 5",
    "claude-opus-5": "Claude Opus 5",
    "claude-fable-5": "Claude Fable 5",
}


def _efforts(values: tuple[str, ...], provider: str) -> list[dict[str, str]]:
    return [
        {"reasoningEffort": value, "description": f"{provider} {value} effort"} for value in values
    ]


def picker_model(model: str) -> dict[str, Any]:
    if model == KIMI_MODEL:
        display = "Kimi K3 (OpenRouter)"
        description = "Moonshot Kimi K3 through the configured OpenRouter account."
        efforts = _efforts(("low", "high", "max"), "Kimi")
        default = "max"
        context = 1_048_576
    elif model in CLAUDE_MODELS:
        display = CLAUDE_MODELS[model]
        description = f"{display} through the locally installed Claude Code runtime."
        efforts = _efforts(("low", "medium", "high", "xhigh", "max"), "Claude")
        default = "medium"
        context = 1_000_000
    else:
        raise ValueError(f"unsupported virtual model: {model}")
    return {
        "id": model,
        "model": model,
        "displayName": display,
        "description": description,
        "hidden": False,
        "supportedReasoningEfforts": efforts,
        "defaultReasoningEffort": default,
        "inputModalities": ["text", "image"],
        "supportsPersonality": False,
        "contextWindow": context,
        "isDefault": False,
        "upgrade": None,
        "upgradeInfo": None,
        "availabilityNux": None,
        "additionalSpeedTiers": [],
        "serviceTiers": [],
        "defaultServiceTier": None,
    }


def project_catalog(result: object, models: tuple[str, ...]) -> bool:
    if not isinstance(result, dict) or not isinstance(result.get("data"), list):
        return False
    data = result["data"]
    existing = {
        item.get("model")
        for item in data
        if isinstance(item, dict) and isinstance(item.get("model"), str)
    }
    changed = False
    for model in models:
        if model not in existing:
            data.append(picker_model(model))
            changed = True
    return changed
