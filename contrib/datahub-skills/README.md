# Upstream contribution: `datahub-document` skill

A proposed new skill for [`datahub-project/datahub-skills`](https://github.com/datahub-project/datahub-skills),
written while building CatalogPilot.

## The gap it fills

The MCP server and Agent Context Kit both expose `search_documents`, `grep_documents` and
`save_document`. No skill in the repository mentions any of them — a repo-wide code search
for all three returns **zero hits**.

`datahub-enrich` does list `documents` and the trigger `"add a document"` in its
description, so document requests route there and then find no workflow to follow. That
leaves an agent with tools it has no guidance for. `datahub-document` supplies the missing
workflow: recall existing knowledge before answering, and capture derived answers so the
work compounds instead of evaporating.

It also draws a boundary the other skills leave implicit — **enrich** writes metadata
attached to an entity; **document** writes standalone knowledge that can span many entities
and outlive any one of them.

## Contents

```
skills/datahub-document/
  SKILL.md                        # the skill: recall mode + capture mode
  README.md                       # usage, matching the other skills' shape
  references/document-tools.md    # signatures, env vars, verification
  templates/insight-document.md   # the document shape
```

Submitted upstream as [datahub-project/datahub-skills#115](https://github.com/datahub-project/datahub-skills/pull/115).

## Verified, not assumed

The workflow was run against the live DataHub Core instance rather than only read from the
source, which caught two calls an agent would have got wrong: `grep_documents` takes a
required `urns` list first (it greps inside documents already found, so it follows
`search_documents`), and `save_document` requires a `document_type`. Both are fixed, and the
sequence `search_documents` -> `grep_documents` -> `save_document` is confirmed working.

## How to submit it

The skills repo uses [Conventional Commits](https://www.conventionalcommits.org/), and the
PR title becomes the squash-merge commit and is enforced by CI:

```
feat: add datahub-document skill for knowledge capture and recall
```

Steps:

1. Fork `datahub-project/datahub-skills`.
2. Copy `skills/datahub-document/` from this directory into the fork's `skills/`.
3. Add a row to `skills/using-datahub/SKILL.md`'s routing table:
   `| **Save or search knowledge** (documents, runbooks, write-ups) | **Document** | /datahub-document |`
4. Add the skill to the repo `README.md` tables (What's in here, and Commands).
5. `pip install pre-commit && pre-commit install && pre-commit run --all-files`
   — CI re-runs prettier, markdownlint, and ruff.
6. Open the PR with the title above.

## Provenance

The version claims in `references/document-tools.md` were read from the
`mcp-server-datahub` source rather than inferred: `save_document` carries
`@min_version(cloud="0.3.16", oss="1.4.0")`, and the empty-catalog hide-list is
`DOCUMENT_TOOL_NAMES = frozenset({"search_documents", "grep_documents"})` — which is why
`save_document` still works on a fresh instance while the read tools do not appear.

Licensed Apache-2.0, matching both repositories.
