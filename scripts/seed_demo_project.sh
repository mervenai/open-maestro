#!/usr/bin/env bash
# seed_demo_project.sh: create the live sample project for the console demo (MAE-238).
#
# Usage:
#   scripts/seed_demo_project.sh <path>
#   MAESTRO=/path/to/.venv/bin/maestro scripts/seed_demo_project.sh ~/dev/demo/acme-claims
#
# What it does (about 2-4 minutes, about $0.15 on claude-cli / Claude Haiku 4.5):
#   1. Refuses if <path> exists and is not empty; otherwise creates it.
#   2. Writes the "Acme Claims Portal" brief (requirements/brief.md, adapted from the
#      `maestro --ui --demo` fixture), then `git init` and one initial commit, so the
#      e2 artifact diff has a baseline.
#   3. Runs `maestro --discover-milestones` (the plan the console expects, playbook §2).
#   4. Starts a pinned console in the background (`--runtime claude-cli --model
#      claude-haiku`, the qa-003 flags). Starting it registers the project in
#      ~/.open-maestro/projects.yaml, so it appears under Projects.
#   5. Drives the console API with curl, as the browser would: Launch intake-001
#      (chain off: research hands off to a writer), Mark complete "Intake &
#      Discovery", then sets "Execution Planning" to in progress. plan-001 is left for
#      the live demo (rehearsal 2 restructure). Any Inbox question is answered with
#      its default.
#   6. Stops the console, checks that every run record stayed on the pin and only
#      Haiku was seen, and prints the spend (from the run records) and the command to
#      open the console on the project.
#
# The project ends at: Intake complete, Execution Planning in progress, with one real
# run record, prompt history and docs/intake/synthesis-*.md on disk, and no
# docs/execution-plan*.md (the live demo's plan-001 writes it).
#
# Environment:
#   MAESTRO          maestro command (default: `maestro` on PATH; may be "uv run maestro")
#   SEED_RUNTIME     runtime pin (default claude-cli)
#   SEED_MODEL       model pin (default claude-haiku)
#   SEED_MAX_COST    abort after a run if the recorded spend exceeds this (default 3.00)
#   SEED_RUN_TIMEOUT seconds to wait for one run (default 1200)
#
# Exit codes: 0 seeded; 2 usage or refused path; 3 console did not start;
# 4 a run failed or timed out; 5 a milestone could not be marked; 6 pin or cost check failed.
set -euo pipefail

usage() {
  sed -n '2,6p' "$0" | sed 's/^# \{0,1\}//' >&2
  exit 2
}

