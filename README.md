# Open Maestro

A vendor-agnostic multi-agent orchestration runtime inspired by [claude-mpm](https://github.com/bobmatnyc/claude-mpm).

Open Maestro separates **agent definitions**, **orchestration logic**, and **model/runtime execution** so you can run the same specialist-agent workflows with Claude Code, Kimi Code, OpenAI-compatible APIs, or any future backend.

## Why this exists

`claude-mpm` is powerful but deeply Claude-specific:

- Requires the Claude Code CLI.
- Hard-codes Anthropic model names and the `claude-agent-sdk`.
- Agent definitions assume Claude-only behavior.
- MCP memory/search integrations are wired to Claude Code plugin conventions.

Open Maestro keeps the good parts (specialist agents, PM routing, memory, code search) and replaces the vendor-specific runtime layer with a small, pluggable adapter interface.

## What Kimi Code already does natively

If you are using Kimi Code CLI, you already have:

- Sub-agent spawning via the `Agent` tool (the tool used to launch this analysis).
- Built-in skills system (`--skills-dir`).
- Persistent memory via the `kuzu-memory` MCP server.
- Semantic code search via the `mcp-vector-search` MCP server.
- Multi-workspace support, session resume, and REST/WebSocket server.

Open Maestro does not replace Kimi Code. It provides a **portable, scriptable orchestration layer** that can:

1. Run outside of any single CLI session.
2. Drive Claude, Kimi, or API-based models from the same agent definitions.
3. Be embedded in services, CI pipelines, or cloud runners.

## Architecture

```
┌─────────────────────────────────────────┐
│           User / CI / Service           │
└─────────────────┬───────────────────────┘
                  │
┌─────────────────▼───────────────────────┐
│      Project Manager (Orchestrator)     │
│  - task routing  - context assembly     │
│  - memory recall - code search          │
└─────────────────┬───────────────────────┘
                  │
┌─────────────────▼───────────────────────┐
│      Vendor-Neutral Agent Registry      │
│  markdown definitions + model aliases   │
└─────────────────┬───────────────────────┘
                  │
┌─────────────────▼───────────────────────┐
│      AgentRuntime Adapter Layer         │
│  Kimi CLI  │  Claude CLI  │  API/SDK   │
└─────────────────────────────────────────┘
```

## Quick start

```bash
# Install
pip install -e ".[dev]"

# Run the demo
python examples/demo.py
```

## Runtime adapters

| Adapter       | Needs                                   | Best for                            |
|---------------|-----------------------------------------|-------------------------------------|
| `kimi-cli`    | `kimi` CLI on PATH                      | Kimi Code users, local workstations |
| `kimi-acp`    | `kimi` CLI + `agent-client-protocol`    | Real Kimi tool interception         |
| `claude-cli`  | `claude` CLI on PATH                    | Claude Code users                   |
| `claude-sdk`  | `claude-agent-sdk`                      | Real Claude tool interception       |
| `openai-sdk`  | `openai` package + API key              | API-only, CI, cloud runners         |

Models are selected by capability, not just alias.  The default registry lives
in `src/open_maestro/config/default_capabilities.yaml` and can be overridden in
`~/.open-maestro/capabilities.yaml` or `.open-maestro/capabilities.yaml`:

```yaml
models:
  kimi-k3:
    name: "Kimi K3"
    provider: kimi
    aliases: [smart, reasoning]
    identifiers:
      kimi-cli: kimi-code/k3
    capabilities:
      tier: premium
      tool_use: true
      vision: false
      reasoning: deep
      coding_strength: high
      max_context_tokens: 256000
      latency_hint: medium
      cost_level: medium
```

Open Maestro scores every model against a task profile extracted from the
prompt (or set via CLI flags) and picks the best concrete identifier for the
active runtime.  For example, a request for deep architectural reasoning will
prefer `kimi-code/k3` or `claude-opus-5-5`, while a quick summary will prefer
`kimi-code/kimi-for-coding` or `gpt-4o-mini`.

### Claude Code settings are not inherited

Every `claude` call Maestro makes (`claude-cli` and `claude-sdk`: steps,
resumes, forks, critics, review personas) runs with `--setting-sources=`. Your
`~/.claude/settings.json` output style, hooks, status line and
`permissions.allow` rules belong to your own sessions, so they never reach an
agent. Your login and `ANTHROPIC_API_KEY` work as before. The project's
`CLAUDE.md` still loads: Maestro passes the project directory with `--add-dir`
and `CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD=1`. Your personal
`~/.claude/CLAUDE.md` does not load. The chain planner loads no settings and
no `CLAUDE.md`.

MCP servers follow the same rule. Your user-level MCP servers from
`~/.claude.json` do not load, and Claude Code does not load the project's
`.mcp.json` by itself. An agent gets those servers only from
`settings_sources: [project]` (for `.mcp.json`) or from an `--mcp-config`
that Maestro passes (see
[MCP server auto-configuration](#mcp-server-auto-configuration)). claude.ai
connectors (MCP source `claudeai`) are not affected by this flag.

If agents need the project's own `.claude/settings.json` (or
`.claude/settings.local.json`), opt in through `.open-maestro/config.yaml`:

```yaml
settings_sources: [project]   # also: local. "user" is ignored.
```

## SDK runtimes and tool interception

CLI adapters are limited: they spawn a subprocess and parse the final output.
They cannot intercept individual tool calls.

SDK adapters run agents programmatically and support real async tool guards.
The `openai-sdk` runtime is the most broadly usable today: it drives any
OpenAI-compatible chat-completions endpoint (OpenAI, Azure, and several open
weight providers) and executes Read/Write/Bash/Grep locally while invoking the
`tool_guard` before each call.

```python
from open_maestro.runtime.factory import create_runtime
from open_maestro.runtime.base import AgentConfig

runtime = create_runtime("openai-sdk")

async def guard(tool_name: str, tool_input: dict) -> bool:
    return tool_name not in {"Write", "Bash"}

result = await runtime.run_with_hooks(
    "refactor the parser",
    tool_guard=guard,
    config=AgentConfig(model="smart"),
)
```

- `openai-sdk` implements a full tool loop; tool calls are executed locally and
  guarded before execution.  It also honours `blocked_tools` and `allowed_tools`.
- `claude-sdk` uses `claude-agent-sdk` and its `can_use_tool` callback.
- `kimi-acp` uses `agent-client-protocol` to talk to `kimi acp` and guards
  permissions through the ACP `request_permission` client callback.

Install the optional dependencies:

```bash
pip install open-maestro[openai,claude-sdk,kimi-acp]
```

## Agent and skill sources

Open Maestro can sync agents and skills from Git repositories, just like
claude-mpm.  The MIT-licensed ``claude-mpm-skills`` repository is
pre-registered as a default skill source, so it is available on first run
unless you remove it:

```bash
# List configured sources (claude-mpm-skills appears by default)
maestro --list-sources

# Add a custom skill source
maestro --add-skill-source https://github.com/yourorg/your-skills

# Add a custom agent source
maestro --add-agent-source https://github.com/yourorg/your-agents

# Force a fresh sync before running
maestro --sync-sources "refactor the parser"

# Skip syncing on a normal run
maestro --skip-sync "refactor the parser"
```

Sources are cloned to ``~/.open-maestro/sources/`` and refreshed once per day
(by default) using ``git ls-remote`` to check for updates.  Each source can
optionally specify a subdirectory (e.g., ``agents/`` or ``skills/``) where the
Markdown files live, plus a list of glob exclude patterns to skip non-skill
files such as documentation. In the console, Admin › Sources & skills has a
Sync now button that reloads that console's agents; a running REPL keeps the
agents it loaded at start until it is restarted.

## Agent definitions

Agents are plain Markdown files with YAML frontmatter:

```markdown
---
id: engineer
name: Software Engineer
role: engineer
model: smart
tools:
  - Read
  - Edit
  - Bash
skills:
  - python
  - testing
required_capabilities:
  tool_use: true
  coding_strength: high
---

# Primary Role
Implement, refactor, and test code changes.

# When to Use
Select for implementation tasks, bug fixes, and refactoring.
```

`required_capabilities` tells the orchestrator what the agent needs from its
model (vision, deep reasoning, high coding strength, large context window).  The
orchestrator merges those requirements with the task profile so the right model
is selected even when the prompt alone is ambiguous.

### Tiered agent loading

Agents are loaded from three tiers, in order of precedence:

1. **Project agents** in `./.open-maestro/agents/`
2. **User agents** in `~/.open-maestro/agents/`
3. **Bundled agents** shipped with Open Maestro

Later tiers override earlier tiers for agents with the same id.  Use project
agents for repository-specific specialists and user agents for personal
defaults.

### Agent inheritance

Agents can extend another agent via the `extends` field.  The child inherits
scalar fields, tool lists, blocked tools, skills, and capabilities, and then
overrides them with its own values.  Agents whose id starts with `base-` are
treated as abstract templates and are not returned in the final registry.

```markdown
---
id: base-engineer
name: Base Engineer
role: engineer
model: smart
tools:
  - Read
---

Base instructions.
```

```markdown
---
id: engineer
name: Software Engineer
role: engineer
extends: base-engineer
tools:
  - Edit
---

Specialized instructions.
```

### Skills

Skills are reusable instruction modules stored in `./.open-maestro/skills/`,
`~/.open-maestro/skills/`, or the bundled `skills/` directory.  Agents declare
the skills they need in their frontmatter; the loader appends the skill content
to the agent's system prompt after inheritance is resolved.

```markdown
---
id: python
name: Python Best Practices
tags:
  - python
  - style
---

# Python Best Practices

Write idiomatic, maintainable Python code.
```

Use `--skills-dir` to point to a project skills directory from the CLI.

The same definition can be executed by Kimi, Claude, or an API runtime.  Runtime
adapters map vendor-neutral config fields to provider-specific CLI flags:

| Config field | Kimi CLI | Claude CLI | OpenAI SDK |
|---|---|---|---|
| `model` | `-m` | `--model` | `model=` |
| `allowed_tools` | system prompt* | `--allowedTools` | tool filter |
| `blocked_tools` | system prompt* | `--disallowedTools` | tool filter |
| `permission_mode` | `--auto` / `--yolo` | `--permission-mode` (mapped†) | not applicable |
| `mcp_servers` | unsupported | `--mcp-config` (temp JSON) | not yet |
| `max_turns` | ignored | `--max-turns` | loop limit |

*Kimi prompt mode has no native allow/block flags, so restrictions are injected
into the system prompt.

†The Claude CLI and Claude Agent SDK use their own mode names, so Maestro maps them
(`runtime/permissions.py`): `allow`→`acceptEdits`, `auto`→`auto`,
`yolo`→`bypassPermissions`, `read-only`→`plan`.

## MCP server auto-configuration

Open Maestro discovers MCP server configs automatically from:

1. ``./.open-maestro/mcp.json`` or ``mcp.yaml``
2. ``~/.open-maestro/mcp.json`` or ``mcp.yaml``
3. ``./.mcp.json`` (Claude Code convention)
4. ``OPEN_MAESTRO_MCP_CONFIG`` environment variable
5. ``--mcp-config <path>`` CLI flag

Example ``.mcp.json``:

```json
{
  "mcpServers": {
    "memory": {
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-memory"]
    },
    "fetch": {
      "command": "uvx",
      "args": ["mcp-server-fetch"]
    }
  }
}
```

Runtime support:

- **claude-cli** — passes the config directly via ``--mcp-config``.
- **openai-sdk** — spawns each MCP server over stdio, lists its tools, and makes them available to the model through the built-in tool loop (requires the ``mcp`` package).
- **kimi-cli** — MCP servers must be configured in Kimi Code settings; Open Maestro warns if a config is present.

## Local console (`maestro --ui`)

A browser console for the current project, served from your own machine. It needs the optional `[ui]` extra:

```bash
pip install 'open-maestro[ui]'
maestro --ui                 # prints and opens http://127.0.0.1:<port>/#t=<token>
maestro --ui --no-browser --ui-port 8765
```

The server binds to loopback only (`--ui-host` accepts `127.0.0.1` or `localhost`). The token in the URL fragment is single-use: the page exchanges it once for an HttpOnly session cookie, reloading the page keeps the session, and a new tab or another browser needs that cookie (otherwise relaunch `maestro --ui` for a new URL); API calls without it get 401, and requests with a foreign `Host` or a cross-site `Origin` get 403. Ctrl+C stops it. Without the extra, `maestro --ui` prints the install hint and exits 1. Until the web app is built into `src/open_maestro/ui/static/` (needs Node; source checkouts only), `/` shows a fallback page with the API links.

Each console serves one project. The Projects picker (`/api/projects`) lists every project you have used with Maestro (`~/.open-maestro/projects.yaml`); opening one reuses its running console or starts `maestro --ui --no-browser` in that directory (log in `~/.open-maestro/ui-logs/<id>.log`), so you get one server per project.

From the console you can run turns in that project, with the same agents, memory and run lock as the REPL:

- **Launch** a playbook prompt for the current milestone (`GET /api/prompts`). Its inputs are pre-filled with your remembered answers, and prompts still gated by `after` are shown with what unlocks them.
- **Ask** a free-form question, optionally pinning an agent, model or runtime, or turning chain, swarm or dry run on or off (`GET /api/agents`, `GET /api/models`).
- **Watch it live.** `GET /api/events` is a Server-Sent Events feed of the turn's events (tool calls, text, critic gates, `run.started` / `run.completed`). It is redacted like the run log and replays after a reconnect. **Cancel** acts like Esc Esc in the REPL.
- **Answer the agent.** Its awaiting-input questions appear in the Inbox (`/api/awaiting-input`). Rule on each one or defer it; the reply runs as the next turn in the same session. Mid-turn questions, such as escalating to a paid model, appear there too (`/api/interactions`). An unanswered one is cancelled after 30 minutes.
- **Browse runs** (`/api/runs`) from the console, the REPL and the CLI, with the result, event log, tokens and cost.

One run at a time per project: while a REPL, CLI or console run holds `.open-maestro/run.lock`, a launch answers 409 and names the holder. `--runtime`, `--model` and `--agent` given with `--ui` are defaults for runs that do not choose their own; `--skip-sync` and `--no-memory` apply as in the REPL. A restarted console starts a fresh conversation.

**Blocking critic (`--critic-blocking`).** By default a chain's per-step code-critic verdict is advisory: a BLOCK adds a banner and the next step still runs. With `--critic-blocking`, a BLOCK after any step but the last stops the chain before the next step starts. In the console the run pauses on a `critic.gate` card in the Inbox and on Run detail: the message names the gate, the step, the files, the number of findings and the deadline. **Yes** approves and continues with the next step. **No** rejects, and so do no answer within 30 minutes and Esc. A rejected run ends `failed` with `critic_rejected`. It keeps the output of the steps that ran, and it is not recorded in prompt history and does not advance the milestone. The REPL and the one-shot CLI never prompt: they stop the chain at the BLOCK and print why, and the one-shot CLI exits 1. Each decision is recorded on the gate in the run record (`critic_gates[].decisions`) and sent as a `critic.decision` event. WARN and PASS never pause, and neither do a BLOCK after the last step, the advisory critics (single-agent, artifact, swarm) or swarm runs. The flag cannot be combined with `--no-critic-gate`. It is exported as `MAESTRO_CRITIC_BLOCKING=1`, so consoles opened from the Projects picker inherit it. `GET /api/project` reports `critic_mode` (`blocking`, `advisory`, or `off` when the critic gate is disabled, as in the demo).

### Demo mode (`maestro --ui --demo`)

```bash
maestro --ui --demo                      # opens the console on a demo project
maestro --ui --demo --no-browser --ui-port 0
```

`--demo` (valid only with `--ui`) serves a throw-away copy of the packaged **Acme Claims Portal (demo)** project: one epic, "Claims intake modernisation", at 26% (intake and execution planning complete, the design blueprint in progress at 40%), blocker RR-2 on build planning, and ten past runs. Every turn runs on the scripted runtime (`src/open_maestro/ui/demo/script.yaml`), whatever runtime, model, chain or swarm setting the request asks for: no model is called, no tokens are spent and nothing leaves the machine. Launching **design-001** streams a scripted tool log for about 16 seconds, writes `docs/blueprint-claims-intake.md`, ends with a critic WARN (two findings; 41,210 input / 6,893 output tokens, $0.30) and leaves two kickoff questions (OQ-3, OQ-4) in the Inbox. The Launch form for design-001 shows its remembered inputs (epic name, target repository). Ruling on the questions runs the scripted follow-up; the design blueprint's artifact check is then satisfied and the fixture's recorded deep reviews cover the final documents, so **Mark complete** succeeds without Force. Other prompts and Ask turns get short scripted answers. `OPEN_MAESTRO_SCRIPT_FAST=1` removes the delays.

The project is copied to a temporary directory, with its timestamps moved so that the newest past run ended ten minutes ago. While the demo runs, `HOME` points into that directory, so the Projects picker, the console record and sessions never touch your real `~/.open-maestro`. Source sync, memory and LLM routing are off. Ctrl+C deletes the directory. `GET /api/project` reports `demo: true`, which shows the Demo banner.

## Memory and search

Open Maestro integrates with the same MCP tools already available in your environment:

- **kuzu-memory** for project context, preferences, and decisions.
- **mcp-vector-search** for semantic code search.

These are accessed through thin async clients so the orchestrator can recall context and find code before delegating to a specialist agent.

## CLI usage

```bash
# Run with auto-detected runtime and auto-selected model
maestro refactor the budget import parser

# Force a fast/cheap model
maestro --fast summarize the codebase

# Request deep reasoning
maestro --reasoning design the async worker architecture

# Vision/multimodal task
maestro --vision explain this screenshot

# Override model alias explicitly
maestro --model kimi-code/k3 write tests for the router

# Use memory and semantic code search
maestro --memory --search "why is the import failing"

# Inspect the plan without calling an LLM
maestro --show-plan refactor the budget import parser

# Run with tool guardrails
maestro --deny-dangerous --block-tools Bash "fix the parser"
maestro --permission-mode read-only "review the codebase"

# Resume or fork a previous session
maestro --resume             # list recent sessions
maestro --resume sess_abc "continue refactoring"
maestro --fork sess_abc "explore an alternative approach"

# Adversarial review of a design doc (gating personas, pinned to one runtime/model)
maestro --review docs/blueprint.md --runtime claude-cli --model claude-haiku
```

`maestro --review <doc>` seats every review persona on the `--runtime`/`--model` pin when one is given (unpinned, the router picks each seat), prints one `review: <persona> <runtime>/<model> $<cost> · … · total $<sum>` line after the gate verdict, and records the run under `.open-maestro/runs/` (surface `cli-review`, one step per persona) so the console's Runs list shows what the review spent.

## Guardrails, sessions, and context pressure

Open Maestro enforces permission policies and persists session state:

- `--deny-dangerous` blocks destructive shell commands.
- `--allowed-tools` restricts the agent to an explicit allow-list.
- `--block-tools` and agent `blocked_tools` deny specific tools.
- `--permission-mode read-only` denies mutating tools.
- `--resume` / `--fork` continue previous sessions.
- `--max-context-tokens`, `--warning-threshold`, and `--critical-threshold` configure the context budget.
- Context usage is tracked cumulatively across resumes; when the critical threshold is crossed, a resume log is returned so you can start a fresh session without losing progress.
- Sessions are saved atomically and can be pruned with the `SessionStore` API.

## Status and team deployment

This is an **alpha/reference prototype**. The vendor-agnostic abstraction, agent
registry, router, memory clients, and runtime adapters are all functional and
tested. It works well today for research, analysis, planning, and simple coding
tasks across Claude, Kimi, and OpenAI-compatible backends.

CLI runtimes delegate by spawning the vendor CLI as a subprocess, so they cannot
intercept individual tool calls. For real tool guardrails and complex multi-step
implementation work, use the `openai-sdk` or `claude-sdk` runtimes.

See [`docs/DEPLOY.md`](docs/DEPLOY.md) for instructions on distributing Open
Maestro to an engineering team on Ubuntu or WSL.
