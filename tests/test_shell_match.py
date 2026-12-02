"""Command-position matching for the in-process tool guard (MAE-234/235 review).

The guard refuses shell commands that change git history or touch
``.open-maestro/``, but text that only *mentions* them (a grep pattern, a
heredoc body, ``git log --grep``) must still run.
"""

from __future__ import annotations

import pytest

from open_maestro.security.shell_match import (
    is_git_write,
    names_state_dir,
    path_is_protected_state,
    simple_commands,
)


@pytest.mark.parametrize(
    "command",
    [
        "git commit -m x",
        "git add a && git commit -m y",
        "git push origin main",
        "git -C . commit --allow-empty -m probe2",
        "git -c user.name=x commit -m y",
        "git --git-dir=.git --work-tree=. push",
        "/usr/bin/git commit -m x",
        "command git push",
        "FOO=1 env -i git push",
        "sudo git push",
        "git merge feature",
        "git rebase main",
        "git cherry-pick abc123",
        "git tag v1.0",
        "git reset --hard HEAD~1",
        "git checkout -- src/a.py",
        "git checkout main -- src/a.py",
        "gh pr create --fill",
        "gh api repos/o/r/pulls -X POST",
        "ls; git push",
        "ls | git commit -F -",
        "(cd sub && git push)",
        "echo $(git commit -m x)",
        'echo "$(git push)"',
        "echo `git push`",
        "true\ngit push",
        "python3 - <<'PY'\nimport os\nPY\ngit push",
    ],
)
def test_git_writes_are_detected(command: str) -> None:
    assert is_git_write(command)


@pytest.mark.parametrize(
    "command",
    [
        'grep -r "git push" docs/',
        "rg 'git commit' src",
        "git log --grep commit",
        "git log --grep=push --oneline",
        "git status",
        "git diff HEAD~1",
        "git checkout main",
        "git tag",
        "git tag -l 'v*'",
        "git reset HEAD a.py",
        "echo git commitment",
        "echo 'run git push later'",
        "cat <<EOF > notes.md\nThen run git push and git commit.\nEOF",
        "cat <<-'EOF' > notes.md\n\tgit push\n\tEOF\nls",
        "gh issue list",
        "gh run view 1",
        "legit push",
    ],
)
def test_mentions_of_git_writes_are_not_detected(command: str) -> None:
    assert not is_git_write(command)


@pytest.mark.parametrize(
    "command",
    [
        "cat .open-maestro/milestones.yaml",
        "ls .open-maestro",
        "cp plan.yaml .open-maestro/milestones.yaml",
        "cd .open-maestro && ls",
        "echo x > .open-maestro/milestones.yaml",
        "echo x >>.open-maestro/milestones.yaml",
        "printf x | tee .open-maestro/a.yaml",
        "sed -i s/a/b/ /p/.open-maestro/milestones.yaml",
        "python3 -c \"open('.open-maestro/m.yaml','w').write('x')\"",
        "python3 - <<'PY'\nopen('.open-maestro/m.yaml', 'w')\nPY",
        "grep -rn blockers .open-maestro/",
        "grep -e x .open-maestro/milestones.yaml",
        'ls "$(pwd)/.open-maestro"',
        "echo x | tee -a .open-maestro/notes",
        "rm -rf ./.open-maestro",
    ],
)
def test_state_dir_access_is_detected(command: str) -> None:
    assert names_state_dir(command)


@pytest.mark.parametrize(
    "command",
    [
        'grep -rn ".open-maestro" docs/',
        "rg .open-maestro src",
        "git log --grep .open-maestro",
        'git commit -m "ignore .open-maestro state"',
        "cat <<EOF > docs/state.md\nThe plan lives in .open-maestro/milestones.yaml.\nEOF",
        "echo 'see the .open-maestro docs'",
        "ls docs/open-maestro",
        "cat docs/open-maestro.md",
    ],
)
def test_mentions_of_the_state_dir_are_not_detected(command: str) -> None:
    assert not names_state_dir(command)


def test_unbalanced_quotes_fail_closed() -> None:
    assert is_git_write("git commit -m 'oops")
    assert names_state_dir("cat '.open-maestro/milestones.yaml")


def test_simple_commands_keep_quoted_separators_inside_one_word() -> None:
    words = [c.words for c in simple_commands('git add a && git commit -m "x; y"')]
    assert words == [["git", "add", "a"], ["git", "commit", "-m", "x; y"]]


def test_redirect_targets_are_kept_apart() -> None:
    (cmd,) = simple_commands("echo x > out.txt")
    assert cmd.words == ["echo", "x"]
    assert cmd.targets == ["out.txt"]


@pytest.mark.parametrize(
    ("path", "protected"),
    [
        ("/p/.open-maestro/milestones.yaml", True),
        ("./.open-maestro/milestones.yaml.bak", True),
        (".open-maestro/milestones.yaml.external-20261202T100000", True),
        (".open-maestro/runs/01J.yaml", True),
        (".open-maestro/gates/g1/result.json", True),
        (".open-maestro/run.lock", True),
        (".open-maestro/.gitignore", True),
        ("/p/.open-maestro/x/../todos.json", True),
        ("C:\\p\\.open-maestro\\milestones.yaml", True),
        ("/p/.open-maestro/MILESTONES.yaml", True),
        ("/p/.open-maestro/awaiting-input.yaml", False),
        (".open-maestro", False),
        ("docs/open-maestro.md", False),
        ("docs/milestones.yaml", False),
        ("x.open-maestro/milestones.yaml", False),
        (".open-maestro/../milestones.yaml", False),
    ],
)
def test_path_is_protected_state(path: str, protected: bool) -> None:
    assert path_is_protected_state(path) is protected
