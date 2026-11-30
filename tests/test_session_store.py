"""Tests for session persistence."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from open_maestro.session.store import SessionRecord, SessionStore


@pytest.fixture
def tmp_store(tmp_path: Path) -> SessionStore:
    return SessionStore(base_dirs=[tmp_path / "sessions"])


class TestSessionStore:
    def test_save_and_get_round_trip(self, tmp_store: SessionStore):
        record = SessionRecord(
            session_id="sess_123",
            runtime_name="fake",
            agent_id="engineer",
            model="smart",
            prompt_summary="refactor parser",
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
        )
        tmp_store.save(record)

        loaded = tmp_store.get("sess_123")
        assert loaded is not None
        assert loaded.session_id == "sess_123"
        assert loaded.agent_id == "engineer"
        assert loaded.model == "smart"

    def test_get_missing_session_returns_none(self, tmp_store: SessionStore):
        assert tmp_store.get("does-not-exist") is None

    def test_list_recent_orders_by_updated_at(self, tmp_store: SessionStore):
        # Distinct, fixed timestamps: with equal updated_at the order of ties
        # falls back to directory-listing order, which differs by filesystem.
        t_old = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
        t_new = t_old + timedelta(minutes=5)
        older = SessionRecord(
            session_id="old",
            runtime_name="fake",
            agent_id="engineer",
            model="fast",
            prompt_summary="older",
            created_at=t_old,
            updated_at=t_old,
        )
        newer = SessionRecord(
            session_id="new",
            runtime_name="fake",
            agent_id="engineer",
            model="fast",
            prompt_summary="newer",
            created_at=t_new,
            updated_at=t_new,
        )
        # Save the newer one first so insertion/mtime order cannot pass by accident.
        tmp_store.save(newer)
        tmp_store.save(older)

        recent = tmp_store.list_recent(limit=10)
        assert [r.session_id for r in recent] == ["new", "old"]

    def test_save_updates_existing_record(self, tmp_store: SessionStore):
        now = datetime.now(UTC)
        record = SessionRecord(
            session_id="sess_123",
            runtime_name="fake",
            agent_id="engineer",
            model="fast",
            prompt_summary="first",
            created_at=now,
            updated_at=now,
            cost_usd=0.01,
        )
        tmp_store.save(record)

        updated = SessionRecord(
            session_id="sess_123",
            runtime_name="fake",
            agent_id="engineer",
            model="fast",
            prompt_summary="second",
            created_at=now,
            updated_at=datetime.now(UTC),
            cost_usd=0.02,
        )
        tmp_store.save(updated)

        loaded = tmp_store.get("sess_123")
        assert loaded is not None
        assert loaded.prompt_summary == "second"
        assert loaded.cost_usd == 0.02
        assert loaded.created_at == now

    def test_save_persists_token_counts(self, tmp_store: SessionStore):
        record = SessionRecord(
            session_id="sess_tokens",
            runtime_name="fake",
            agent_id="engineer",
            model="fast",
            prompt_summary="tokens",
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
            tokens_used=1234,
            input_tokens=900,
            output_tokens=334,
        )
        tmp_store.save(record)

        loaded = tmp_store.get("sess_tokens")
        assert loaded.tokens_used == 1234
        assert loaded.input_tokens == 900
        assert loaded.output_tokens == 334

    def test_save_is_atomic(self, tmp_store: SessionStore):
        record = SessionRecord(
            session_id="sess_atomic",
            runtime_name="fake",
            agent_id="engineer",
            model="fast",
            prompt_summary="atomic",
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
        )
        tmp_store.save(record)

        base_dir = tmp_store._base_dirs[0]
        # Should not leave temp files behind.
        assert list(base_dir.glob(".*.yaml")) == []
        assert (base_dir / "sess_atomic.yaml").exists()

    def test_prune_keeps_recent_sessions(self, tmp_store: SessionStore):
        now = datetime.now(UTC)
        for i in range(5):
            tmp_store.save(
                SessionRecord(
                    session_id=f"sess_{i}",
                    runtime_name="fake",
                    agent_id="engineer",
                    model="fast",
                    prompt_summary=f"session {i}",
                    created_at=now,
                    updated_at=now,
                )
            )

        removed = tmp_store.prune(keep=2)
        assert len(removed) == 3
        remaining = tmp_store.list_recent(limit=10)
        assert len(remaining) == 2


def test_saved_session_holds_no_secret(tmp_store: SessionStore, tmp_path: Path) -> None:
    """Why: MAE-167 QA: the session record copied the prompt and the last output
    to .open-maestro/sessions/ raw, so a key typed or echoed in a turn was on disk.
    What: prompt_summary and last_output are redacted on save (not truncated);
    token counts and ids are kept. Test: this test."""
    secret = "sk-proj-" + "Ab3dE5fG7h" * 5  # fake, assembled at runtime
    long_tail = "ok " * 3000  # > 4 KB: must not be truncated
    tmp_store.save(
        SessionRecord(
            session_id="sess_secret",
            runtime_name="fake",
            agent_id="engineer",
            model="smart",
            prompt_summary=f"Deploy with OPENAI_API_KEY={secret}",
            last_output=f"Used Bearer {secret} {long_tail}",
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
            tokens_used=12,
            input_tokens=7,
        )
    )
    raw = (tmp_path / "sessions" / "sess_secret.yaml").read_text(encoding="utf-8")
    assert secret not in raw
    loaded = tmp_store.get("sess_secret")
    assert loaded is not None
    assert loaded.prompt_summary == "Deploy with OPENAI_API_KEY=[REDACTED]"
    assert loaded.last_output == f"Used Bearer [REDACTED] {long_tail}"
    assert (loaded.session_id, loaded.tokens_used, loaded.input_tokens) == ("sess_secret", 12, 7)
