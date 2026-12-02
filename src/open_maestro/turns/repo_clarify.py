"""Repo-location clarification for analysis turns (MAE-111; moved from ``interactive``).

When an analysis task's target repository is ambiguous, ask which one to
analyze (current directory, a path in the prompt, a remote to clone, or repos
from a GitHub org) and append "[Clarified repo location: ...]" to the prompt.
The heuristics are pure; the dialogue goes through ``OperatorIO`` primitives
(keys ``repo.clarify*``), so the terminal and the web console share it. Esc at
any step skips the clarification and the turn continues with the prompt as typed.
"""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import subprocess
from collections.abc import Awaitable, Callable
from pathlib import Path

from open_maestro.memory import MemoryClient
from open_maestro.orchestrator.critic import CODE_EXTENSIONS
from open_maestro.turns.io import (
    REPO_CLARIFY,
    REPO_CLARIFY_CLONE_PATH,
    REPO_CLARIFY_ORG,
    REPO_CLARIFY_ORG_DIR,
    REPO_CLARIFY_ORG_REPOS,
    REPO_CLARIFY_PATH,
    REPO_CLARIFY_URL,
    Choice,
    OperatorIO,
    esc_as_none,
)

# Recorded on a console/headless turn when the repository question is answered
# without asking (MAE-212 F-1), so the run record shows the choice.
AUTO_ANSWER_NOTICE = "repository question auto-answered: using project root"

# Strong action verbs that signal a request to perform repo analysis.
_REPO_ANALYSIS_ACTIONS = {
    "analyze",
    "analyse",
    "review",
    "examine",
    "inspect",
    "audit",
    "explore",
    "study",
    "look at",
    "check out",
}

# Word-boundary matchers for the action verbs, so noun usages ("adversarial
# review") and derived words ("reviewer") don't trip the verb match.
_REPO_ANALYSIS_ACTION_RES = tuple(
    re.compile(r"\b" + re.escape(kw) + r"\b") for kw in _REPO_ANALYSIS_ACTIONS
)

# Weak context keywords: mentioning these alone is not enough to trigger repo
# clarification; they need to appear with an action verb or explicit path/URL.
_REPO_ANALYSIS_CONTEXT = {
    "codebase",
    "code base",
    "repo",
    "repository",
    "project",
    "folder",
    "directory",
}

# Phrases that indicate project-management follow-ups rather than repo analysis.
_PROJECT_MANAGEMENT_PHRASES = {
    "milestone",
    "milestones",
    "epic",
    "epics",
    "backlog",
    "sprint",
    "sprints",
}

_PATH_RE = re.compile(r"(?:\s|^)((?:~|\.\.?)?/[a-zA-Z0-9_./-]+)(?:\s|$)")

# Remote repository URLs (http, https, git, ssh).
_URL_RE = re.compile(
    r"(?:\s|^)(?:https?://|git@|git://)[^\s]+(?:\.git)?(?:\s|$)",
    re.IGNORECASE,
)


# Host substrings identifying well-known git forges.
_GIT_FORGE_HOST_PARTS = (
    "github",
    "gitlab",
    "bitbucket",
    "codeberg",
    "gitea",
    "dev.azure.com",
    "visualstudio.com",
)


def _looks_like_git_remote(url: str) -> bool:
    """Return True when *url* looks like a remote git repository.

    A URL qualifies when it (a) ends with ".git" (case-insensitive), (b) its
    host matches a known git forge (GitHub, GitLab, Bitbucket, Codeberg,
    Gitea, Azure DevOps, Visual Studio), or (c) it is an scp-style
    "git@host:path" URL.  Plain document/issue links (e.g. Linear, Google
    Docs) are not git remotes and never qualify.  Never raises.
    """
    try:
        raw = url.strip()
        if not raw:
            return False
        lowered = raw.lower()
        # scp-style git@host:path
        if raw.startswith("git@"):
            return True
        # .git suffix
        if lowered.endswith(".git"):
            return True
        from urllib.parse import urlparse

        host = (urlparse(raw).netloc or "").lower()
        if not host and "://" not in raw:
            return False
        return any(part in host for part in _GIT_FORGE_HOST_PARTS)
    except Exception:
        return False


