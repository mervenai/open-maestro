"""Built-UI conformance review runner (Pre-demo V3, MAE-319, X-PV-3).

Seats the ``ui-conformance`` persona in the same staged, isolated environment
as ``deep_review`` (MAE-158: no ``.open-maestro/`` or ``.git/`` visible), but
under its own profile so document gates (``deep-review``) are untouched.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from pathlib import Path

from open_maestro.project_config import load_project_config
from open_maestro.review.blueprint import DeepReviewResult, deep_review
from open_maestro.review.gate import PROFILES
from open_maestro.runtime.base import AgentRuntime

UI_PROFILE = "ui-conformance"


async def review_ui_conformance(
    map_doc: str | Path,
    *,
    project_path: str | Path | None = None,
    screenshots: Iterable[str | Path] = (),
    dom_snapshot: str | Path | None = None,
    prototype_frames: str | Path | None = None,
    pin: tuple[str, str | None] | None = None,
    runtime_factory: Callable[..., AgentRuntime] | None = None,
) -> DeepReviewResult:
    """Audit *map_doc* and its rendered evidence against the prototype frames.

    Missing screenshots or reference frames are not silently passed: the
    persona's prompt records them as ``missing_components`` and fails the gate.
    """
    doc = Path(map_doc).expanduser().resolve()
    if not doc.is_file():
        raise FileNotFoundError(f"UI conformance map not found: {doc}")
    project = Path(project_path).resolve() if project_path else Path.cwd().resolve()
    cfg = load_project_config(project)

    extra: dict[str, str] = {
        "prototype": str(
            Path(prototype_frames).expanduser().resolve()
            if prototype_frames
            else (project / cfg.prototype_frames if cfg.prototype_frames else "")
        )
        if (prototype_frames or cfg.prototype_frames)
        else "(none provided)",
        "dom_snapshot": str(Path(dom_snapshot).expanduser().resolve())
        if dom_snapshot
        else "(none provided)",
        "prototype_authority": cfg.prototype_authority,
        "common_components": ", ".join(cfg.common_components) or "(none listed)",
    }
    shot_paths = [str(Path(s).expanduser().resolve()) for s in screenshots]
    # Single-path kwargs are staged by deep_review even when gitignored; the
    # joined list gives the persona one readable list, path-rewritten to the stage.
    for idx, shot in enumerate(shot_paths, start=1):
        extra[f"screenshot_{idx}"] = shot
    extra["screenshots"] = (
        "\n".join(f"{i}. {p}" for i, p in enumerate(shot_paths, start=1))
        if shot_paths
        else "(none provided)"
    )
    return await deep_review(
        doc,
        project_path=project,
        personas=tuple(PROFILES[UI_PROFILE]),
        extra_kwargs=extra,
        pin=pin,
        runtime_factory=runtime_factory,
    )
