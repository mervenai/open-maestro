"""Default-deny masking for the Admin views (e3 S0, MAE-288 AC2, DN-e3.10).

Every planted secret below must be absent from the masked output, and what
stays (host, path, names, counts) must be enough for the Admin tabs.
"""

from __future__ import annotations

import json

import pytest

from open_maestro.ui.masking import (
    INVALID_NAME,
    NOT_AN_ENV_NAME,
    REDACTED,
    mask_api_key_env,
    mask_mcp_config,
    mask_mcp_server,
    mask_text,
    mask_url,
    url_text,
)

SECRET = "demo-secret-not-real"


@pytest.mark.parametrize(
    ("url", "masked"),
    [
        # Token-only userinfo: the old ``_URL_CREDENTIAL_RE`` kept it.
        ("https://glpat-abcdef123456@gitlab.example.com/x.git", "https://gitlab.example.com/x.git"),
        ("https://user:hunter2@host.example/x.git", "https://host.example/x.git"),
        ("https://host.example/api?private_token=abc123&x=1#frag", "https://host.example/api"),
        ("https://TOKEN@127.0.0.1:9/x.git", "https://127.0.0.1:9/x.git"),
        ("HTTP://[::1]:8080/mcp?token=x", "http://[::1]:8080/mcp"),
        ("file:///srv/repos/agents.git", "file:///srv/repos/agents.git"),
        ("git@github.com:org/repo.git", "github.com:org/repo.git"),
        ("/tmp/bare/agents.git", "/tmp/bare/agents.git"),
        ("https://host.example", "https://host.example"),
    ],
)
def test_urls_keep_scheme_host_port_path_only(url: str, masked: str) -> None:
    assert mask_url(url) == masked


@pytest.mark.parametrize(
    "url",
    [
        "https://host:notaport/x",  # .port raises
        "http://[::1/x",  # unbalanced bracket
        "not a url sk-abcdefghijklmnopqrstuvwxyz",
        "relative/path?token=x",
        "https://",
        "",
    ],
)
def test_an_unparsable_url_reads_redacted(url: str) -> None:
    assert mask_url(url) == REDACTED


def test_free_text_masks_every_url() -> None:
    text = (
        "fatal: unable to access 'https://glpat-SECRET1@gitlab.example.com/x.git/': "
        "Could not resolve host; also see https://h.example/p?private_token=SECRET2."
    )
    out = url_text(text)
    assert "SECRET1" not in out and "SECRET2" not in out
    assert "'https://gitlab.example.com/x.git/'" in out
    assert "https://h.example/p" in out


def test_free_text_keeps_only_host_and_path_of_an_scp_remote() -> None:
    """Critique #9: git's ``user@host:path`` remote in an error loses the user."""
    out = url_text("fatal: 'deploy-tok9@git.example.com:org/repo.git' does not appear; mail a@b.c")
    assert "deploy-tok9" not in out and "git.example.com:org/repo.git" in out
    assert out.endswith("mail a@b.c")


def test_a_failing_sync_message_loses_the_token_and_keys() -> None:
    """Why: S3/S6's failing-sync case: ``_run_git`` errors embed the full URL."""
    message = (
        "git clone failed: Cloning into '/home/u/.open-maestro/sources/agents/x'...\n"
        "fatal: could not read from 'https://TOKEN123@127.0.0.1:9/x.git': Connection refused\n"
        "OPENAI_API_KEY=sk-" + "a" * 30
    )
    out = mask_text(message)
    assert "TOKEN123" not in out
    assert "sk-" + "a" * 30 not in out
    assert "https://127.0.0.1:9/x.git" in out
    assert REDACTED in out


@pytest.mark.parametrize(
    ("value", "name"),
    [
        ("OPENAI_API_KEY", "OPENAI_API_KEY"),
        ("sk-" + "a" * 40, NOT_AN_ENV_NAME),  # a pasted key
        ("ghp_" + "b" * 36, NOT_AN_ENV_NAME),  # env-name-shaped, but a token
        ("a1b2c3d4e5f6g7h8i9j0k1", NOT_AN_ENV_NAME),  # random lower+digit run
        ("MY KEY", NOT_AN_ENV_NAME),
    ],
)
def test_api_key_env_shows_a_name_never_a_value(value: str, name: str) -> None:
    view = mask_api_key_env(value, environ={"OPENAI_API_KEY": "sk-live"})
    assert view is not None
    assert view["name"] == name
    assert view["set"] is (name == "OPENAI_API_KEY")
    assert "sk-live" not in json.dumps(view)


def test_api_key_env_unset_and_absent() -> None:
    unset = mask_api_key_env("OPENAI_API_KEY", environ={})
    assert unset == {"name": "OPENAI_API_KEY", "set": False}
    assert mask_api_key_env(None) is None


def test_stdio_server_keeps_flag_names_and_env_keys_only() -> None:
    server = {
        "command": "npx",
        "args": ["-y", "tracker-mcp", "--api-key", SECRET, "--auth=hunter2", "--verbose"],
        "env": {"TRACKER_TOKEN": SECRET, "LOG_LEVEL": "debug"},
    }
    view = mask_mcp_server("demo-tracker", server)
    dumped = json.dumps(view)
    assert SECRET not in dumped and "hunter2" not in dumped and "debug" not in dumped
    assert view["flags"] == ["--api-key", "--auth", "--verbose", "-y"]
    assert view["args_count"] == 6
    assert view["values_hidden"] == 3  # tracker-mcp, the key, and the --auth value
    assert view["env_keys"] == ["LOG_LEVEL", "TRACKER_TOKEN"]
    assert view["command"] == "npx"
    assert view["url"] is None and view["header_names"] == []