def _extract_remote_urls(prompt: str) -> list[str]:
    """Return remote git repository URLs mentioned in *prompt*."""
    urls: list[str] = []
    seen: set[str] = set()
    for match in _URL_RE.finditer(prompt):
        raw = match.group(0).strip()
        if raw and raw not in seen and _looks_like_git_remote(raw):
            urls.append(raw)
            seen.add(raw)
    return urls


def _extract_candidate_paths(prompt: str, root: Path | None = None) -> list[Path]:
    """Return existing filesystem paths mentioned in *prompt* (relative ones
    resolved against *root*, the process cwd when None)."""
    candidates: list[Path] = []
    seen: set[Path] = set()
    for match in _PATH_RE.finditer(prompt):
        raw = match.group(0).strip()
        if not raw:
            continue
        try:
            expanded = Path(raw).expanduser()
            if root is not None:
                expanded = root / expanded
        except Exception:
            continue
        try:
            resolved = expanded.resolve()
        except Exception:
            resolved = expanded
        if resolved.exists() and resolved not in seen:
            candidates.append(resolved)
            seen.add(resolved)
    return candidates


def _looks_like_repo_analysis(prompt: str, root: Path | None = None) -> bool:
    """Return True only when the user explicitly asks for new repo work.

    A request needs a strong action verb ("analyze the codebase") together
    with code context or an explicit filesystem path / remote URL, or code
    context together with an explicit path/URL.  Merely mentioning "analysis",
    "repo", "project", a filename, or a document URL is not enough — and a
    bare action verb is not enough either ("compare to the adversarial
    review" is a document task, not repo work).
    """
    lowered = prompt.lower()
    has_action = any(rx.search(lowered) for rx in _REPO_ANALYSIS_ACTION_RES)
    has_context = any(kw in lowered for kw in _REPO_ANALYSIS_CONTEXT)
    has_explicit_path = bool(_extract_remote_urls(prompt) or _extract_candidate_paths(prompt, root))
    # MSTRO-110: a bare action verb is not enough — "compare to the adversarial
    # review" is a document task, not repo work. Require code context or an
    # explicit path/URL alongside the verb (or context plus path) before
    # asking which repository to analyze.
    return (has_action and (has_context or has_explicit_path)) or (
        has_context and has_explicit_path
    )


# Keywords indicating a prompt's *deliverable* depends on source code being
# present (reuse assessments, codebase verification). Unlike
# _REPO_ANALYSIS_ACTIONS these never trigger on follow-ups; they only matter
# for the playbook gate in clarify_repo_path, and only fire when the
# current directory has no source files at all.
_CODE_DEPENDENT_KEYWORDS = {
    "codebase",
    "code base",
    "source code",
    "reuse",
    "reused",
    "repo",
    "repository",
    "existing code",
    "existing services",
}

_SOURCE_PROBE_SKIP_DIRS = {
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    ".idea",
    ".vscode",
    "dist",
    "build",
    ".next",
    "target",
    "bin",
    "obj",
    ".cache",
    "vendor",
}


def _prompt_needs_code(prompt: str) -> bool:
    """Return True when the prompt's required output depends on source code."""
    lowered = prompt.lower()
    return any(keyword in lowered for keyword in _CODE_DEPENDENT_KEYWORDS)


def _cwd_has_source_files(root: Path, max_depth: int = 4) -> bool:
    """Cheap probe: does *root* contain any source-code files?

    Skips dependency/build directories and gives up after *max_depth* levels.
    """
    try:
        root = root.resolve()
    except OSError:
        return True  # don't block clarification on resolution failures
    stack: list[tuple[Path, int]] = [(root, 0)]
    while stack:
        current, depth = stack.pop()
        if depth > max_depth:
            continue
        try:
            entries = list(current.iterdir())
        except OSError:
            continue
        for entry in entries:
            if entry.is_dir():
                if entry.name not in _SOURCE_PROBE_SKIP_DIRS:
                    stack.append((entry, depth + 1))
            elif entry.suffix.lower() in CODE_EXTENSIONS:
                return True
    return False


def _is_url(text: str) -> bool:
    """Return True if *text* looks like a remote URL rather than a local path."""
    lowered = text.lower()
    return lowered.startswith(("http://", "https://", "git@", "git://"))


