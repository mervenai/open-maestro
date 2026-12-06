# Deploying Open Maestro to an Engineering Team

This guide covers installing Open Maestro on internet-connected Ubuntu or WSL
workstations for a team of engineers.

## Current state (read this first)

Open Maestro is a multi-agent orchestration layer with
orchestrator-enforced, machine-checked quality gates. For the current
release, see [CHANGELOG.md](../CHANGELOG.md).

- Vendor-agnostic agent routing across Claude, Kimi, and OpenAI-compatible
  models; model arbitration picks the cheapest capable backend per task,
  with `OPEN_MAESTRO_RUNTIME`/`--runtime`/`/model` pins honored end-to-end.
  The model registry rotates with vendor releases (see CHANGELOG):
  `claude-opus-5-5` is the current claude-cli reasoning flagship
  (`claude-sonnet-5-5` the default/smart seat; `claude-fable-5-1` registered
  opt-in) and DeepSeek Flash holds the `fast` alias.
- Research, planning, documentation, and code-change workflows
- Milestone-guided project lifecycle with client-facing dashboard
  - projects contain **epics** (workstreams/features); each epic contains
    the 8 standard lifecycle **milestones**
  - milestone prompts defer format and ID discipline to versioned skills
    (decision-register, epic-breakdown, blueprint-contract,
    milestones-authoring, …), so methodology fixes ship with the package
  - bundle execution: implementation work is batched into bundles (grouped
    by repo/stack/touch-point, ~5-step lean process), cutting per-story
    agent rounds by ~75% on measured projects
- **Adversarial review layer**: seven fresh-agent audit personas, a
  sha-keyed gate ledger with carry/delta, a multi-model adversarial panel
  (Kimi k3 / GPT-4o mini / Claude / DeepSeek seats, anonymized cross-ranking,
  fast-tier seats never chair), and blueprint deep review with an admission
  bar. `maestro --review <doc>` runs the gating personas; `/complete`
  refuses to close a milestone whose blueprint artifacts fail the gate
- **Auto deep review**: milestone-significant blueprint edits (new
  artifact, ≥150 changed lines, or version-marker change) trigger the
  3-persona audit automatically after the turn; full persona reports persist
  to `.open-maestro/reviews/`
- Persistent project memory via kuzu-memory
- Semantic code search via mcp-vector-search — exposed to agent seats
  through MCP, with a vetted read-only tool set for restricted auditor
  agents; per-project indexing, gitignored code snapshots re-includable via
  `force_include_paths`
- Live activity monitor (`--monitor`) showing current agent, runtime, model, and state
- Per-turn quality gates: automatic code-critic review pass after
  implementation turns, an artifact-critic citation tripwire for design
  docs, and a security scan gate prompt (gitleaks, semgrep, dependency
  audit, SBOM) at the end of implementation

CLI runtimes (`claude-cli`, `kimi-cli`) spawn a subprocess and parse the final
output, so they cannot intercept individual tool calls. For full tool-call
guardrails and mid-task handoffs, use the `openai-sdk` or `claude-sdk` runtimes.

## What each engineer needs

1. **Ubuntu 22.04+ or WSL2** with a normal internet connection.
2. **Python 3.11 or higher**.
3. **One backend CLI or SDK**:
   - `claude` CLI for Claude Code users
   - `kimi` CLI for Kimi Code users
   - or the `openai` Python package for the `openai-sdk` runtime (cloud or local/Ollama)

## Distribution options

### Option A: Distribute the pre-built wheel (recommended)

Build the wheel once and share it with the team:

```bash
cd /Users/jj/dev/open-maestro
python -m build --wheel
# Share dist/open_maestro-<version>-py3-none-any.whl
```

Each engineer runs the install script:

```bash
./install-ubuntu.sh /path/to/open_maestro-<version>-py3-none-any.whl
```

To also install SDK runtimes and their Python dependencies:

```bash
# openai-sdk runtime (cloud OpenAI, Azure, Ollama, vLLM, DashScope, etc.)
OPENAI=1 ./install-ubuntu.sh /path/to/open_maestro-<version>-py3-none-any.whl

# All SDK runtimes
OPENAI=1 CLAUDE_SDK=1 KIMI_ACP=1 ./install-ubuntu.sh /path/to/open_maestro-<version>-py3-none-any.whl
```