def test_http_server_masks_url_and_keeps_header_names() -> None:
    server = {
        "type": "http",
        "url": f"https://{SECRET}@example.invalid/mcp?token={SECRET}",
        "headers": {"Authorization": f"Bearer {SECRET}", "X-Trace": "1"},
    }
    view = mask_mcp_server("demo-http", server)
    assert SECRET not in json.dumps(view)
    assert view["url"] == "https://example.invalid/…"  # the path is never shown (LOW-12)
    assert view["header_names"] == ["Authorization", "X-Trace"]
    assert view["type"] == "http"


def test_a_secret_in_a_key_name_or_command_is_not_shown() -> None:
    server = {
        "command": "tool --token=sk-" + "c" * 30,
        "args": ["--sk-" + "d" * 30],
        "env": {"sk-" + "e" * 30: "x"},
        "headers": {"bad header\n": "x"},
    }
    dumped = json.dumps(mask_mcp_server("odd", server))
    assert "c" * 30 not in dumped and "d" * 30 not in dumped and "e" * 30 not in dumped
    view = mask_mcp_server("odd", server)
    assert view["env_keys"] == [NOT_AN_ENV_NAME]
    assert view["header_names"] == [INVALID_NAME]
    assert view["flags"] == [] and view["values_hidden"] == 1


@pytest.mark.parametrize(
    ("command", "shown"),
    [
        ("/home/jj/bin/x --token abc", "x --token"),
        ("API_KEY=abc tool", REDACTED),
        ("npx -y tracker-mcp --api-key=sk-live-123", "npx --api-key -y"),
        ("C:\\tools\\mcp.exe", "mcp.exe"),
        ("   ", REDACTED),
    ],
)
def test_a_command_shows_its_basename_and_flag_names_only(command: str, shown: str) -> None:
    """Why: a whole shell line in ``command`` must not leak its values (critique #8)."""
    view = mask_mcp_server("x", {"command": command})
    assert view["command"] == shown
    assert "abc" not in json.dumps(view) and "sk-live" not in json.dumps(view)


def test_an_mcp_url_path_is_hidden_but_mask_url_keeps_it() -> None:
    hook = "https://hooks.example/services/T0123ABCD/B0123/abcDEF123xyz"
    assert mask_mcp_server("h", {"url": hook})["url"] == "https://hooks.example/…"
    assert mask_mcp_server("h", {"url": "https://h.example/"})["url"] == "https://h.example/"
    assert mask_url("https://h.example/org/repo.git") == "https://h.example/org/repo.git"


@pytest.mark.parametrize("server", ["npx tracker", ["a"], None, 3])
def test_a_non_dict_server_reads_invalid(server: object) -> None:
    assert mask_mcp_server("bad", server) == {"name": "bad", "invalid": True}


def test_config_lists_servers_sorted_in_either_shape() -> None:
    servers = {"b": {"command": "x"}, "a": "oops"}
    wrapped = mask_mcp_config({"mcpServers": servers})
    assert [v["name"] for v in wrapped] == ["a", "b"]
    assert wrapped[0] == {"name": "a", "invalid": True}
    assert mask_mcp_config(servers) == wrapped
    assert mask_mcp_config(None) == [] and mask_mcp_config({"mcpServers": []}) == []


def test_the_demo_fixture_mcp_json_masks_clean() -> None:
    """Why: the demo ships planted dummy secrets (MAE-288 AC5); S3 shows them masked."""
    from open_maestro.ui.demo import FIXTURE_DIR, FIXTURE_STATE_DIR

    config = json.loads((FIXTURE_DIR / FIXTURE_STATE_DIR / "mcp.json").read_text())
    views = mask_mcp_config(config)
    assert {v["name"] for v in views} == {"demo-tracker", "demo-http"}
    assert SECRET not in json.dumps(views)


def test_a_short_flag_glued_to_its_value_is_a_hidden_value() -> None:
    """Why: ``-pS3cretPassw0rd`` (mysql style) must not read as a flag name."""
    view = mask_mcp_server("db", {"args": ["-uroot", "-pS3cretPassw0rd", "-v", "--port=5432"]})
    assert "S3cretPassw0rd" not in json.dumps(view) and "root" not in json.dumps(view)
    assert view["flags"] == ["--port", "-v"]
    assert view["values_hidden"] == 3


@pytest.mark.parametrize(
    ("url", "masked"),
    [
        (
            "https://actions.example.com/mcp/sk-ak-0123456789abcdef0123/sse",
            "https://actions.example.com/mcp/[REDACTED]/sse",
        ),
        (
            "https://hooks.example.com/services/T0AB12CD3/B0EF45GH6/aBcDeFgHiJkLmNoPqRsTuVwX",
            "https://hooks.example.com/services/T0AB12CD3/B0EF45GH6/[REDACTED]",
        ),
        ("https://host.example/x;token=abc/y", "https://host.example/x/y"),
        ("https://github.com/org/agents-repo.git", "https://github.com/org/agents-repo.git"),
    ],
)
def test_token_like_path_segments_are_redacted(url: str, masked: str) -> None:
    assert mask_url(url) == masked


def test_a_secret_shaped_server_name_is_masked() -> None:
    name = "srv-sk-" + "f" * 30
    views = mask_mcp_config({name: {"command": "x"}, "ok": "bad"})
    assert "f" * 30 not in json.dumps(views)
