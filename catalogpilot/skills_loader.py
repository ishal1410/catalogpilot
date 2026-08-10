"""Compose the agent's system instruction from installed DataHub Skills.

The MCP server and Agent Context Kit give an agent *tools* — discrete calls like
`search` or `get_lineage`. DataHub Skills give it *instructions*: how to chain
those calls into a real workflow, and what judgement to apply at each step.
CatalogPilot reads the skills DataHub actually publishes rather than inventing
its own workflow prose.

Skills are installed, not vendored:

    npx skills add datahub-project/datahub-skills

That writes `SKILL.md` files into `.agents/skills/` (or `.claude/skills/`).
If they are absent the agent still works — it falls back to the built-in
instruction below — so a fresh clone is never broken by a missing optional step.
"""

from __future__ import annotations

import re
from pathlib import Path

# DataHub's skills are written for a reader with the whole DataHub toolbox: the
# `datahub` CLI, Claude Code sub-agents, MCP servers. CatalogPilot exposes none
# of those — its agent has eleven ADK functions and nothing else. Sections about
# the other paths are dropped rather than passed through, for two reasons: they
# are the bulk of the text (the search skill alone is 28k characters, resent on
# every turn against a free-tier token budget), and an agent told to run
# `datahub search list-filters` will try, then have to recover from not being
# able to. What remains is the judgement — how to classify intent, which filters
# to reach for, how to read lineage — which is the part worth having.
_SKIPPED_SECTION_PATTERN = re.compile(
    r"\b(cli|command.line|claude code|multi.agent\w*|sub.?agent\w*|delegat\w*|"
    r"not this skill|installation\w*|troubleshoot\w*)\b",
    re.IGNORECASE,
)

# Headings are filtered at both levels. The CLI material is not tidily confined
# to its own `##` section: most of it hangs off `###` subsections inside the
# step-by-step workflow ("### Using DataHub CLI" under "## Step 3: Execute"),
# so filtering `##` alone removes almost nothing.
_HEADING_PATTERN = re.compile(r"^(?P<hashes>#{2,3}) (?P<title>.*)$", re.MULTILINE)

# Skills whose workflows are relevant to answering catalog questions. The
# connector-development and quality skills are deliberately excluded: they cover
# workflows CatalogPilot does not perform, and every extra token of instruction
# dilutes the ones that matter.
RELEVANT_SKILLS = ("using-datahub", "datahub-search", "datahub-lineage")

# Directories `npx skills add` writes to, in the order we prefer them.
SKILL_SEARCH_DIRS = (".agents/skills", ".claude/skills")

FALLBACK_INSTRUCTION = """\
You are CatalogPilot, a data catalog assistant with live access to DataHub.

Answer questions about datasets, dashboards, lineage, ownership and governance
by calling the available tools. Work in steps: search the catalog first, then
inspect the specific entities the search returns, then trace lineage if the
question is about impact or provenance.

Rules:
- Never guess a table, column, owner or URN. If you did not read it from a
  tool result, do not state it.
- Always include the URN of any asset you name, so the user can find it.
- When asked what breaks if something changes, trace DOWNSTREAM lineage and
  report the affected dashboards and datasets by name and platform.
- When asked where data comes from, trace UPSTREAM lineage.
- If a tool returns nothing, say so plainly rather than filling the gap.
- If the question is not about the catalog at all — the weather, arithmetic,
  world knowledge, or you yourself — do not search. Answer in one sentence
  that you work from the DataHub catalog, and name something you can answer
  instead. A wildcard search cannot answer such a question, and reading five
  datasets to explain that they are irrelevant spends the turn on nothing.
"""


def strip_inapplicable_sections(text: str) -> str:
    """Drop the sections that describe tools CatalogPilot does not expose.

    Sections are matched at heading levels 2 and 3, and dropping a level-2
    section drops the level-3 subsections beneath it too. Only whole sections
    are removed, so the surviving prose keeps the structure and wording DataHub
    published; nothing is paraphrased.
    """
    matches = list(_HEADING_PATTERN.finditer(text))
    if not matches:
        return text.strip()

    kept: list[str] = [text[: matches[0].start()].strip()]
    dropping_level: int | None = None

    for index, match in enumerate(matches):
        level = len(match.group("hashes"))
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)

        # A level-2 heading always ends a level-2 drop; any heading at or above
        # the level being dropped ends it.
        if dropping_level is not None and level <= dropping_level:
            dropping_level = None

        if dropping_level is not None:
            continue

        if _SKIPPED_SECTION_PATTERN.search(match.group("title")):
            dropping_level = level
            continue

        kept.append(text[match.start() : end].rstrip())

    return "\n\n".join(part for part in kept if part).strip()


def _read_skill(skills_root: Path, name: str) -> str | None:
    skill_file = skills_root / name / "SKILL.md"
    try:
        text = skill_file.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        # UnicodeDecodeError is a ValueError, not an OSError: a corrupted
        # SKILL.md would otherwise surface in the UI as a raw traceback.
        return None
    return strip_inapplicable_sections(text) or None


def find_skills_root(project_root: Path) -> Path | None:
    """Return the directory holding installed skills, or None if not installed."""
    for candidate in SKILL_SEARCH_DIRS:
        root = project_root / candidate
        if root.is_dir():
            return root
    return None


def build_instruction(project_root: Path | None = None) -> str:
    """Build the agent's system instruction.

    Uses the installed DataHub Skills when present, and the built-in fallback
    when they are not. The fallback is always included as the base so the
    agent's core rules (never invent URNs, always cite them) hold either way.
    """
    root = Path(project_root) if project_root is not None else Path.cwd()
    skills_root = find_skills_root(root)
    if skills_root is None:
        return FALLBACK_INSTRUCTION

    sections = [
        f"## DataHub workflow: {name}\n\n{body}"
        for name in RELEVANT_SKILLS
        if (body := _read_skill(skills_root, name)) is not None
    ]
    if not sections:
        return FALLBACK_INSTRUCTION

    guidance = "\n\n".join(sections)
    return (
        f"{FALLBACK_INSTRUCTION}\n"
        "Follow DataHub's own published workflows below when deciding which "
        "tools to call and in what order.\n\n"
        f"{guidance}"
    )