[[ $# -eq 1 && -n "$1" && "$1" != -* ]] || usage
TARGET="$1"

read -r -a MAESTRO_CMD <<<"${MAESTRO:-maestro}"
RUNTIME="${SEED_RUNTIME:-claude-cli}"
MODEL="${SEED_MODEL:-claude-haiku}"
MAX_COST="${SEED_MAX_COST:-3.00}"
RUN_TIMEOUT="${SEED_RUN_TIMEOUT:-1200}"

die() {
  local code="$1"
  shift
  echo "seed: error: $*" >&2
  exit "$code"
}
say() { echo "seed: $*"; }

# --- 1. refuse a non-empty path --------------------------------------------------
if [[ -e "$TARGET" ]]; then
  [[ -d "$TARGET" ]] || die 2 "$TARGET exists and is not a directory"
  if [[ -n "$(ls -A "$TARGET" 2>/dev/null)" ]]; then
    die 2 "$TARGET exists and is not empty; delete it or pick another path"
  fi
fi

command -v "${MAESTRO_CMD[0]}" >/dev/null 2>&1 || die 2 "maestro not found (${MAESTRO_CMD[*]}); set MAESTRO"
for tool in git curl python3; do
  command -v "$tool" >/dev/null 2>&1 || die 2 "$tool is required"
done

mkdir -p "$TARGET"
TARGET="$(cd "$TARGET" && pwd -P)"
say "project: $TARGET"
say "maestro: $("${MAESTRO_CMD[@]}" --version 2>&1 | head -1)"

# --- 2. brief + git baseline ------------------------------------------------------
mkdir -p "$TARGET/requirements"
cat >"$TARGET/requirements/brief.md" <<'EOF'
# Acme Claims Portal: claims intake modernisation (fictional client brief)

Acme Insurance (a made-up client) wants its first notice of loss (FNOL) web form
replaced by a claims intake portal built on the existing `acme-claims-api` (.NET).

## Must have
- FR-1: a policyholder submits a claim: policy number, loss date, loss type, contact, description.
- FR-2: a policyholder uploads supporting documents; uploads are virus scanned before use.
- FR-3: a policyholder looks up the status of a submitted claim.
- FR-4: duplicate submissions (double clicks, retries) never create duplicate claims.

## Out of scope for v1
- Adjuster assignment, payments and the mobile app.

## Constraints
- Reuse `acme-claims-api` where possible; policyholder sign-in uses the existing JWT.
- Loss types for v1: auto, property, liability.
- Staging database access is pending (risk: blocks build planning).
- Every name and number here is invented.
EOF

cat >"$TARGET/README.md" <<'EOF'
# Acme Claims Portal (live demo sample)

A fictional engagement seeded by `scripts/seed_demo_project.sh` for the operator
console live demo. The brief is in `requirements/brief.md`.
EOF

git_identity=()
if [[ -z "$(git -C "$TARGET" config user.email 2>/dev/null || true)" ]]; then
  git_identity=(-c user.name="Maestro demo seed" -c user.email="demo-seed@example.invalid")
fi
git -C "$TARGET" init -q
git -C "$TARGET" add requirements/brief.md README.md
git -C "$TARGET" "${git_identity[@]+"${git_identity[@]}"}" commit -q -m "chore: Acme Claims Portal brief (demo seed)"
say "git baseline: $(git -C "$TARGET" rev-parse --short HEAD)"

# --- 3. milestone plan ------------------------------------------------------------
(cd "$TARGET" && "${MAESTRO_CMD[@]}" --discover-milestones >/dev/null)
[[ -f "$TARGET/.open-maestro/milestones.yaml" ]] || die 2 "--discover-milestones wrote no plan"
say "plan: .open-maestro/milestones.yaml"

# --- 4. pinned console ------------------------------------------------------------
WORK="$(mktemp -d "${TMPDIR:-/tmp}/maestro-seed.XXXXXX")"
LOG="$WORK/console.log"
JAR="$WORK/cookies"
CONSOLE_PID=""

stop_console() {
  if [[ -n "$CONSOLE_PID" ]] && kill -0 "$CONSOLE_PID" 2>/dev/null; then
    kill -TERM "$CONSOLE_PID" 2>/dev/null || true
    for _ in $(seq 1 50); do
      kill -0 "$CONSOLE_PID" 2>/dev/null || break
      sleep 0.2
    done
    kill -KILL "$CONSOLE_PID" 2>/dev/null || true
  fi
  CONSOLE_PID=""
}
# The secret header file, the cookie jar and the last response body (the token
# exchange returns the secret) are credential-shaped: remove them on any exit.
# The console log stays for the messages that point to it (critique L-7).
on_exit() {
  stop_console
  rm -f "$WORK/session.hdr" "$JAR" "$WORK/body"
}
trap on_exit EXIT
trap 'exit 130' INT TERM

(
  cd "$TARGET"
  exec "${MAESTRO_CMD[@]}" --ui --no-browser --ui-port 0 \
    --runtime "$RUNTIME" --model "$MODEL" \
    --no-memory --no-llm-route --skip-sync
) >"$LOG" 2>&1 &
CONSOLE_PID=$!

URL=""
for _ in $(seq 1 120); do
  URL="$(sed -nE 's/.*Maestro console: (http:\/\/[^ ]+).*/\1/p' "$LOG" | head -1)"
  [[ -n "$URL" ]] && break
  kill -0 "$CONSOLE_PID" 2>/dev/null || break
  sleep 0.5
done
[[ -n "$URL" ]] || { cat "$LOG" >&2; die 3 "console did not print its URL (log: $LOG)"; }
BASE="${URL%%/#t=*}"
TOKEN="${URL##*#t=}"
say "console: $BASE (pid $CONSOLE_PID, log $LOG)"

api() { # api METHOD PATH [JSON-BODY] -> body on stdout, HTTP status in $WORK/status
  local method="$1" path="$2" body="${3:-}"
  local args=(-sS -b "$JAR" -c "$JAR" -X "$method" -o "$WORK/body" -w '%{http_code}')
  # MAE-179: the secret header comes from a 0600 file, never argv (visible in ps).
  [[ -f "$WORK/session.hdr" ]] && args+=(-H @"$WORK/session.hdr")
  [[ -n "$body" ]] && args+=(-H 'Content-Type: application/json' --data "$body")
  curl "${args[@]}" "$BASE$path" >"$WORK/status"
  cat "$WORK/body"
}
status() { cat "$WORK/status"; }
jget() { python3 -c 'import json,sys
d=json.load(sys.stdin)
for k in sys.argv[1].split("."):
    d = d.get(k) if isinstance(d, dict) else None
print("" if d is None else (json.dumps(d) if isinstance(d,(dict,list)) else d))' "$1"; }

SESSION_SECRET="$(api POST /api/auth "{\"token\":\"$TOKEN\"}" | jget session_secret)"
[[ "$(status)" == "200" && -n "$SESSION_SECRET" ]] || die 3 "token exchange failed (HTTP $(status))"
(umask 077 && printf 'X-Maestro-Session: %s\n' "$SESSION_SECRET" >"$WORK/session.hdr")
api GET /api/project >/dev/null
[[ "$(status)" == "200" ]] || die 3 "GET /api/project failed (HTTP $(status))"

# --- 5. runs and milestones -------------------------------------------------------
recorded_spend() {
  api GET "/api/runs?limit=200" | python3 -c 'import json,sys
print(round(sum((r.get("cost") or 0) for r in json.load(sys.stdin)["runs"]), 4))'
}

answer_pending() { # answers each pending Inbox question with its default (null = Esc)
  local pending
  pending="$(api GET /api/interactions)"
  python3 -c 'import json,sys
for p in json.loads(sys.argv[1]).get("pending", []):
    print(p["id"] + "\t" + json.dumps({"value": p.get("default")}) + "\t" + p.get("message","")[:120].replace("\n"," "))' "$pending" |
    while IFS=$'\t' read -r iid ibody imsg; do
      [[ -n "$iid" ]] || continue
      say "  inbox: answering with the default: $imsg"
      api POST "/api/interactions/$iid" "$ibody" >/dev/null || true
    done
}

launch() { # launch PROMPT_ID CHAIN(true|false|null)
  local prompt="$1" chain="$2" run_id state started elapsed
  local body
  body="$(api POST /api/runs "{\"prompt_id\":\"$prompt\",\"chain\":$chain}")"
  [[ "$(status)" == "202" ]] || die 4 "launch $prompt refused (HTTP $(status)): $body"
  run_id="$(jget run_id <<<"$body")"
  say "launch $prompt -> run $run_id (chain: $chain)"
  started=$SECONDS
  while :; do
    sleep 5
    elapsed=$((SECONDS - started))
    state="$(api GET "/api/runs/$run_id" | jget status)"
    case "$state" in
      completed) break ;;
      failed | cancelled) die 4 "$prompt run $run_id ended $state; see GET /api/runs/$run_id or $LOG" ;;
      *) answer_pending ;; # running / awaiting_input: answer any Inbox question
    esac
    ((elapsed % 30 < 5)) && say "  $prompt: $state, ${elapsed}s"
    ((elapsed < RUN_TIMEOUT)) || die 4 "$prompt run $run_id still $state after ${RUN_TIMEOUT}s"
  done
  local rec
  rec="$(api GET "/api/runs/$run_id")"
  python3 -c 'import json,sys
r=json.loads(sys.argv[1])
cost = "n/a" if r.get("cost") is None else "$%.4f" % r["cost"]
print("seed:   %s completed: %s/%s, cost %s, models %s%s" % (r.get("prompt_id"), r.get("runtime"), r.get("model"),
      cost, ",".join(r.get("models_seen") or []), "  (usage partial)" if r.get("usage_partial") else ""))
for n in r.get("notices") or []: print("seed:   notice: " + n)' "$rec"
  local spent
  spent="$(recorded_spend)"
  python3 -c 'import sys; sys.exit(0 if float(sys.argv[1]) <= float(sys.argv[2]) else 1)' "$spent" "$MAX_COST" ||
    die 6 "recorded spend \$$spent is over SEED_MAX_COST \$$MAX_COST; stopping"
}