_FOLLOW_UP_PHRASES = {
    "did you",
    "have you",
    "was it",
    "the findings",
    "your analysis",
    "that repo",
    "the result",
    "what you said",
    "what we",
    "you found",
    "summarize",
    "explain",
    "clarify",
    "recap",
    "tell me about",
    "update the dashboard",
    "sync the dashboard",
    "publish the dashboard",
    "this is confusing",
    "this doesn't make sense",
    "this does not make sense",
    "the file",
    "in the file",
    ".md file",
    "referenced",
    "references",
    "mentions",
}

_QUESTION_PREFIXES = {
    "did you",
    "have you",
    "has it",
    "which",
    "what did",
    "what do",
    "what was",
    "what is",
    "when did",
    "where did",
    "was it",
    "were they",
    "is it",
    "are they",
    "how did",
    "how do",
    "how was",
    "how is",
    "why did",
    "why do",
    "why was",
    "why is",
    "why are",
    "why were",
    "can you tell me",
    "could you tell me",
    "why does",
}


def _looks_like_follow_up(
    prompt: str,
    history: list[dict[str, str]],
    memories: list[str],
    root: Path | None = None,
) -> bool:
    """Return True if the prompt refers to previous work rather than new repo work."""
    lowered = prompt.lower()

    # Direct question about a past action. Allow the question prefix to appear
    # anywhere (e.g. after a leading statement like "this is confusing.").
    if any(prefix in lowered for prefix in _QUESTION_PREFIXES):
        # If the question is explicitly asking to start new repo work, do not
        # treat it as a follow-up.
        if not any(action in lowered for action in _REPO_ANALYSIS_ACTIONS):
            return True

    # Contains follow-up phrasing and does NOT also request new repo exploration.
    has_follow_up_phrase = any(phrase in lowered for phrase in _FOLLOW_UP_PHRASES)
    requests_new_repo_work = any(action in lowered for action in _REPO_ANALYSIS_ACTIONS)
    if has_follow_up_phrase and not requests_new_repo_work:
        return True

    # Question-like prompt ending in ? with memory/history context and no
    # explicit action verb is a follow-up about prior work.
    if (
        prompt.strip().endswith("?")
        and (len(history) > 2 or memories)
        and not requests_new_repo_work
        and not _extract_remote_urls(prompt)
        and not _extract_candidate_paths(prompt, root)
    ):
        return True

    # Short, vague prompt with conversation/memory context and no explicit path.
    if (
        (len(history) > 2 or memories)
        and len(prompt.split()) <= 6
        and not _extract_remote_urls(prompt)
        and not _extract_candidate_paths(prompt, root)
    ):
        return True

    return False


def _clarified(prompt: str, path: Path) -> tuple[str, Path]:
    """Why/What: the prompt suffix that points the agent at *path*.
    Test: _clarified("x", Path("/r"))[0].endswith("analyze the codebase at /r]")."""
    return f"{prompt}\n\n[Clarified repo location: analyze the codebase at {path}]", path


def _resolve_under(root: Path, text: str) -> Path:
    """Why: typed paths are relative to the project, not the process cwd.
    What: ``~`` expanded, joined onto *root* when relative, resolved.
    Test: _resolve_under(Path("/p"), "sub") == Path("/p/sub").resolve()."""
    return (root / Path(text).expanduser()).resolve()


