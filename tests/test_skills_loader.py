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
    strip_inapplicable_sections,
)


def _install_skill(root, name, body):
    skill_dir = root / ".agents" / "skills" / name
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(body, encoding="utf-8")


def test_no_skills_installed_falls_back(tmp_path):
    assert build_instruction(tmp_path) == FALLBACK_INSTRUCTION


def test_off_topic_questions_are_told_not_to_search(tmp_path):
    """Asked the date, the agent ran a wildcard search before saying it could not help.

    There is no end to the questions a catalog cannot answer, so the rule lives
    in the instruction rather than in a list of phrases the app matches.
    """
    instruction = build_instruction(tmp_path)
    assert "not about the catalog" in instruction
    assert "do not search" in instruction


def test_plural_headings_are_dropped_like_their_singular_form():
    """Upstream can pluralise a heading; the agent must not inherit CLI-only guidance.

    'Sub-Agent' and 'Installation' are already dropped, so the plural forms
    describing the same inapplicable tooling have to go too.
    """
    text = (
        "Intro paragraph.\n\n"
        "## Sub-Agents\n\nDelegate to a Claude Code sub-agent.\n\n"
        "## Multi-Agents\n\nRun several agents.\n\n"
        "## Installations\n\nInstall the CLI.\n\n"
        "## Step 1: Search\n\nKeep this.\n"
    )

    kept = strip_inapplicable_sections(text)

    assert "Step 1: Search" in kept
    assert "Keep this." in kept
    assert "Sub-Agents" not in kept
    assert "Multi-Agents" not in kept
    assert "Installations" not in kept


def test_a_skill_that_is_not_valid_utf8_is_skipped_not_raised(tmp_path):
    """read_text raises UnicodeDecodeError, which is a ValueError, not an OSError.

    Uncaught it escapes build_instruction into the Streamlit UI as a traceback,
    which is exactly what this module promises never to do.
    """
    skill_dir = tmp_path / ".agents" / "skills" / RELEVANT_SKILLS[0]
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_bytes(b"## Step 1\n\n\xff\xfe not valid utf-8\n")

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
    """Connector and micro-frontend skills describe workflows CatalogPilot never runs."""
    _install_skill(tmp_path, "datahub-search", "Relevant search guidance.")
    _install_skill(tmp_path, "datahub-connector-planning", "Irrelevant connector guidance.")

    instruction = build_instruction(tmp_path)

    assert "Relevant search guidance." in instruction
    assert "Irrelevant connector guidance." not in instruction


def test_every_skill_matching_an_exposed_tool_is_loaded(tmp_path):
    """The agent has write-back and assertion tools, so it gets those workflows too.

    Only three skills used to be folded in, which left `save_document` and
    `get_dataset_assertions` — tools the agent really holds — driven by nothing
    but the fallback instruction.
    """
    for name in ("datahub-enrich", "datahub-quality"):
        _install_skill(tmp_path, name, f"Guidance for {name}.")

    instruction = build_instruction(tmp_path)

    assert "Guidance for datahub-enrich." in instruction
    assert "Guidance for datahub-quality." in instruction


def test_slash_commands_are_not_left_pointing_at_nothing(tmp_path):
    """DataHub's routing table tells the reader to run `/datahub-enrich`.

    That is a Claude Code command. This agent has eleven ADK functions and no
    command palette, so an instruction to "use /datahub-enrich" is an
    instruction to do nothing — the agent answers with the command name
    instead of calling save_document.
    """
    _install_skill(
        tmp_path,
        "using-datahub",
        "Want to update metadata? Use `/datahub-enrich`.\n"
        "Want to build a connector? Use `/datahub-connector-planning`.",
    )

    instruction = build_instruction(tmp_path)

    assert "/datahub-enrich" not in instruction
    assert "/datahub-connector-planning" not in instruction
    # The folded-in workflow is still pointed at, by a name that exists here.
    assert "datahub-enrich workflow" in instruction


def test_empty_skill_file_is_ignored(tmp_path):
    _install_skill(tmp_path, "datahub-search", "   \n  ")

    assert build_instruction(tmp_path) == FALLBACK_INSTRUCTION


def test_claude_skills_dir_is_also_searched(tmp_path):
    skill_dir = tmp_path / ".claude" / "skills" / "using-datahub"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text("Routing table.", encoding="utf-8")

    assert "Routing table." in build_instruction(tmp_path)


def test_relevant_skills_cover_every_capability_the_agent_holds():
    """One skill per group of tools the agent exposes, and nothing beyond them.

    search/lineage drive the read tools, enrich drives save_document, quality
    drives get_dataset_assertions, and using-datahub routes between them. The
    connector, micro-frontend, standards and setup skills stay out: the agent
    has no tools for that work, and their prose would only crowd the rest.
    """
    assert set(RELEVANT_SKILLS) == {
        "using-datahub",
        "datahub-search",
        "datahub-lineage",
        "datahub-enrich",
        "datahub-quality",
    }


SKILL_WITH_CLI_SECTIONS = """\
Preamble that always applies.

## Step 1: Classify Intent

Decide what the user is asking for.

### Discovery intents

Browse by platform.

### Using DataHub CLI

Run `datahub search list-filters` to discover filter keys.

### Question intents

Answer directly from metadata.

## Delegating to metadata-searcher agent

Hand off to the sub-agent.

## Step 2: Present Results

Cite every URN.
"""


def test_sections_describing_absent_tools_are_dropped():
    """CatalogPilot has ADK tools only; CLI guidance invites calls it cannot make."""
    result = strip_inapplicable_sections(SKILL_WITH_CLI_SECTIONS)

    assert "Using DataHub CLI" not in result
    assert "datahub search list-filters" not in result
    assert "Delegating to metadata-searcher agent" not in result
    assert "Hand off to the sub-agent." not in result


def test_stripping_keeps_the_applicable_guidance_intact():
    result = strip_inapplicable_sections(SKILL_WITH_CLI_SECTIONS)

    assert "Preamble that always applies." in result
    assert "## Step 1: Classify Intent" in result
    assert "Browse by platform." in result
    assert "Answer directly from metadata." in result
    assert "Cite every URN." in result


def test_a_dropped_subsection_does_not_swallow_the_next_one():
    """Dropping '### Using DataHub CLI' must not take '### Question intents' with it."""
    result = strip_inapplicable_sections(SKILL_WITH_CLI_SECTIONS)

    assert "### Question intents" in result
    assert "### Discovery intents" in result


def test_a_dropped_section_takes_its_subsections_with_it():
    text = "## Command line usage\n\nIntro.\n\n### Flags\n\nDetail.\n\n## Lineage\n\nKeep me.\n"

    result = strip_inapplicable_sections(text)

    assert "Intro." not in result
    assert "### Flags" not in result
    assert "Detail." not in result
    assert "Keep me." in result


def test_text_without_headings_is_returned_unchanged():
    assert strip_inapplicable_sections("Just prose.") == "Just prose."


def test_installed_skills_are_stripped_before_reaching_the_instruction():
    """The filter has to run on the real load path, not just when called directly."""
    import tempfile
    from pathlib import Path as _Path

    with tempfile.TemporaryDirectory() as tmp:
        root = _Path(tmp)
        _install_skill(root, "datahub-search", SKILL_WITH_CLI_SECTIONS)

        instruction = build_instruction(root)

        assert "Cite every URN." in instruction
        assert "datahub search list-filters" not in instruction