set_status() { # set_status MILESTONE_ID STATUS
  local body
  body="$(api PATCH "/api/milestones/default/$1" "{\"status\":\"$2\"}")"
  [[ "$(status)" == "200" ]] || die 5 "could not set $1 to $2 (HTTP $(status)): $body"
  say "milestone $1 -> $2 ($(jget summary.completed_weight <<<"$body") of $(jget summary.total_weight <<<"$body") weight done)"
}

# Chain off: the read-only research agent analyses, then hands off to a writer that
# saves the doc (playbook §9.2 step 5, the known-good path, and the cheapest one).
# The seed stops at Intake complete: the live demo runs plan-001 and marks Execution
# Planning complete itself (rehearsal 2 restructure, build plan §3.0 e1.3).
launch intake-001 false
set_status intake-discovery completed
set_status execution-planning in_progress

# --- 6. checks and summary --------------------------------------------------------
RUNS_JSON="$(api GET "/api/runs?limit=200")"
SUMMARY="$(python3 -c 'import json,sys
runs=json.loads(sys.argv[1])["runs"]; rt, md = sys.argv[2], sys.argv[3]
bad=[]; total=0.0
for r in runs:
    total += r.get("cost") or 0
    if r.get("runtime") != rt or r.get("model") != md: bad.append("%s pin %s/%s" % (r["id"], r.get("runtime"), r.get("model")))
    for s in r.get("steps") or []:
        if s.get("runtime") not in (None, rt): bad.append("%s step runtime %s" % (r["id"], s.get("runtime")))
    for m in r.get("models_seen") or []:
        if "haiku" not in m: bad.append("%s model %s" % (r["id"], m))
    if r.get("runtime_mismatch") or r.get("mixed_runtimes"): bad.append("%s runtime mismatch" % r["id"])
