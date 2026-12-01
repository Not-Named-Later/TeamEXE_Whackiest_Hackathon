"""Git hook installer for wHACKiest pre-commit & prepare-commit-msg automation."""

from __future__ import annotations

import stat
import sys
from pathlib import Path

PRE_COMMIT_TEMPLATE = """#!/bin/sh
# Installed by wHACKiest — Inspect & classify staged changes
"{python}" -m whackiest.cli hook-pre-commit
"""

PREPARE_COMMIT_MSG_TEMPLATE = """#!/bin/sh
# Installed by wHACKiest — Populate & review wHACKiest commit message
"{python}" -m whackiest.cli hook-prepare-commit-msg "$1" "$2"
"""


def _resolve_git_dir(repo_root: Path) -> Path:
    git_entry = repo_root / ".git"
    if git_entry.is_dir():
        return git_entry
    if git_entry.is_file():
        content = git_entry.read_text(encoding="utf-8", errors="replace").strip()
        if content.startswith("gitdir:"):
            target = content.split(":", 1)[1].strip()
            p = Path(target)
            return p if p.is_absolute() else (repo_root / p).resolve()
    raise FileNotFoundError(f"No .git directory found at {repo_root}")


def _write_executable_hook(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")
    try:
        mode = path.stat().st_mode
        path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except OSError:
        pass


def install_hooks(repo_root: Path, python_executable: str | None = None, hooks_subdir: str | None = None) -> list[Path]:
    """Install pre-commit and prepare-commit-msg hooks into .git/hooks or a custom hooks dir."""
    repo_root = repo_root.resolve()
    hooks_dir = (repo_root / hooks_subdir) if hooks_subdir else (_resolve_git_dir(repo_root) / "hooks")
    py_exe = (python_executable or sys.executable).replace("\\", "/")

    pre_commit_path = hooks_dir / "pre-commit"
    prepare_msg_path = hooks_dir / "prepare-commit-msg"

    _write_executable_hook(pre_commit_path, PRE_COMMIT_TEMPLATE.format(python=py_exe))
    _write_executable_hook(prepare_msg_path, PREPARE_COMMIT_MSG_TEMPLATE.format(python=py_exe))
    return [pre_commit_path, prepare_msg_path]
