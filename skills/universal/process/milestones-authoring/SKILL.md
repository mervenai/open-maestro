---
id: milestones-authoring
name: Milestone Plan Authoring (milestones.yaml)
tags:
- maestro
- milestones
- dashboard
- project-state
- authoring
---

# Milestone Plan Authoring (milestones.yaml)

Record progress in a maestro project's milestone plan (`.open-maestro/milestones.yaml`, the single source of truth for the dashboard) without ever editing that file. **Do not edit, write, append to, move or delete any file under `.open-maestro/`, by any tool or script.** Maestro writes the plan itself: it validates every save, writes atomically, keeps the last good plan as a backup and recomputes the summary. Agent steps are denied writes there, and an edit made outside Maestro is flagged on the console as `plan_externally_modified`.

Use when the user says any of: "add a milestone", "add a gate", "update milestones.yaml", "sync blockers", "mark a blocker resolved", "the dashboard is stale", or whenever your work changes a blocker, a milestone status or a milestone note.

## How to record a change

1. **Maestro MCP tools available** (the project was wired with `maestro --mcp-init`, and tools named `mcp__maestro__*` are in your tool list): use them. They enforce the plan's invariants in code.
   - `get_state`, `list_blockers` — read the current plan.
   - `add_blocker(epic_id, milestone_id, description)` — a new active blocker.
   - `resolve_blocker(blocker_id, resolution, date)` — dated resolution; the entry stays as history.
   - `set_milestone_status(epic_id, milestone_id, status, note)` — status flip with an optional dated note.
   - `add_milestone_note(epic_id, milestone_id, text)` — a dated one-line note.
   - `add_epic(epic_id, name, order, skip_intake)` — a work epic with the 8 standard milestones.
2. **No Maestro MCP tools** (the normal console case): do not edit files under `.open-maestro/`. Put proposed blockers and notes in a `## Milestone updates` section at the end of your output; the operator applies them. One line per change:

   ```markdown
   ## Milestone updates
   - add blocker: <epic_id>/<milestone_id> — <one line: register ID, what blocks, owner of the next step, doc pointer>
   - resolve blocker: <blocker id or register ID> — Resolved <YYYY-MM-DD>: <verdict + decision source>
   - set status: <epic_id>/<milestone_id> -> <not_started|in_progress|blocked|completed|skipped> — <optional note>
   - note: <epic_id>/<milestone_id> — <dated one-line note with doc pointer>
   - new milestone: <epic_id>/<id>, order <n>, weight 0 — <provenance: date, decision/doc, what it gates>
   ```

   Write nothing for an unchanged plan. Never claim the plan was updated: say the updates are proposed.

Read the plan with the `Read` tool (or `get_state`). Shell commands that name `.open-maestro/` (`cat`, `ls`, `grep`, scripts) are denied in agent steps.

## Know the model first

- `.open-maestro/milestones.yaml` → `MilestonePlan`: `project_id`, `project_name`, `last_updated`, `epics:[]`, `summary:`.
- **Epic** → `milestones:[]`. The standard 8 lifecycle phases (`intake-discovery` … `retrospective-findings`) come from maestro's built-in template (`src/open_maestro/milestones/templates.py`) and are stamped onto every work epic by auto-populate. Extra milestones per epic are allowed — see "Adding a custom milestone" below.
- **Milestone** fields: `id`, `name`, `order` (integer, unique per epic — the dashboard sorts by it), `weight` (0–100-ish share of `overall_completion`), `client_visible`, `status` (`not_started` / `in_progress` / `completed`), `started_at`, `artifacts:[]`, `exit_criteria:[]`, `blockers:[]`, `notes`.
- **Blocker** fields: `id` (timestamp-style, e.g. `2026-10-21T00:00:00.000003`), `description`, `epic_id`, `milestone_id` (must point at its real location), `created_at`, `resolved_at` (null while active; ISO date when resolved — set it, never delete the entry).
- **`summary:`** fields: `overall_completion` (weight-derived percentage), `current_milestone_ids`, `next_milestone_ids`, `active_blockers` (flattened list), `client_ready`. Maestro recomputes these from the epic/milestone tree on every write; nobody maintains them by hand.