async def clarify_repo_path(
    io: OperatorIO,
    prompt: str,
    history: list[dict[str, str]],
    memory: MemoryClient | None,
    root: Path,
    from_playbook: bool = False,
    on_auto_answer: Callable[[str], Awaitable[None]] | None = None,
) -> tuple[str, Path | None]:
    """Why: an analysis task whose target repo is ambiguous would analyze the
    wrong tree; ask first (key ``repo.clarify``).
    What: returns (updated_prompt, resolved_path), or (prompt, None) when no
    clarification is needed, the answer is the project root ("Current
    directory") or the operator pressed Esc. *root* is the project.
    ``on_auto_answer`` (set by the web console and headless turns, MAE-212 F-1)
    skips the question only when the project root is the sole sensible answer:
    no remote URL and at most one candidate path, a docs-only playbook prompt
    included (MAE-240).
    It is then awaited with :data:`AUTO_ANSWER_NOTICE` and the result is the
    "Current directory" answer, (prompt, None). Every other case still asks.
    Test: a stub select answering a second existing dir returns that path;
    on_auto_answer + "Analyze this codebase" -> (prompt, None), callback awaited, no IO call.
    """
    remote_urls = _extract_remote_urls(prompt)

    memories: list[str] = []
    if memory is not None:
        try:
            memories = await memory.recall(prompt)
        except Exception:
            pass

    if remote_urls:
        pass  # proceed to clarification
    elif from_playbook and not remote_urls:
        # Playbook prompts are scoped to the current project — except when
        # the prompt's deliverable depends on source code (reuse assessment,
        # codebase verification) and the current directory has none to
        # analyze (docs-only project folders). In that case fall through to
        # clarification so the user can point at the real codebase.
        # No follow-up check here: a prompt queued from the playbook is a
        # fresh canned task by construction, and long canned prompts contain
        # parenthetical phrases ("what is included") that trip the follow-up
        # question-prefix matcher.
        if not _prompt_needs_code(prompt) or _cwd_has_source_files(root):
            return prompt, None
    elif _looks_like_follow_up(prompt, history, memories, root):
        return prompt, None
    elif not _looks_like_repo_analysis(prompt, root):
        return prompt, None

    candidates = _extract_candidate_paths(prompt, root)

    # Project-management prompts (milestones, epics, backlogs) refer to the
    # current project context, not a codebase to analyze, unless they include
    # an explicit path or URL.
    if (
        not remote_urls
        and not candidates
        and any(p in prompt.lower() for p in _PROJECT_MANAGEMENT_PHRASES)
    ):
        return prompt, None

    cwd = root.resolve()

    # One clear, existing local path that differs from cwd -> use it without asking.
    if len(candidates) == 1 and candidates[0] != cwd and not remote_urls:
        return _clarified(prompt, candidates[0])

    # F-1: nothing but the project root to offer (no URL, no second path)
    # -> answer it without asking. MAE-240 (D-30): a docs-only project's
    # code-needing playbook prompt too: the console serves that project.
    if on_auto_answer is not None and not remote_urls and len(candidates) <= 1:
        await on_auto_answer(AUTO_ANSWER_NOTICE)
        return prompt, None

    default = str(cwd)
    choices = [Choice(f"Current directory: {default}", default)]
    choices += [Choice(str(c), str(c)) for c in candidates if c != cwd]
    if remote_urls:
        choices.append(
            Choice(f"Clone remote repo: {remote_urls[0]}", f"__clone__:{remote_urls[0]}")
        )
    choices += [
        Choice("Clone remote repo...", "__clone_prompt__"),
        Choice("Select repos from a GitHub org...", "__org__"),
        Choice("Other local path...", "__other__"),
    ]
    selected = await esc_as_none(
        io.select(REPO_CLARIFY, "Which repository should I analyze?", choices)
    )
    if selected is None:
        return prompt, None

    if selected == "__other__":
        typed = await esc_as_none(
            io.text(REPO_CLARIFY_PATH, "Enter the local repository path:", default=default)
        )
        if typed is None:
            return prompt, None
        selected = typed.strip() if typed else default
    elif selected == "__clone_prompt__":
        url = await esc_as_none(
            io.text(
                REPO_CLARIFY_URL,
                "Enter the remote repository URL (e.g. https://github.com/user/repo):",
            )
        )
        url = url.strip() if url else ""
        if not url:
            return prompt, None
        return await _clone_remote(io, cwd, prompt, url)
    elif selected == "__org__":
        return await _clone_org_repos(io, cwd, prompt)
    elif selected.startswith("__clone__:"):
        return await _clone_remote(io, cwd, prompt, selected.split(":", 2)[1])

    if _is_url(selected):
        await io.notify(
            "info",
            "Remote URLs cannot be analyzed directly. "
            "Choose 'Clone remote repo' or provide a local clone path.",
        )
        return prompt, None

    path = _resolve_under(cwd, selected)
    if not path.exists():
        await io.notify("info", f"Warning: {path} does not exist. Using current directory.")
        path = cwd

    if path == cwd:
        return prompt, None

    return _clarified(prompt, path)


