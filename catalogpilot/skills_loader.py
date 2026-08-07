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

from pathlib import Path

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
"""


def _read_skill(skills_root: Path, name: str) -> str | None:
    skill_file = skills_root / name / "SKILL.md"
    try:
        text = skill_file.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return text or None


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