The `OPENAI=1` flag installs the `openai` package, which is required for the
`openai-sdk` runtime even when you only use it with a local Ollama server.

### Option B: Install from source

For engineers who will hack on Maestro itself:

```bash
git clone https://github.com/yourorg/open-maestro.git
cd open-maestro
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev,openai,claude-sdk,kimi-acp]"
```

### Option C: Publish to a private PyPI index

If your team has a private PyPI, publish the wheel there:

```bash
pip install twine
twine upload --repository your-private-pypi dist/*.whl
```

Then each engineer installs with:

```bash
pip install --index-url https://your-pypi.example.com/simple open-maestro
```

## Install script details

`scripts/install-ubuntu.sh` does the following:

1. Finds Python 3.11+.
2. Creates `~/.open-maestro/venv`.
3. Installs the wheel (and optional extras).
4. Symlinks `~/.local/bin/maestro` to the venv binary.
5. Prints next steps.

If `~/.local/bin` is not on the user's PATH, the script prints a warning with
the line to add to `~/.bashrc` or `~/.zshrc`.

## Verify the install

```bash
maestro --version
maestro --list-runtimes
maestro --interactive
```

You should see:

- A version string
- Available runtimes (at least the ones matching installed CLIs/API keys)
- The interactive prompt with no "No agent definitions found" error

## Local Operator Console (optional)

The browser console (`maestro --ui`) ships behind the `[ui]` extra (FastAPI, uvicorn, sse-starlette); CLI-only installs do not need it:

```bash
pip install '/path/to/open_maestro-<version>-py3-none-any.whl[ui]'
cd /path/to/project && maestro --ui    # or --no-browser to only print the URL
```

The URL printed to stderr (`Maestro console: http://127.0.0.1:<port>/#t=<token>`) carries a single-use token generated at each launch: the first page that opens it exchanges the token for a session cookie, after which the URL no longer signs anyone in. Reloading the page keeps the session; a new tab in the same browser shares the cookie, but another browser (or a cleared cookie) needs a relaunch of `maestro --ui` for a new URL. Open it on the same machine. The server listens on loopback only, there is no remote-binding option, and running consoles are listed in `~/.open-maestro/ui-servers.yaml` (pid, port, path; no tokens) until they exit. Without the extra, `maestro --ui` prints an install hint and exits 1.

**Demo mode.** `maestro --ui --demo` needs no backend, credentials or network. It serves a temporary copy of the packaged "Acme Claims Portal (demo)" project on the scripted runtime, with a Demo banner, and deletes the copy on Ctrl+C. While it runs, `HOME` points into the temporary directory, so it leaves no trace in `~/.open-maestro`. It works from an installed wheel (the fixture ships in it), so it is a quick way to check a `[ui]` install or to show the console to someone. See the README, "Demo mode".

## Backend setup

### Claude Code

Install the Claude Code CLI and authenticate:

```bash
npm install -g @anthropic-ai/claude-code
claude auth login
```

> **Tool interception caveat:** `claude auth login` is enough for the `claude-cli`
> subprocess runtime, but it is **not** enough for real tool interception. When
> Maestro delegates `run_with_hooks` to the Claude Agent SDK, the SDK requires an
> Anthropic API key. Install the SDK extra and set the key:
>
> ```bash
> CLAUDE_SDK=1 ./install-ubuntu.sh /path/to/open_maestro-1.13.0-py3-none-any.whl
> export ANTHROPIC_API_KEY="sk-ant-..."
> ```
>
> Without `ANTHROPIC_API_KEY`, the `claude-cli` runtime will still work, but it
> will enforce guardrails via the system prompt only.

### Kimi Code

Install the Kimi Code CLI and authenticate:

```bash
# Follow Moonshot AI's current installation instructions for kimi
kimi --version
```

### OpenAI-compatible API

The `openai-sdk` runtime needs the `openai` Python package. If you did not install
with `OPENAI=1`, add it manually:

```bash
~/.open-maestro/venv/bin/pip install openai
```

Set environment variables or pass flags per command:

```bash
export OPENAI_BASE_URL="https://api.openai.com/v1"
export OPENAI_API_KEY="sk-..."
maestro --runtime openai-sdk "refactor the parser"
```

For local models (e.g., Ollama):

Maestro can route to any OpenAI-compatible local server. The easiest path is
Ollama, which is auto-detected on the default port (`localhost:11434`).