async def _clone_remote(
    io: OperatorIO, cwd: Path, prompt: str, url: str
) -> tuple[str, Path | None]:
    """Why: both clone entries ("Clone remote repo: <url>" and "...") share one flow.
    What: org URLs switch to the org flow; else ask the destination (key
    ``repo.clarify.clone_path``), clone unless it exists, clarify the prompt.
    Test: a stub text answering an existing dir clarifies to it without cloning.
    """
    if _is_org_level_url(url):
        await io.notify(
            "info",
            "That URL is a GitHub organization, not a repository — "
            "switching to org repo selection.",
        )
        return await _clone_org_repos(io, cwd, prompt, org=_normalize_org(url))
    default_dest = str(cwd / _default_clone_dir(url))
    typed = await esc_as_none(
        io.text(REPO_CLARIFY_CLONE_PATH, f"Local path to clone {url} into:", default=default_dest)
    )
    if typed is None:
        return prompt, None
    path = _resolve_under(cwd, typed.strip() if typed else default_dest)
    if not path.exists():
        await io.notify("info", f"Cloning {url} into {path}...")
        try:
            _clone_repo(url, path)
        except subprocess.CalledProcessError as exc:
            detail = (exc.stderr or exc.stdout or "").strip()
            await io.notify("info", f"Failed to clone {url}: {detail or exc}")
            if "not found" in detail.lower():
                await io.notify(
                    "info",
                    "Hint: the URL may be an organization page or a "
                    "private repo without access — use a full repo URL.",
                )
            return prompt, None
        except Exception as exc:
            await io.notify("info", f"Failed to clone {url}: {exc}")
            return prompt, None
    return _clarified(prompt, path)


def _default_clone_dir(url: str) -> str:
    """Return a default local directory name for cloning *url*."""
    lowered = url.lower().rstrip("/")
    if lowered.endswith(".git"):
        lowered = lowered[:-4]
    for prefix in ("https://", "http://", "git://"):
        if lowered.startswith(prefix):
            lowered = lowered[len(prefix) :]
    if "@" in lowered:
        lowered = lowered.split("@", 1)[1]
    parts = lowered.split("/")
    name = parts[-1] if parts else "repo"
    return re.sub(r"[^a-z0-9_-]+", "-", name).strip("-") or "repo"


def _normalize_org(text: str) -> str:
    """Normalize user input (org URL, SSH form, or bare name) to an org slug."""
    org = text.strip().rstrip("/")
    lowered = org.lower()
    for prefix in ("https://", "http://", "git://", "ssh://git@", "git@github.com:"):
        if lowered.startswith(prefix):
            org = org[len(prefix) :]
            break
    parts = [p for p in org.split("/") if p]
    # A URL still has its host as the first segment (github.com) — skip it.
    if parts and "." in parts[0]:
        parts = parts[1:]
    org = parts[0] if parts else ""
    return re.sub(r"[^A-Za-z0-9_.-]+", "", org)


def _clone_repo(url: str, path: Path) -> None:
    """Clone *url* into *path*.

    Uses ``gh repo clone`` for github.com URLs when the gh CLI is available —
    it supplies authentication for private repos, which plain ``git clone``
    cannot do non-interactively. Falls back to ``git clone`` otherwise.
    """
    lowered = url.lower().rstrip("/")
    if "github.com/" in lowered and shutil.which("gh"):
        repo = lowered.split("github.com/", 1)[1]
        if repo.endswith(".git"):
            repo = repo[:-4]
        subprocess.run(
            ["gh", "repo", "clone", repo, str(path)],
            check=True,
            capture_output=True,
            text=True,
        )
    else:
        subprocess.run(
            ["git", "clone", url, str(path)],
            check=True,
            capture_output=True,
            text=True,
        )


