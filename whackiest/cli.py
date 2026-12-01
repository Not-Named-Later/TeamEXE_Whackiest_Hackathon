"""Command-line interface and Git hook entrypoints for wHACKiest."""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

from whackiest.commit_classifier import (
    WHACKIEST_PREFIXES,
    ClassificationResult,
    classify_staged_changes,
    format_commit_message,
    interactive_review,
)
from whackiest.hooks import _resolve_git_dir, install_hooks
from whackiest.readme_generator import generate_personalized_readme

VALID_PREFIX_RE = re.compile(
    r"^(" + "|".join(WHACKIEST_PREFIXES.keys()) + r"):\s+\S+",
    flags=re.IGNORECASE,
)


def _cached_result_file(repo_root: Path) -> Path | None:
    try:
        return _resolve_git_dir(repo_root) / "WHACKIEST_PRECOMMIT_RESULT.json"
    except FileNotFoundError:
        return None


def _cmd_classify(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    staged, result = classify_staged_changes(repo_root=repo, use_ai=not args.no_ai)
    if staged.is_empty:
        print("No staged changes found. Stage files with `git add` first.")
        return 1

    primary_msg = format_commit_message(result.primary.prefix, result.primary.description)
    print(f"Source     : {result.source}")
    print(f"Files      : {', '.join(staged.files)}")
    print(f"Suggested  : {primary_msg}")
    print(f"Confidence : {int(result.primary.confidence * 100)}% — {result.primary.reason}")
    if result.is_ambiguous:
        print(f"Ambiguous  : yes ({', '.join(result.detected_categories)})")
    for idx, alt in enumerate(result.alternatives, start=1):
        print(f"Alt [{idx}]    : {format_commit_message(alt.prefix, alt.description)} ({int(alt.confidence * 100)}%)")
    return 0


def _cmd_hook_pre_commit(args: argparse.Namespace) -> int:
    """Inspect and classify staged changes before commit; cache result for prepare-commit-msg."""
    repo = Path(args.repo).resolve()
    staged, result = classify_staged_changes(repo_root=repo, use_ai=not args.no_ai)
    if staged.is_empty:
        return 0

    primary_msg = format_commit_message(result.primary.prefix, result.primary.description)
    print(f"[wHACKiest pre-commit] Suggested ({result.source}): {primary_msg}", flush=True)
    if result.is_ambiguous:
        cats = ", ".join(result.detected_categories)
        print(f"[wHACKiest pre-commit] Multi-category diff detected: {cats}", flush=True)

    cache_file = _cached_result_file(repo)
    if cache_file is not None:
        cache_file.write_text(result.model_dump_json(), encoding="utf-8")
    return 0


def _build_commit_template(chosen_msg: str, result: ClassificationResult | None = None) -> str:
    lines = [chosen_msg, ""]
    lines.append("# --- wHACKiest Commit Classification ---")
    if result is not None:
        lines.append(f"# Source: {result.source} | Confidence: {int(result.primary.confidence * 100)}%")
        if result.is_ambiguous:
            lines.append(f"# Multi-category diff detected: {', '.join(result.detected_categories)}")
        for alt in result.alternatives:
            lines.append(f"# Alternative: {format_commit_message(alt.prefix, alt.description)}")
    lines.append("# Prefixes: " + ", ".join(WHACKIEST_PREFIXES.keys()))
    return "\n".join(lines) + "\n"


def _load_cached_result(repo_root: Path) -> ClassificationResult | None:
    cache_file = _cached_result_file(repo_root)
    if cache_file is None or not cache_file.is_file():
        return None
    try:
        raw = cache_file.read_text(encoding="utf-8")
        cache_file.unlink(missing_ok=True)
        return ClassificationResult.model_validate_json(raw)
    except Exception:
        return None


def _cmd_hook_prepare_commit_msg(args: argparse.Namespace) -> int:
    msg_file = Path(args.msg_file)
    source = (args.source or "").strip()
    repo = Path(args.repo).resolve()

    if source in {"merge", "squash", "commit"}:
        return 0

    cached_result = _load_cached_result(repo)

    if source == "message":
        current = msg_file.read_text(encoding="utf-8", errors="replace").strip()
        if VALID_PREFIX_RE.match(current):
            return 0
        result = cached_result
        if result is None:
            staged, result = classify_staged_changes(repo_root=repo, use_ai=not args.no_ai)
            if staged.is_empty:
                return 0
        suggestion = format_commit_message(result.primary.prefix, result.primary.description)
        print(f"[wHACKiest] Tip: '{current}' does not match '<prefix>: <description>'.")
        print(f"[wHACKiest] Suggested: {suggestion}")
        if os.getenv("WHACKIEST_STRICT") == "1":
            print("[wHACKiest] WHACKIEST_STRICT=1 is enabled; rejecting non-compliant message.", file=sys.stderr)
            return 1
        return 0

    result = cached_result
    if result is None:
        staged, result = classify_staged_changes(repo_root=repo, use_ai=not args.no_ai)
        if staged.is_empty:
            return 0

    chosen = interactive_review(result)
    if chosen is None:
        print("Commit cancelled by developer in wHACKiest review.", file=sys.stderr)
        return 1

    existing = msg_file.read_text(encoding="utf-8", errors="replace")
    header = _build_commit_template(chosen, result)
    msg_file.write_text(header + existing, encoding="utf-8", newline="\n")
    return 0


def _cmd_generate_readme(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    analysis, markdown, source = generate_personalized_readme(
        repo_root=repo,
        problem_statement_override=args.problem_statement,
        use_ai=not args.no_ai,
    )
    if args.write:
        target = repo / "README.md"
        target.write_text(markdown, encoding="utf-8", newline="\n")
        print(f"Wrote {target} (category={analysis.category}, source={source})")
    else:
        print(markdown)
    return 0


def _cmd_install_hooks(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    installed = install_hooks(repo, hooks_subdir=args.hooks_dir)
    for path in installed:
        print(f"Installed hook: {path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="whackiest", description="wHACKiest Git & README automation CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_cls = sub.add_parser("classify", help="Classify currently staged git changes")
    p_cls.add_argument("--repo", default=".", help="Repository path")
    p_cls.add_argument("--no-ai", action="store_true", help="Use deterministic classifier only")
    p_cls.set_defaults(func=_cmd_classify)

    p_pre = sub.add_parser("hook-pre-commit", help="Inspect & classify staged changes in pre-commit")
    p_pre.add_argument("--repo", default=".", help="Repository path")
    p_pre.add_argument("--no-ai", action="store_true", help="Disable Gemini API calls")
    p_pre.set_defaults(func=_cmd_hook_pre_commit)

    p_prep = sub.add_parser("hook-prepare-commit-msg", help="Review and populate COMMIT_EDITMSG")
    p_prep.add_argument("msg_file", help="Path to Git commit message file")
    p_prep.add_argument("source", nargs="?", default="", help="Git commit message source")
    p_prep.add_argument("--repo", default=".", help="Repository path")
    p_prep.add_argument("--no-ai", action="store_true", help="Disable Gemini API calls")
    p_prep.set_defaults(func=_cmd_hook_prepare_commit_msg)

    p_readme = sub.add_parser("generate-readme", help="Analyze repo and generate personalized README.md")
    p_readme.add_argument("--repo", default=".", help="Repository path")
    p_readme.add_argument("--problem-statement", default=None, help="Optional hackathon problem statement text")
    p_readme.add_argument("--write", action="store_true", help="Write output to README.md")
    p_readme.add_argument("--no-ai", action="store_true", help="Use deterministic generator only")
    p_readme.set_defaults(func=_cmd_generate_readme)

    p_inst = sub.add_parser("install-hooks", help="Install Git pre-commit and prepare-commit-msg hooks")
    p_inst.add_argument("--repo", default=".", help="Repository path")
    p_inst.add_argument("--hooks-dir", default=None, help="Optional hooks subdirectory (e.g. hooks)")
    p_inst.set_defaults(func=_cmd_install_hooks)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