## Rules for every recorded change

- **Blockers are one line each and stay as history.** A resolved blocker keeps its entry with `resolved_at` and the dated resolution; nothing is deleted. Maestro keeps `summary.active_blockers` equal to the active per-milestone blockers on every save, so there is no second list to maintain.
- **Never renumber or delete** milestones or orders; retire them with a note instead.
- **A removal or resolution needs a dated decision source** (change-report row, freeze-gate row, quoted stakeholder answer).

## State deltas, not narrative

The yaml is the *decision layer*, not the *discussion layer*. It gets dated one-line state deltas with a doc pointer; its growth stays linear in decisions, and the dashboard renders only this layer (blocker descriptions + milestone statuses — notes and exit criteria never reach the dashboard). Everything longer has a sanctioned home:

- **Blocker resolution:** `resolved_at` + one appended line ("Resolved 2026-10-24: <verdict + decision source>"). Full analysis → `docs/design-decisions.md` per-ID section (decision-register skill's detail home); the cell carries `full analysis: docs/design-decisions.md#<id>`.
- **New blocker:** one-line description (what blocks, owner of the next step, doc pointer). Batch related items into ONE umbrella blocker (list the member ids) rather than N rows — the dashboard shows every active blocker until resolved.
- **Status flips:** one dated `notes` line. No narrative paragraphs.
- **Narrative, evidence, client-answer text:** the decision-register CSV, `design-decisions.md`, or kuzu memory. Link, never copy, into the yaml.

## Adding a custom milestone

**First decide: blocker or milestone?** A sign-off gate, conformance check, or external dependency with no artifacts, no completion weight, and no build work of its own is a **blocker on the milestone it gates** — not a new milestone. It would render as an extra phase after the standard 8 and dilute the phase list (the dashboard has no separate gate section). Reserve custom milestones for trackable work with real deliverables and exit criteria.

Maestro never invents these, and no MCP tool adds one: propose it as a `new milestone` line under `## Milestone updates` (see "How to record a change") and the operator adds it. The proposal must satisfy every rule or the dashboard misleads:

- **Stable kebab-case id**, never renumbered later (other artifacts cite `epic_id/milestone_id`).
- **`order`** = the next free integer in that epic. It will render after the standard phases, numbered accordingly — that is expected; the dashboard has no separate "gate" section.
- **`weight: 0`** unless the milestone should genuinely move `overall_completion`. A tracking gate that shows as 5% of the project bar is a lie.
- **`client_visible: true`** only if it belongs in a client-facing view.
- **`notes` must carry provenance:** creation date, the decision/doc/commit that created it ("Gate created v4.1 2026-10-20 (5b34a81)"), what it gates, and how its target date gets decided. The notes changelog convention: append dated pass lines, never rewrite history.

## Dashboard regeneration (operator step for visible changes)

The dashboard is a static export the operator refreshes after the plan changes:

```bash
cd <project> && maestro --export-dashboard html > dashboard.html.new
grep -c "class='blocker'" dashboard.html.new   # == the active-blocker count
mv dashboard.html.new dashboard.html
```

The published dashboard (merven.ai link) changes only when republished (`--publish-dashboard`) — a deliberate, client-visible step; confirm with the user before publishing.

## Relationship to other skills

- **`decision-register`** — the blocker reconciliation protocol and the decision-register CSV (client feedback artifact). Use it to derive *which* blockers change; use this skill for *how* to record them.
- **`traceability-matrix`** — story/impl/test status vocabulary; it reads the plan at phase boundaries but never writes it.

## Checklist

- [ ] No file under `.open-maestro/` edited, written or moved, by any tool or script
- [ ] Changes recorded through the maestro MCP tools when available, else listed under `## Milestone updates` at the end of the output
- [ ] Only dated one-line state deltas; narrative linked (register / design-decisions.md / memory), not copied
- [ ] Gate-with-no-work items (sign-off / conformance / dependency) recorded as blockers on the milestone they gate, not as custom milestones
- [ ] Proposed custom milestones: stable id, next free `order`, `weight: 0`, provenance
- [ ] Resolutions carry a date and a decision source; nothing deleted