print("runs=%d total=%.4f" % (len(runs), total))
for b in bad: print("BAD " + b)' "$RUNS_JSON" "$RUNTIME" "$MODEL")"
stop_console

ls "$TARGET"/docs/intake/synthesis-*.md >/dev/null 2>&1 || die 6 "no docs/intake/synthesis-*.md"
if ls "$TARGET"/docs/execution-plan*.md >/dev/null 2>&1; then
  die 6 "docs/execution-plan*.md already exists; the live demo's plan-001 must write it"
fi

echo
say "done. $(head -1 <<<"$SUMMARY" | tr '=' ' ')"
if grep -q '^BAD ' <<<"$SUMMARY"; then
  grep '^BAD ' <<<"$SUMMARY" >&2
  die 6 "a run left the pin ($RUNTIME/$MODEL) or saw a non-Haiku model"
fi
say "spend (run records): \$$(sed -nE 's/.*total=([0-9.]+).*/\1/p' <<<"$SUMMARY")"
say "artifacts: $(cd "$TARGET" && printf '%s ' docs/intake/synthesis-*.md)"
if grep -qF "$TARGET" "$HOME/.open-maestro/projects.yaml" 2>/dev/null; then
  say "registered in ~/.open-maestro/projects.yaml (Projects picker)"
else
  say "not found in ~/.open-maestro/projects.yaml: open the console once in $TARGET to register it"
fi
say "state: Intake complete, Execution Planning in progress (plan-001 is the live run)"
echo
echo "Open the console on it:"
echo "  cd $TARGET && ${MAESTRO_CMD[*]} --ui --runtime $RUNTIME --model $MODEL --no-memory --no-llm-route --skip-sync"