### Step 1 — Install and start Ollama

```bash
brew install ollama        # macOS
# or follow https://ollama.com/download for Linux/Windows
ollama serve               # skip if already running
```

If `ollama serve` fails with `address already in use`, Ollama is already running.

### Step 2 — Pull a local model

Recommended models:

- `deepseek-coder-v2` — large MoE coding/reasoning model. This is the **only**
  default local entry with `reasoning: deep`. However, the Ollama image does not
  expose function calling through the OpenAI-compatible endpoint, so Maestro
  marks it as `tool_use: false`. It is the best local choice for non-tool deep
  reasoning (e.g., design explanations, migration plans), but for deep-reasoning
  tasks that must search the codebase or invoke tools, Maestro will fall back to
  `qwen2.5-coder:32b` or escalate to a frontier model. Requires ~150 GB of disk
  and high-end GPU(s); use only if you have the hardware.
- `qwen2.5-coder:32b` — strong open-weights coding model, comparable to Claude
  Sonnet 3.5 on many coding benchmarks. Good for implementation, code review,
  and standard-tier analysis. Alias `local-smart` / `local-coder` / `local`.
  Requires ~20 GB of disk and roughly 24 GB of VRAM (or CPU RAM with
  quantization).
- `qwen3:8b` or `llama3.1:8b` — lightweight options for fast, cheap tasks only.
  They are **not** appropriate for architectural analysis or complex design work.

```bash
ollama pull qwen2.5-coder:32b
# Required for deep-reasoning / architecture work:
ollama pull deepseek-coder-v2
```

Verify the pull:

```bash
ollama list
```

### Step 3 — Install the `openai` package

The `openai-sdk` runtime needs the `openai` Python package. If you did not install
with `OPENAI=1`, add it manually:

```bash
~/.open-maestro/venv/bin/pip install openai
```

### Step 4 — Point Maestro at the local endpoint

Either set an environment variable:

```bash
export OPENAI_BASE_URL="http://localhost:11434/v1"
```

or pass it per command:

```bash
maestro --runtime openai-sdk --openai-base-url http://localhost:11434/v1 ...
```

No API key is needed for Ollama.

### Step 5 — Run Maestro with the local model

Use the model alias registered in the default capability registry:

```bash
# DeepSeek Coder V2 (alias: local-reasoning) — deep reasoning / architecture
maestro --runtime openai-sdk --model local-reasoning "design the data migration"

# Qwen 2.5 Coder 32B (aliases: local-smart, local-coder, local)
maestro --runtime openai-sdk --model local-smart "refactor the auth module"

# Qwen 3 8B (aliases: local, fast) — quick, cheap tasks only
maestro --runtime openai-sdk --model local "summarize this file"
```

Or let Maestro prefer local models automatically:

```bash
maestro --prefer-local "summarize the codebase"
```

When `--prefer-local` is used, Maestro considers every local model in the
registry and picks the cheapest capable one for the task profile. Because
`qwen2.5-coder:32b` now carries the `local` alias, standard coding tasks will
prefer it over `qwen3:8b`. Fast/cheap tasks may still pick `qwen3:8b` because it
is cheaper and faster. Deep-reasoning tasks require `deepseek-coder-v2`.

You can still set `OPENAI_BASE_URL` explicitly if Ollama runs on a non-default
host or port:

```bash
export OPENAI_BASE_URL="http://localhost:11434/v1"
maestro --prefer-local --runtime openai-sdk --model qwen2.5-coder:32b "summarize the codebase"
```

### Interactive mode with permission-based escalation

In `maestro --interactive`, you can prefer local models while keeping frontier
(cloud) models as a permission-based fallback:

```bash
maestro --interactive
> /local
Local preference: on. Maestro will ask before escalating to a frontier model.

> design the data migration API
# If no capable local model is available, Maestro asks:
# "No capable local model found. Escalate to kimi-cli/kimi-code/k3?"
# Answer y/n.
```

Deep-reasoning tasks such as architectural analysis require a local model with
`reasoning: deep`. The only default local entry with that capability is
`deepseek-coder-v2`. If you have not pulled it, `/local` mode will ask to
escalate to a frontier model (e.g., Kimi K3 or Claude Opus) for those tasks.

Or start interactive mode with the escalation behavior already enabled:

```bash
maestro --ask-escalate --interactive
```

