"""Tests for scripts/check_wheel.py, the CI ``package`` job's wheel gate (MAE-131, X-4).

Synthetic wheels (plain zip files) stand in for ``uv build`` output: one that
passes every rule, then one per rule that breaks it. No Node, no build.
"""

from __future__ import annotations

import importlib.util
import sys
import zipfile
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_wheel.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_wheel", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_wheel"] = module  # dataclasses resolve annotations via sys.modules
    spec.loader.exec_module(module)
    return module


cw = _load()

GOOD = {
    "open_maestro/__init__.py": b"",
    "open_maestro/ui/static/index.html": b"<!doctype html>",
    "open_maestro/ui/static/assets/index-abc.js": b"x" * 1000,
    "open_maestro/ui/static/assets/index-abc.css": b"y" * 100,
    "open_maestro/ui/static/assets/geist-latin-400-normal-x.woff2": b"f" * 50,
    "open_maestro/ui/static/assets/geist-mono-latin-400-normal-x.woff": b"f" * 50,
    "open_maestro/ui/static/licenses/geist-OFL.txt": b"OFL",
    "open_maestro/ui/demo/__init__.py": b"",
    "open_maestro/ui/demo/script.yaml": b"turns: []",
    "open_maestro/ui/demo/fixture-project/dot-open-maestro/milestones.yaml": b"epics: []",
    "open_maestro-3.9.0.dist-info/METADATA": b"Name: open-maestro",
}


def make_wheel(tmp_path: Path, entries: dict[str, bytes], name: str = "w.whl") -> Path:
    path = tmp_path / name
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for entry, data in entries.items():
            zf.writestr(entry, data)
    return path


def verdicts(wheel: Path, **limits: int) -> dict[str, bool]:
    return {c.name: c.ok for c in cw.check_wheel(wheel, **limits)}


def test_good_wheel_passes_every_check(tmp_path: Path) -> None:
    result = verdicts(make_wheel(tmp_path, GOOD))
    assert all(result.values()), result
    assert set(result) == {
        "wheel size",
        "SPA size",
        "required entries",
        "SPA bundle",
        "no node_modules",
        "no source maps",
        "no .open-maestro state dir",
        "Latin-only fonts",
    }


@pytest.mark.parametrize(
    "missing",
    [
        "open_maestro/ui/static/index.html",
        "open_maestro/ui/demo/__init__.py",
        "open_maestro/ui/demo/script.yaml",
        "open_maestro/ui/demo/fixture-project/dot-open-maestro/milestones.yaml",
    ],
)
def test_missing_required_entry_fails(tmp_path: Path, missing: str) -> None:
    entries = {k: v for k, v in GOOD.items() if k != missing}
    checks = {c.name: c for c in cw.check_wheel(make_wheel(tmp_path, entries))}
    assert not checks["required entries"].ok
    assert missing in checks["required entries"].detail


def test_wheel_without_spa_bundle_fails(tmp_path: Path) -> None:
    entries = {k: v for k, v in GOOD.items() if not k.endswith(".js")}
    assert verdicts(make_wheel(tmp_path, entries))["SPA bundle"] is False


def test_wheel_over_size_limit_fails(tmp_path: Path) -> None:
    wheel = make_wheel(tmp_path, GOOD)
    assert verdicts(wheel, max_wheel_bytes=wheel.stat().st_size)["wheel size"] is True
    assert verdicts(wheel, max_wheel_bytes=wheel.stat().st_size - 1)["wheel size"] is False


def test_spa_size_counts_uncompressed_static_bytes_only(tmp_path: Path) -> None:
    entries = dict(GOOD)
    entries["open_maestro/big.bin"] = b"z" * 10_000  # outside static: not counted
    wheel = make_wheel(tmp_path, entries)
    spa = sum(len(v) for k, v in GOOD.items() if k.startswith(cw.STATIC_PREFIX))
    assert verdicts(wheel, max_spa_bytes=spa)["SPA size"] is True
    assert verdicts(wheel, max_spa_bytes=spa - 1)["SPA size"] is False


@pytest.mark.parametrize(
    ("entry", "rule"),
    [
        ("open_maestro/ui/static/node_modules/react/index.js", "no node_modules"),
        ("open_maestro/ui/static/assets/index-abc.js.map", "no source maps"),
        (
            "open_maestro/ui/demo/fixture-project/.open-maestro/milestones.yaml",
            "no .open-maestro state dir",
        ),
        ("open_maestro/ui/static/assets/geist-cyrillic-400-normal-x.woff2", "Latin-only fonts"),
        ("open_maestro/ui/static/assets/geist-latin-ext-400-normal-x.woff2", "Latin-only fonts"),
        ("open_maestro/ui/static/assets/Geist-Regular.ttf", "Latin-only fonts"),
    ],
)
def test_leaked_dev_or_extra_files_fail(tmp_path: Path, entry: str, rule: str) -> None:
    entries = {**GOOD, entry: b"x"}
    checks = {c.name: c for c in cw.check_wheel(make_wheel(tmp_path, entries))}
    assert not checks[rule].ok
    assert entry in checks[rule].detail
    assert all(c.ok for name, c in checks.items() if name != rule)


def test_main_exit_codes_and_report(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    good = make_wheel(tmp_path, GOOD, "good.whl")
    bad = make_wheel(tmp_path, {k: v for k, v in GOOD.items() if "index.html" not in k}, "bad.whl")
    assert cw.main([str(good)]) == 0
    out = capsys.readouterr().out
    assert "ok   wheel size" in out and "all checks passed" in out
    assert cw.main([str(good), str(bad)]) == 1
    out = capsys.readouterr().out
    assert "FAIL required entries" in out and "check_wheel: FAILED" in out
    capsys.readouterr()
    # A bad path is reported, but the other wheels are still checked.
    assert cw.main([str(tmp_path / "nope.whl"), str(good)]) == 2
    captured = capsys.readouterr()
    assert "nope.whl is not a wheel file" in captured.err
    assert "check_wheel: good.whl" in captured.out and "check_wheel: FAILED" in captured.out


def test_real_wheel_when_built(tmp_path: Path) -> None:
    """The project's own ``dist/*.whl`` when one exists (CI ``package`` job, local runs)."""
    wheels = sorted((SCRIPT.parents[1] / "dist").glob("open_maestro-*.whl"))
    if not wheels:
        pytest.skip("no dist/*.whl; run `uv build` after `npm run build`")
    checks = cw.check_wheel(wheels[-1])
    assert all(c.ok for c in checks), [str(c) for c in checks]