def _list_org_repos(org: str, limit: int = 200) -> list[dict] | None:
    """List a GitHub org's repos via gh.

    Returns a list of ``{"name", "description", "url"}`` dicts sorted by name,
    or ``None`` if gh is unavailable, unauthenticated, or the org is
    inaccessible.
    """
    try:
        proc = subprocess.run(
            [
                "gh",
                "repo",
                "list",
                org,
                "--limit",
                str(limit),
                "--json",
                "name,description,url",
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=60,
        )
        repos = json.loads(proc.stdout)
    except Exception:
        return None
    if not isinstance(repos, list):
        return None
    return sorted(repos, key=lambda r: str(r.get("name", "")).lower())


def _is_org_level_url(url: str) -> bool:
    """True for github.com URLs with a single path segment — an org or user
    profile page, which is not cloneable and should route to the org flow."""
    lowered = url.strip().lower().rstrip("/")
    for prefix in ("https://", "http://"):
        if lowered.startswith(prefix):
            lowered = lowered[len(prefix) :]
            break
    if not lowered.startswith("github.com/"):
        return False
    rest = lowered[len("github.com/") :]
    return bool(rest) and "/" not in rest


async def _clone_org_repos(
    io: OperatorIO, cwd: Path, prompt: str, org: str | None = None
) -> tuple[str, Path | None]:
    """Org-based multi-repo flow: list an org's repos via gh, let the user
    pick the candidates (key ``repo.clarify.org_repos``), clone them into a
    folder, and clarify the prompt to point at that folder. Returns
    (clarified_prompt, folder) — on any cancellation or failure returns
    (prompt, None). *org* prefills the organization and skips the org question.
    """
    if not shutil.which("gh"):
        await io.notify(
            "info",
            "This option requires the GitHub CLI (gh): "
            "https://cli.github.com — install it and run `gh auth login`.",
        )
        return prompt, None

    if not org:
        typed = await esc_as_none(io.text(REPO_CLARIFY_ORG, "GitHub organization (name or URL):"))
        if typed is None:
            return prompt, None
        org = _normalize_org(typed)
    if not org:
        return prompt, None

    await io.notify("info", f"Listing repositories for {org}...")
    repos = await asyncio.to_thread(_list_org_repos, org)
    if not repos:
        await io.notify(
            "info",
            f"No repositories found for '{org}' — the org may not exist or "
            "gh is not authenticated for it.",
        )
        return prompt, None

    by_name = {str(r.get("name", "?")): r for r in repos}
    choices = [
        Choice(f"{name} — {(r.get('description') or '')[:70]}", name) for name, r in by_name.items()
    ]
    picked = await esc_as_none(
        io.checkbox(
            REPO_CLARIFY_ORG_REPOS,
            "Select repos to clone (Space to check, <a> for all, Enter to confirm, Esc to cancel):",
            choices,
        )
    )
    # A non-terminal IO may answer names that were not offered; ignore those.
    selected = [by_name[name] for name in picked or [] if name in by_name]
    if not selected:
        return prompt, None

    default_dir = str(cwd / org.lower())
    typed = await esc_as_none(
        io.text(
            REPO_CLARIFY_ORG_DIR,
            f"Local folder to clone {len(selected)} repo(s) into:",
            default=default_dir,
        )
    )
    if typed is None:
        return prompt, None
    target = _resolve_under(cwd, typed.strip() if typed else default_dir)
    target.mkdir(parents=True, exist_ok=True)

    cloned: list[str] = []
    failed: list[str] = []
    for repo in selected:
        name = str(repo.get("name") or "repo")
        dest = target / name
        if dest.exists():
            await io.notify("info", f"  exists: {name}")
            cloned.append(name)
            continue
        await io.notify("info", f"  cloning {name}...")
        try:
            await asyncio.to_thread(_clone_repo, str(repo.get("url") or ""), dest)
            cloned.append(name)
        except Exception as exc:
            detail = ""
            if isinstance(exc, subprocess.CalledProcessError):
                detail = (exc.stderr or exc.stdout or "").strip()
            await io.notify("info", f"  FAILED {name}: {detail or exc}")
            failed.append(name)

    if not cloned:
        await io.notify("info", "No repositories were cloned.")
        return prompt, None
    if failed:
        await io.notify(
            "info", f"Cloned {len(cloned)}/{len(selected)} repos; failed: {', '.join(failed)}"
        )

    names = ", ".join(sorted(cloned))
    return (
        f"{prompt}\n\n[Clarified repo location: the folder {target} contains "
        f"these cloned repositories: {names}. Each subfolder is a separate "
        "repository — review them and identify which are actually relevant "
        "to the task.]",
        target,
    )