`/local` is a toggle; run it again to turn local preference off. When local
preference is on and the task is beyond the local model's capability, Maestro
proposes the specific vendor/runtime and model it would switch to and waits for
your approval.

## Default model and runtime preferences

Maestro picks the runtime and model in one of two ways:

1. **Pinned runtime** — if you set `--runtime` or `OPEN_MAESTRO_RUNTIME`, every
   turn uses that runtime. This is the simplest setup but it never escalates to
   a different vendor, even for hard reasoning tasks.
2. **Arbitrated selection** — if no runtime is pinned, Maestro chooses the cheapest
   capable backend for each task profile. This lets a Kimi default escalate to
   Claude for deep-reasoning prompts.

### Recommended per-user defaults

Model overrides live in `capabilities.yaml`: `~/.open-maestro/capabilities.yaml`
for every project, `.open-maestro/capabilities.yaml` for one project (the project
file wins, and `OPEN_MAESTRO_CAPABILITIES` names one more file read before both).
Each entry is merged field by field over the packaged
`src/open_maestro/config/default_capabilities.yaml`, so name only what you change:

```yaml
# ~/.open-maestro/capabilities.yaml
models:
  claude-haiku:
    capabilities:
      relative_cost: 1.5   # the router's first sort key: lower is tried first
      cost_level: low      # floors and ceilings for --cost-preference
```

No other model file is read. An older release documented a separate per-user
model alias file; it never took effect, and Maestro now names it in a start-up
warning (console log and REPL stderr) if it still exists.

Do **not** set `OPEN_MAESTRO_RUNTIME` if you want the arbitrator to be able to
pick Claude when Kimi is not the best fit. Only pin the runtime when you need
to force a specific backend:

```bash
# Pin to Kimi (no cross-vendor escalation)
export OPEN_MAESTRO_RUNTIME=kimi-cli
maestro --interactive

# Let Maestro choose per turn (can escalate to Claude)
maestro --interactive
```

### Runtime flags that affect model selection

- `--fast` or `--cost-preference low` — prefer cheap/fast models.
- `--reasoning` — bump the required reasoning depth, which tends to select Kimi K3
  or Claude Opus.
- `--cost-preference high` — restrict to frontier models (Claude Opus, Kimi K3,
  GPT-4o/o3-mini).
- `--prefer-local` — only consider local/self-hosted models (Ollama, vLLM, etc.).

To preview what Maestro will pick for a task without invoking it:

```bash
maestro --show-plan "refactor the parser"
```

The output shows the selected runtime and resolved model.

## Live activity monitor

Maestro 1.3.0 added a lightweight live monitor (`--monitor`) that shows the
current agent, runtime, model, task, context usage, and recent events while a
prompt is executing. v1.4.0 added chain progress when `--chain` is used.

Use it in one-shot mode:

```bash
maestro --monitor "analyze this codebase"
```

Or in interactive mode:

```bash
maestro --monitor --interactive
```

The monitor renders a Rich panel that updates in real time and disappears once
the turn completes. It is useful for watching which agent/runtime Maestro chose,
what tool is currently running, and whether context pressure is rising.

## Multi-agent chains

v1.4.0 can decompose a single request into a chain of specialist agents. The
planner is LLM-driven with fallback to predefined patterns:

- `implement` / `build` / `create` → research → engineer → QA
- `fix` / `debug` → research → engineer → QA
- `analyze` / `evaluate` / `report` → research → documentation

Use `--chain` in one-shot mode:

```bash
maestro --chain "implement a CSV parser for the import flow"
```

Or toggle it in interactive mode:

```bash
maestro --interactive
> /chain
Multi-agent chain mode: on.
> implement a CSV parser for the import flow
```

Each step picks the cheapest capable model independently, and the final response
is grouped by agent. Chains are capped at 5 steps.

### Swarm fan-out (parallel workers)

Inside chain mode, a task that names **3+ independent writable targets**
(distinct files to update, repos to audit, epics to assess) fans out into a
parallel **swarm** — one worker per target, each on its own cheapest-capable
model. Swarm is on by default; `--no-swarm` disables it.

Swarm is deliberately **not** used for single-deliverable requests. When the
decomposition collapses to a single output file — the task names one explicit
output (e.g. "write the output to `docs/register.csv`") and no other distinct
target, or only one worker would actually write a file — Maestro declines the
swarm and routes the request to a single agent. This avoids both the token
cost of fan-out (each worker re-ingesting the same sources) and the risk of a
read-only-seeded worker silently failing to write its slice.

