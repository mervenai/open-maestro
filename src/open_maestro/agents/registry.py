"""Agent registry and discovery."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

from open_maestro.agents.definition import AgentDefinition

if TYPE_CHECKING:
    from open_maestro.skills.registry import Skill


class AgentRegistry:
    """Load and query vendor-neutral agent definitions.

    ``skills`` lists the skills the loader discovered for these agents (with
    their origin, Admin › Sources & skills, MAE-293); empty when built in code.
    """

    def __init__(self, agents: dict[str, AgentDefinition] | None = None):
        self._agents: dict[str, AgentDefinition] = agents or {}
        self.skills: list[Skill] = []

    @classmethod
    def from_directory(cls, directory: str | Path, origin: str = "") -> AgentRegistry:
        """Load all ``.md`` agent definitions from a directory tree, each tagged
        with ``origin`` and its path relative to ``directory`` (MAE-293)."""
        directory = Path(directory)
        agents: dict[str, AgentDefinition] = {}
        for path in directory.rglob("*.md"):
            try:
                agent = AgentDefinition.from_markdown(path)
                agent.origin, agent.path = origin, path.relative_to(directory).as_posix()
                agents[agent.id] = agent
            except Exception as exc:
                raise RuntimeError(f"Failed to load agent from {path}: {exc}") from exc
        return cls(agents)

    def get(self, agent_id: str) -> AgentDefinition:
        if agent_id not in self._agents:
            raise KeyError(f"Agent '{agent_id}' not found")
        return self._agents[agent_id]

    def list(self) -> list[AgentDefinition]:
        return list(self._agents.values())

    def merge(self, other: AgentRegistry) -> AgentRegistry:
        """Return a new registry where *other* overrides *self* for duplicate ids."""
        merged = dict(self._agents)
        merged.update(other._agents)
        return AgentRegistry(merged)

    def by_role(self, role: str) -> list[AgentDefinition]:
        return [a for a in self._agents.values() if a.role == role]

    def select(self, task_description: str) -> list[AgentDefinition]:
        """Select agents whose role/instructions/tools match the task.

        Keyword matches are boosted by capability-aware signals: tasks that
        mention writing, editing, or creating files prefer agents whose tool
        lists include mutating tools, while purely read/analyze tasks prefer
        read-only researchers. Ties break by agent id, never by load order
        (the loader follows the filesystem, which differs by machine; MAE-171
        class), so the pick is the same everywhere.

        Test: tests/test_pm_handoff_characterization.py::test_writer_pick_ignores_registry_order.
        """
        keywords = self._extract_keywords(task_description)
        if not keywords:
            return sorted(self._agents.values(), key=lambda a: a.id)[:1]

        needs_writing = _task_requires_writing(task_description)
        needs_coding = _task_requires_coding(task_description)
        task_words = set(re.findall(r"[a-z][a-z0-9_]*", task_description.lower()))
        has_research_keywords = bool(_RESEARCH_KEYWORDS & task_words)

        scores: list[tuple[int, AgentDefinition]] = []
        for agent in self._agents.values():
            score = 0
            haystack = " ".join(
                [agent.role, agent.name, agent.instructions] + agent.tools + agent.blocked_tools
            ).lower()
            for kw in keywords:
                if kw in agent.role.lower():
                    score += 3
                elif kw in haystack:
                    score += 1

            # Research-oriented tasks prefer the researcher agent even if they
            # touch on implementation details.
            if has_research_keywords and agent.role.lower() in {"research", "researcher"}:
                score += 4

            # Tool/capability tie-breakers.
            if needs_writing:
                if _agent_can_mutate(agent):
                    score += 5
                if _agent_is_read_only(agent):
                    score -= 5
            if needs_coding and _agent_can_code(agent):
                # Weaken the coding signal when research keywords dominate.
                score += 1 if has_research_keywords else 2

            if score:
                scores.append((score, agent))
        scores.sort(key=lambda x: (-x[0], x[1].id))
        if scores:
            return [agent for _, agent in scores]
        # Fallback: return any available agent, prioritising read-only roles.
        return sorted(
            self._agents.values(),
            key=lambda a: (0 if a.role.lower() in {"research", "researcher"} else 1, a.id),
        )[:1]

    @staticmethod
    def _extract_keywords(text: str) -> set[str]:
        """Extract meaningful keywords from a task description."""
        stop_words = {
            "a",
            "an",
            "the",
            "and",
            "or",
            "for",
            "to",
            "in",
            "of",
            "on",
            "with",
            "as",
            "is",
            "are",
            "was",
            "were",
            "be",
            "been",
            "this",
            "that",
            "these",
            "those",
            "it",
            "its",
            "from",
            "by",
            "at",
            "use",
            "using",
            "how",
            "what",
            "where",
            "when",
            "why",
            "who",
            "can",
            "you",
            "please",
            "me",
            "my",
            "i",
            "we",
            "our",
            "should",
            "would",
            "could",
            "will",
            "shall",
            "may",
            "might",
            "must",
            "do",
            "does",
            "did",
            "have",
            "has",
            "had",
            "short",
            "python",
            "method",
        }

        words = re.findall(r"[a-z][a-z0-9_]*", text.lower())
        return {w for w in words if len(w) >= 2 and w not in stop_words}


# Keywords that suggest the task will mutate files or code.
_WRITE_KEYWORDS: set[str] = {
    "write",
    "create",
    "save",
    "produce",
    "generate",
    "output",
    "persist",
    "edit",
    "update",
    "modify",
    "append",
    "delete",
    "remove",
    "refactor",
    "implement",
    "build",
    "prd",
    "document",
    "documentation",
    "markdown",
}
_WRITE_PATTERNS: set[str] = {".md", ".txt", ".py", ".js", ".ts", ".json", ".yaml", ".yml"}

_CODING_KEYWORDS: set[str] = {
    "code",
    "function",
    "class",
    "module",
    "test",
    "tests",
    "bug",
    "debug",
    "refactor",
    "implement",
    "build",
    "compile",
    "parser",
    "serializer",
    "endpoint",
    "handler",
    "integration",
    "feature",
}

_RESEARCH_KEYWORDS: set[str] = {
    "analyze",
    "analysis",
    "compare",
    "comparison",
    "evaluate",
    "evaluation",
    "research",
    "investigate",
    "explore",
    "explain",
    "understand",
    "architecture",
    "architectural",
    "overview",
    "summary",
    "summarize",
    "review",
    "how",
    "what",
    "where",
    "patterns",
}

_READ_ONLY_ROLES: set[str] = {
    "research",
    "researcher",
    "qa",
    "documentation-reviewer",
    "code-reviewer",
    "ticketing",
    "reviewer",
}

_MUTATING_TOOLS: set[str] = {
    "Write",
    "Edit",
    "MultiEdit",
    "NotebookEdit",
    "Bash",
    "CreateTerminal",
    "WriteFile",
    "ApplyPatch",
}


#: MAE-225: verbs that ask for a file to change when used as an instruction.
_WRITE_VERBS: frozenset[str] = frozenset(
    {
        "write",
        "rewrite",
        "overwrite",
        "save",
        "create",
        "produce",
        "generate",
        "persist",
        "export",
        "edit",
        "update",
        "modify",
        "append",
        "add",
        "fix",
        "delete",
        "remove",
        "refactor",
        "implement",
        "build",
        "draft",
        "document",
        "record",
        "output",
        "store",
        "put",
        "copy",
        "move",
        "rename",
        "insert",
        "change",
        "make",
    }
)
#: Review follow-up: leads that also ask for a write when they name a known
#: artifact rather than a path ("Update the changelog").
_ARTIFACT_VERBS: frozenset[str] = frozenset({"make", "edit", "update", "modify", "fix", "add"})
#: Artifacts named without a path that are files in a project.
_ARTIFACT_NOUNS: frozenset[str] = frozenset(
    {"changelog", "readme", "notes", "matrix", "todo", "roadmap", "runbook"}
)
#: Words after which a verb reads as an instruction ("then write", "can you
#: update", "you must save"); a verb at the start of a sentence always does.
_IMPERATIVE_LEADS: frozenset[str] = frozenset(
    {
        "please",
        "then",
        "and",
        "also",
        "now",
        "you",
        "to",
        "must",
        "should",
        "first",
        "next",
        "finally",
        "just",
        "so",
        "let's",
        "lets",
        ",",
        ";",
        ":",
    }
)
_FILE_EXTENSIONS = (
    "md|markdown|mdx|txt|rst|adoc|csv|tsv|json|jsonl|ya?ml|toml|ini|cfg|conf|env|xml|html?|css|"
    "scss|sql|sh|bash|py|ipynb|jsx?|tsx?|mjs|cjs|go|rs|java|kt|rb|php|cs|c|h|cpp|hpp|swift|"
    "docx|xlsx|pptx|pdf|svg|png"
)
#: A path with a directory (``docs/x``, ``tests/fixtures/``, ``~/x``; not a
#: URL) or a file name with a known extension (``analysis.md``).
_PATH_RE = re.compile(
    rf"(?<![\w:/.])~?/?(?:[\w.-]+/)+[\w.-]*"  # docs/x, ~/a/b, /tmp/x/
    r"|(?<![\w:/.])~/[\w.-]+"  # ~/notes.md
    rf"|(?<![\w/.-])[\w-][\w.-]*\.(?:{_FILE_EXTENSIONS})\b",  # analysis.md
    re.IGNORECASE,
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")
#: Abbreviations whose dots do not end a sentence.
_ABBREVIATION_RE = re.compile(r"\b(e\.g|i\.e|etc|vs)\.", re.IGNORECASE)
_TOKEN_RE = re.compile(r"[a-z][a-z0-9_'-]*|[,;:]")
_CURRENT_TASK = "current task:"


def _current_task(text: str) -> str:
    """Why: a fresh-session prompt carries the transcript ("Conversation so
    far: ... Current task: ..."); an earlier turn's request is not this one's.
    What: the text after the last "Current task:" marker, else ``text``.
    Test: "Conversation so far:\\nUser: write a.md\\n\\nCurrent task: hi" -> " hi".
    """
    at = text.lower().rfind(_CURRENT_TASK)
    return text if at < 0 else text[at + len(_CURRENT_TASK) :]


def _task_requests_write(text: str) -> bool:
    """Why: MAE-225 (qa-003 round 3, D-19): a read-only agent hands off to a
    writer only when the turn asks for a file to be written. The old test
    (``_task_requires_writing``: any write word, or ".md" anywhere) sent the
    question "what is the title of docs/intake/synthesis-….md?" to two agents.
    What: True when one sentence of the current task (``_current_task``) has a
    write verb (``_WRITE_VERBS``) used as an instruction (sentence start or
    after ``_IMPERATIVE_LEADS``) and names a file path (``~/notes.md``
    included), or an ``_ARTIFACT_VERBS`` lead names a known artifact
    ("Update the changelog", "update the traceability matrix"). Playbook
    prompts with an ``artifact_target`` end with "Write the output to
    <target>.", so they qualify.
    Test: tests/test_handoff_cost.py test_write_requests_hand_off,
    test_questions_and_mentions_do_not_hand_off.
    """
    task = _ABBREVIATION_RE.sub(lambda m: m.group(1).replace(".", ""), _current_task(text))
    for sentence in _SENTENCE_SPLIT_RE.split(task):
        if _sentence_requests_write(sentence):
            return True
    return False


def _is_instruction(tokens: list[str], i: int) -> bool:
    """Why/What: ``tokens[i]`` (a write verb) reads as an instruction: it starts
    the sentence or follows an ``_IMPERATIVE_LEADS`` word, and is not part of
    "how to <verb>" or "make sure".
    Test: ["show", "me", "how", "to", "update"], 4 -> False; ["update"], 0 -> True.
    """
    if i > 0 and tokens[i - 1] not in _IMPERATIVE_LEADS:
        return False
    if i > 1 and tokens[i - 2 : i] == ["how", "to"]:
        return False
    return not (tokens[i] == "make" and tokens[i + 1 : i + 2] == ["sure"])


def _sentence_requests_write(sentence: str) -> bool:
    """Why: one sentence of ``_task_requests_write``.
    What: True for an instruction write verb in a sentence that names a path,
    or for an ``_ARTIFACT_VERBS`` lead followed by an ``_ARTIFACT_NOUNS`` word.
    Test: "Update the changelog" -> True; "summarise README.md" -> False.
    """
    has_path = bool(_PATH_RE.search(sentence))
    tokens = [t.group() for t in _TOKEN_RE.finditer(sentence.lower())]
    for i, token in enumerate(tokens):
        if token not in _WRITE_VERBS or not _is_instruction(tokens, i):
            continue
        if has_path:
            return True
        if token in _ARTIFACT_VERBS and _ARTIFACT_NOUNS & set(tokens[i + 1 :]):
            return True
    return False


def _task_requires_writing(text: str, *, file_mentions: bool = True) -> bool:
    """Return True if the task likely requires mutating files.

    A routing hint for ``AgentRegistry.select``; the read-only -> writer
    handoff uses the stricter ``_task_requests_write`` (MAE-225), with this
    as a safety net for pinned agents (``file_mentions=False`` there: a file
    name alone, as in a question about a ``.md`` file, is not a write; D-19).
    """
    lowered = text.lower()
    words = set(re.findall(r"[a-z][a-z0-9_]*", lowered))
    if bool(_WRITE_KEYWORDS & words):
        return True
    return file_mentions and any(pat in lowered for pat in _WRITE_PATTERNS)


def _task_requires_coding(text: str) -> bool:
    """Return True if the task is clearly about code changes."""
    words = set(re.findall(r"[a-z][a-z0-9_]*", text.lower()))
    return bool(_CODING_KEYWORDS & words)


def _agent_can_mutate(agent: AgentDefinition) -> bool:
    """Return True if the agent has at least one mutating tool available."""
    allowed = set(agent.tools or [])
    blocked = set(agent.blocked_tools or [])
    available = _MUTATING_TOOLS & allowed
    available -= blocked
    return bool(available)


def _agent_can_code(agent: AgentDefinition) -> bool:
    """Return True if the agent's required capabilities include coding."""
    caps = agent.required_capabilities
    if caps is None:
        return False
    if caps.coding_strength is None:
        return False
    return caps.coding_strength.value in {"medium", "high"}


def agent_is_read_only(agent: AgentDefinition) -> bool:
    """Return True if the agent is restricted from mutating files."""
    if agent.role.lower() in _READ_ONLY_ROLES:
        return True
    return not _agent_can_mutate(agent)


_agent_is_read_only = agent_is_read_only  # the name older callers import
