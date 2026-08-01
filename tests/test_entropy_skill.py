from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "entropy"


def test_entropy_skill_is_portable_and_complete() -> None:
    files = {
        path.relative_to(SKILL).as_posix()
        for path in SKILL.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts
    }
    assert files == {
        "SKILL.md",
        "agents/openai.yaml",
        "references/protocol.md",
    }

    instructions = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    protocol = (SKILL / "references" / "protocol.md").read_text(encoding="utf-8")
    metadata = (SKILL / "agents" / "openai.yaml").read_text(encoding="utf-8")

    assert instructions.startswith("---\nname: entropy\ndescription:")
    assert "(references/protocol.md)" in instructions
    assert 'display_name: "Entropy"' in metadata
    assert 'default_prompt: "Use $entropy' in metadata

    public_text = instructions + protocol + metadata
    assert "/Users/" not in public_text
    assert "Olivier" not in public_text