If a swarm does run and a worker that owns an output artifact cannot write it,
the worker is marked **FAILED** (not silently skipped), and the run summary
reconciles produced-vs-planned artifacts so a partial run never looks
complete.

### Recommended: single-deliverable invocation

For a one-file task — "produce exactly this one document/CSV/report" — skip
chain and swarm entirely and point a single agent at it:

```bash
maestro --no-chain --no-swarm --agent documentation \
  "Create docs/design-register.csv in the style of <template>; \
   it is one file — do not split it."
```

This is the most efficient pattern for single-file work: one agent, one model,
one writable target. Expect roughly a 60–80% token/cost reduction versus
letting a single-file ask fan out, and it avoids the read-only write-failure
trap entirely. In interactive mode the equivalent is toggling `/chain` and
`/swarm` off before the request.

## Additional integrations

### kuzu-memory

For persistent project memory:

```bash
pip install kuzu-memory==1.12.11
```

> **Pinned version: `kuzu-memory==1.12.11`.** Maestro shells out to the
> `kuzu-memory` CLI (see `src/open_maestro/memory/kuzu_client.py`); it is not a
> declared Python dependency. Pin to 1.12.11 to avoid a `store`/`--project-root`
> regression in later releases (upstream issue bobmatnyc/kuzu-memory#56). If
> installed via pipx (`pipx install kuzu-memory==1.12.11`), it will not
> auto-upgrade unless `pipx upgrade[-all]` is run.

Then run Maestro with `--memory`:

```bash
maestro --memory --interactive
```

### mcp-vector-search

For semantic code search:

```bash
pip install mcp-vector-search
```

Then run Maestro with `--search`:

```bash
maestro --search --interactive
```

Each project indexes itself on first use (the documentation agent checks
`get_project_status` and calls `index_project`). If code search later returns
nothing useful for *code* — only docs — the likely cause is a gitignored code
snapshot: the indexer honors `.gitignore` and silently skips it. Re-include it
via `force_include_paths` in `.mcp-vector-search/config.json`:

```json
{"force_include_paths": ["M3CodeRepo/"]}
```

then re-run `mcp-vector-search index` in the project.

### MCP servers

**Maestro's milestone tools (v3.2.0+):** the server needs the `[mcp]` extra (`pip install 'open-maestro[mcp]'`); then run once per project —

```bash
maestro --mcp-init
```

This merges a `maestro` stdio server entry (`maestro --mcp-serve`) into the
project's `.mcp.json`, which both Claude Code and Kimi read at the project
root. Agent seats can then read and edit milestone state through tools
(project state, blocker list/add/resolve, milestone status) instead of
hand-editing `milestones.yaml`. The merge preserves servers already
configured, so a file that already contains `mcp-vector-search` keeps it.
Note that each interface still requires trusting the project folder before
project-level servers load (in Kimi: run `kimi` there and choose "Trust this
folder").

Other servers are configured manually — create `~/.open-maestro/mcp.json` or `./.open-maestro/mcp.json`:

```json
{
  "mcpServers": {
    "memory": {
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-memory"]
    }
  }
}
```

To expose semantic search to agent seats, register the installed server
there — use the absolute path; a bare `mcp-vector-search` command fails when
the venv is not on PATH, and the project-level `.mcp.json` that
`mcp-vector-search init` generates triggers per-folder trust prompts:

```json
{
  "mcpServers": {
    "mcp-vector-search": {
      "command": "/abs/path/to/venv/bin/mcp-vector-search-mcp"
    }
  }
}
```

Runtime support: **claude-cli** and **openai-sdk** seats receive this config
(`--mcp-config` / stdio). **kimi-cli seats never do** — Kimi Code reads only
its own settings; kimi users must add the same server block to
`~/.kimi-code/mcp.json` and restart the CLI.

## Milestone dashboards

Maestro tracks project milestones and exposes a client-facing dashboard.
The primary publishing path is **merven.ai** via Supabase (Lovable Cloud),
`maestro --publish-dashboard supabase` (v1.14.0+); local export, local serve,
a self-hosted receiver, and a legacy Merven integration also exist. Dashboard
setup and updating live in separate guides so this one stays focused on
workstation installation:

**→ See [Dashboard Setup & Updating](DASHBOARD.md)** — export, serve, publish
**→ See [Dashboard Infrastructure Setup](dashboard-infra-setup.md)** — one-time merven.ai/Supabase setup

### Keeping `.open-maestro/` out of version control

Maestro keeps run records, prompts, results and the milestone plan under
`<project>/.open-maestro/`. When it creates that directory (first
`maestro --discover-milestones`, first REPL start, or the console's Initialize
button) it also writes `.open-maestro/.gitignore`:

```
*
```

The directory ignores everything in it, including that `.gitignore` itself (git
still honours it), so `git add -A` never picks up run records, `git status`
shows nothing under `.open-maestro/`, and your project's own `.gitignore` is
never modified. Maestro creates the file only when it is absent and never overwrites an edited
one.

Teams that **want** to commit the plan (to share milestone progress through the
repository) delete that file, or add `!` exceptions to it (they work alongside
`*`):

```
*
!milestones.yaml
!playbook.yaml
```

Add `!.gitignore` as well if the team should share the ignore file itself.

Do not commit `runs/`, `sessions/`, `run.lock` or `prompt_*.yaml`: they hold
prompts and model output, and a cloned repository can carry crafted state that
Maestro would trust (scan findings S-05, L-01, L-04).

## Recommended starting workflow

For new teams, start with research and analysis tasks:

```bash
# From inside a project directory
maestro --interactive

# Then type:
# "analyze this codebase and tell me the major building blocks"
```

Add `--reasoning` for architectural questions and `--fast` for quick summaries.

Use `--show-plan` to inspect what Maestro will do before spending tokens:

```bash
maestro --show-plan "refactor the budget import parser"
```

## Updating the team

When you release a new wheel:

```bash
maestro --version          # note old version
./install-ubuntu.sh /path/to/open_maestro-1.13.0-py3-none-any.whl
maestro --version          # confirm new version
```

User-level config, sources, and memory in `~/.open-maestro/` are preserved.

### Upgrading to v1.13.0

v1.13.0 is backward-compatible with v1.3.0+ milestone files. Since v1.10.3 the
additions are: multi-line prompt input (Ctrl+J / Alt+Enter), a streamlined
playbook (duplicate plan-003 removed, artifact lines auto-appended), a security
scan gate at the end of implementation (v1.12.0), and an automatic code-critic
review pass after implementation turns (v1.13.0). After upgrading the wheel, run
`maestro --version` to confirm `1.13.0`.

### Upgrading from v1.2.x or earlier (schema migration)

v1.3.0+ uses a new milestone schema: **epics contain milestones**. Old
`.open-maestro/milestones.yaml` files created by v1.0/v1.1/v1.2 will be rejected
with a clear error. To migrate each project:

```bash
cd ~/projects/YourProject
rm .open-maestro/milestones.yaml
maestro --sync-milestones   # pull epics from Merven and create standard milestones
```

If the project is not linked to Merven, delete the old file and Maestro will
create a fresh single-epic plan on next access.

### Force reinstallation

If the existing install is broken, the wheel filename changed, or you want to
wipe dependencies and start clean, you have two options.

**In-place upgrade (recommended):**

Running the install script again will replace the venv contents while keeping
your config, sources, and memory:

```bash
./install-ubuntu.sh /path/to/open_maestro-1.13.0-py3-none-any.whl
```

Use the same feature flags you used the first time (e.g. `OPENAI=1`) so the
venv gets the optional SDK dependencies again.

**Nuclear option:**

Delete only the `venv` directory and rerun the install script. Everything else
in `~/.open-maestro/` — user config, agent sources, memory databases, and logs
— is preserved:

```bash
rm -rf ~/.open-maestro/venv
./install-ubuntu.sh /path/to/open_maestro-1.13.0-py3-none-any.whl
```

## Troubleshooting

### `Error: No available runtime can satisfy the task profile`

Maestro cannot find a backend that matches your request. Common causes:

- No backend CLI or SDK is installed. Run `maestro --list-runtimes` to see what
  is available.
- You used `--prefer-local` but no local model is reachable. Ensure Ollama is
  running (`curl http://localhost:11434/api/tags`) and the model is pulled.
- You used `--prefer-local` for a deep-reasoning / architectural task but did not
  pull `deepseek-coder-v2`. Either pull it (`ollama pull deepseek-coder-v2`) or
  allow Maestro to escalate to a frontier model.
- You asked for the `openai-sdk` runtime (directly or via `--prefer-local`) but
  the `openai` Python package is missing. Install it:

  ```bash
  ~/.open-maestro/venv/bin/pip install openai
  ```

### `--prefer-local` still picks a cloud model

`--prefer-local` only considers models whose `provider` is `ollama` or `local`
in the capability registry. If you pulled a model that is not in the default
registry, add it to `~/.open-maestro/capabilities.yaml` or
`.open-maestro/capabilities.yaml`:

```yaml
models:
  my-local-model:
    name: "My Local Model"
    provider: ollama
    aliases: [local]
    identifiers:
      openai-sdk: my-model-name:latest
    capabilities:
      tier: fast
      tool_use: true
      vision: false
      reasoning: light
      coding_strength: medium
      max_context_tokens: 128000
      max_output_tokens: 8192
      latency_hint: medium
      cost_level: low
      relative_cost: 0.05
```

### `Another Maestro run is active in this project (pid N, ...)`

Only one turn runs per project at a time, across the REPL, the web console and
one-shot `maestro "<prompt>"` (MAE-116). The running turn holds
`.open-maestro/run.lock` (`{pid, surface, run_id, started}`); the REPL skips the
turn and a one-shot run exits with code 2. Wait for the other run to finish. A
lock left by a crashed process (dead pid) or an unreadable lock file is
reclaimed automatically; if the pid was reused by an unrelated live process,
remove `.open-maestro/run.lock` by hand.

## Known limitations

- CLI runtimes (`kimi-cli`, `claude-cli`) cannot intercept individual tool calls.
  Tool restrictions are enforced via system-prompt guardrails.
- `kimi-cli` ignores `--max-turns` and does not support `--allowed-tools` / `--blocked-tools` natively.
- Streaming output and progress indicators are functional but minimal.
- Vision support depends on the chosen model and runtime.
- The legacy Merven receiver endpoint is implemented in the Merven core on
  `staging.merven.ai`; Maestro ships the publishing client only. The
  recommended Supabase/Lovable publishing path is self-contained in Maestro.

## Aggregating docs across multiple projects

Open Maestro generates docs **in-place** inside each project's working tree
(`<project>/docs`, plus a `PRD/` or `Requirements/` tree). That is fine for a
single project, but when you run a **portfolio or engagement of several
projects in parallel**, you usually want to read, cross-reference, and hand off
all of their docs as one coherent whole. This section describes the pattern we
built for the **M3 RFP** engagement.

### The pattern ("Option A"): one aggregation repo that mirrors each project

Rather than one docs repo per project, maintain **one private aggregation repo**
that **mirrors** each project's generated docs into a per-project folder. Docs
are still authored in-place in each source project tree; a sync step copies them
into the aggregation repo, which is then committed and published.

**When one aggregation repo wins:**

- A single engagement with shared conventions (e.g. one decision-register CSV
  schema, one diagram standard).
- Cross-project references (shared decisions, a combined glossary).
- A single client handoff — the whole engagement reads as one repo.

**When to prefer separate repos instead:**

- Per-project access boundaries (different clients/teams must not see each
  other's docs).
- Independent publishing cadences or release processes per project.

The concrete worked example below is
`/Users/jj/projects/M3RFP/m3rfp-docs`, published to the private GitHub repo
**`mervenai/m3rfp-docs`**, aggregating three projects: **ActivityMonitor**,
**IntelInvoiceCoding**, and **PMS2DR**.

### Repo structure

```
aggregation-repo/
  README.md
  _shared/            # glossary, cross-project-decisions, decision-register-index,
                      # conventions/ — authored DIRECTLY here, no upstream source
  <project-a>/        # mirror of project-a's docs + PRD — do NOT edit here
  <project-b>/        # mirror of project-b's docs + PRD — do NOT edit here
  ...
  scripts/            # sync-docs.sh, publish.sh, watch-and-publish.sh,
                      # install-watcher.sh, uninstall-watcher.sh, launchd plist
```

For the M3 RFP example the mirror folders are `activity-monitor/`,
`intel-invoice-coding/`, and `pms-to-daily-report/`, each mirrored from the
matching source tree (`ActivityMonitor/`, `IntelInvoiceCoding/`, `PMS2DR/`).

### Sync and publish

`scripts/sync-docs.sh` is an idempotent mirror. For each project it runs
`rsync -a --delete` from the source `<project>/docs` and `PRD`|`Requirements`
trees into the matching per-project folder in the aggregation repo, so removals
in the source propagate (a true mirror). It **excludes tooling state and cruft**
— `.open-maestro/`, `.claude-mpm/`, `.claude/`, `.git/`, `dashboard.html`,
`.DS_Store`, `*.bak*`, `node_modules/`, `__pycache__/` (and the equivalents for
other memory/search tooling) — even when those appear nested inside a `docs/`
tree. It only **reads** the source trees and **never touches `_shared/`**.

`scripts/publish.sh [msg]` collapses the whole flow into one re-runnable
command: it runs the sync, `git add -A`, commits **only if something changed**
(a clean no-op with exit 0 when nothing did — no empty commits), then
`git push` to the current branch's upstream.

```bash
cd /Users/jj/projects/M3RFP/m3rfp-docs && ./scripts/publish.sh
# or with a custom message:
./scripts/publish.sh "chore(sync): post-blueprint-v3.8"
```

The manual one-liner equivalent:

```bash
./scripts/sync-docs.sh && git add -A \
  && git commit -m "chore(sync): refresh mirrored project docs" && git push
```

### Git setup

The aggregation repo is its **own private git repo** with an `origin` remote and
a `main` branch. Create and wire it up in one step:

```bash
cd /Users/jj/projects/M3RFP/m3rfp-docs
gh repo create mervenai/m3rfp-docs --private --source . --remote origin --push
```

Commit-directly-to-`main` is the **intended flow** for this mirror repo — it is
not a PR-based codebase. `publish.sh` pushes straight to `main`.

### The watcher (tool-agnostic auto-publish)

So edits land in the mirror without anyone remembering to run `publish.sh`, a
file watcher runs the publish flow automatically on change. It is
**tool-agnostic**: it watches **only the mapped SOURCE doc dirs**
(`<project>/docs`, `<project>/PRD`, `PMS2DR/Requirements`) — **not** the project
roots, which would fire constantly on `.open-maestro/` and other tooling churn.
Because it watches the source doc dirs, it catches edits from **any** tool
(Open Maestro, claude-mpm, kimi, or a plain text editor) equally.

- **Dependency:** `fswatch` (`brew install fswatch`). Install the watcher with
  `./scripts/install-watcher.sh` (it checks for `fswatch` and installs it via
  Homebrew if missing); remove it with `./scripts/uninstall-watcher.sh`.
- **Debounce:** change bursts are collapsed via `fswatch -o --latency <N>`
  (default **10s**, overridable with the `WATCH_LATENCY` env var). Because
  `publish.sh` is idempotent, extra triggers are harmless, and a single-writer
  read loop guarantees two publishes never overlap.
- **launchd LaunchAgent:** installed as label **`com.merven.m3rfp-docs-watch`**
  with `RunAtLoad` + `KeepAlive` (runs at login, restarts if it dies). Logs go
  to `~/Library/Logs/m3rfp-docs-watch.log` (and `...-watch.err.log`). The plist
  sets a Homebrew-first `PATH` so `fswatch`/`git` resolve under launchd.

> **SSH-under-launchd caveat (important).** launchd agents often lack
> `SSH_AUTH_SOCK`, so a `git push` over SSH can fail even though the local commit
> succeeds. The watcher does **not** crash on this — it logs a clear, actionable
> message and keeps running. Fix it with a keychain-backed key: set
> `UseKeychain yes` / `AddKeysToKeychain yes` for `github.com` in `~/.ssh/config`
> and run `ssh-add --apple-use-keychain`, then run `./scripts/publish.sh` once in
> a terminal to push any backlog.

This watcher implementation is macOS-specific (`fswatch` + launchd), but the
pattern generalizes — on Linux you would use `inotifywait`/`inotify` plus a
`systemd` user service for the same debounce-and-publish loop.

### Editing rules

- Edit project docs in the **SOURCE project trees** (where Open Maestro and you
  write them).
- Edit `_shared/` **directly** in the aggregation repo.
- **NEVER** edit the mirrored `<project>/…` folders in the aggregation repo —
  the next `rsync --delete` will clobber them.

## Getting help

- `maestro --help`
- `maestro --list-runtimes`
- Inspect logs in `~/.open-maestro/logs/` (if configured)
