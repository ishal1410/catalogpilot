"""Installed DataHub Skills shape the instruction; missing ones must not break it.

Skills are an optional install (`npx skills add datahub-project/datahub-skills`).
A fresh clone that skips that step still has to produce a working agent, so the
fallback path matters as much as the happy path.
"""

from __future__ import annotations

from catalogpilot.skills_loader import (
    FALLBACK_INSTRUCTION,
    RELEVANT_SKILLS,
    build_instruction,
    find_skills_root,
)


def _install_skill(root, name, body):
    skill_dir = root / ".agents" / "skills" / name
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(body, encoding="utf-8")


def test_no_skills_installed_falls_back(tmp_path):
    assert build_instruction(tmp_path) == FALLBACK_INSTRUCTION


def test_finds_no_root_when_not_installed(tmp_path):
    assert find_skills_root(tmp_path) is None


def test_installed_skill_content_is_included(tmp_path):
    _install_skill(tmp_path, "datahub-search", "Search the catalog by usage signals.")

    instruction = build_instruction(tmp_path)

    assert "Search the catalog by usage signals." in instruction
    assert "datahub-search" in instruction


def test_fallback_rules_survive_alongside_skills(tmp_path):
    """The core rules (never invent URNs) must hold whether or not skills load."""
    _install_skill(tmp_path, "datahub-lineage", "Trace lineage carefully.")

    instruction = build_instruction(tmp_path)

    assert "Never guess a table, column, owner or URN" in instruction
    assert "Trace lineage carefully." in instruction


def test_only_relevant_skills_are_loaded(tmp_path):
    """Connector and quality skills describe workflows CatalogPilot never runs."""
    _install_skill(tmp_path, "datahub-search", "Relevant search guidance.")
    _install_skill(tmp_path, "datahub-connector-planning", "Irrelevant connector guidance.")

    instruction = build_instruction(tmp_path)

    assert "Relevant search guidance." in instruction
    assert "Irrelevant connector guidance." not in instruction


def test_empty_skill_file_is_ignored(tmp_path):
    _install_skill(tmp_path, "datahub-search", "   \n  ")

    assert build_instruction(tmp_path) == FALLBACK_INSTRUCTION


def test_claude_skills_dir_is_also_searched(tmp_path):
    skill_dir = tmp_path / ".claude" / "skills" / "using-datahub"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text("Routing table.", encoding="utf-8")

    assert "Routing table." in build_instruction(tmp_path)


def test_relevant_skills_are_the_catalog_ones():
    assert set(RELEVANT_SKILLS) == {"using-datahub", "datahub-search", "datahub-lineage"}
