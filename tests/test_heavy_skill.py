from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "heavy"


def test_heavy_skill_is_portable_and_explicit() -> None:
    files = {
        path.relative_to(SKILL).as_posix()
        for path in SKILL.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts
    }
    assert files == {"SKILL.md", "agents/openai.yaml"}

    instructions = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    metadata = (SKILL / "agents" / "openai.yaml").read_text(encoding="utf-8")

    assert instructions.startswith("---\nname: heavy\ndescription:")
    assert "Activate only when the user explicitly names Heavy or `$heavy`." in instructions
    assert "assigns non-overlapping evidence territories" in instructions
    assert "Stop spawning when evidence converges." in instructions
    assert "Return an explicitly partial result" in instructions
    assert "does not expand write, external-action, credential" in instructions
    assert "Prefer parallel read-only investigation before parallel writers" in instructions

    assert 'display_name: "Heavy"' in metadata
    assert 'default_prompt: "Use $heavy' in metadata
    assert '    - "/heavy"' in metadata
    assert '    - "$heavy"' in metadata
    assert "allow_implicit_invocation: false" in metadata

    public_text = instructions + metadata
    assert "/Users/" not in public_text
    assert "Olivier" not in public_text
    assert "generated: catalog.toml" not in public_text
