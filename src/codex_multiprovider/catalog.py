from __future__ import annotations

from typing import Any

KIMI_MODEL = "moonshotai/kimi-k3"
DEEPSEEK_MODEL = "deepseek/deepseek-v4-flash"
OPENROUTER_MODELS = (KIMI_MODEL, DEEPSEEK_MODEL)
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
        input_modalities = ["text", "image"]
    elif model == DEEPSEEK_MODEL:
        display = "DeepSeek V4 Flash (OpenRouter)"
        description = "DeepSeek V4 Flash through the configured OpenRouter account."
        # OpenRouter calls the top level xhigh; max is this repository's
        # existing high-end effort vocabulary for the same setting.
        efforts = _efforts(("high", "max"), "DeepSeek V4 Flash")
        default = "max"
        context = 1_048_576
        input_modalities = ["text"]
    elif model in CLAUDE_MODELS:
        display = CLAUDE_MODELS[model]
        description = f"{display} through the locally installed Claude Code runtime."
        efforts = _efforts(("low", "medium", "high", "xhigh", "max"), "Claude")
        default = "medium"
        context = 1_000_000
        input_modalities = ["text", "image"]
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
        "inputModalities": input_modalities,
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
        item["model"]: item
        for item in data
        if isinstance(item, dict) and isinstance(item.get("model"), str)
    }
    changed = False
    for model in models:
        projected = picker_model(model)
        current = existing.get(model)
        if current is None:
            data.append(projected)
            changed = True
            continue
        if any(current.get(key) != value for key, value in projected.items()):
            # New Codex builds may ship hidden placeholders for provider models.
            # Refresh the fields this bridge owns while retaining any new native
            # metadata on the core row.
            current.update(projected)
            changed = True
    return changed
