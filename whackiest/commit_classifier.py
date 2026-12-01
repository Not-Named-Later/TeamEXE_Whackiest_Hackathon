"""Intelligent staged-diff inspection and wHACKiest commit classification."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from pydantic import BaseModel, Field

WhackiestPrefix = Literal[
    "whack",
    "unbreak",
    "polish",
    "brainwave",
    "experiment",
    "blueprint",
    "scribble",
    "tune",
    "checkpoint",
]

WHACKIEST_PREFIXES: dict[WhackiestPrefix, str] = {
    "whack": "New features",
    "unbreak": "Bug fixes",
    "polish": "UI/UX improvements",
    "brainwave": "AI/ML implementations",
    "experiment": "Experiments and prototypes",
    "blueprint": "Architecture and refactoring",
    "scribble": "Documentation",
    "tune": "Performance improvements",
    "checkpoint": "Testing and validation",
}

DEFAULT_MODEL = os.getenv("WHACKIEST_MODEL", "gemini-2.5-flash")
MAX_DIFF_CHARS = 12_000


class CommitCandidate(BaseModel):
    prefix: WhackiestPrefix
    description: str = Field(description="Concise imperative description without prefix")
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str


class ClassificationResult(BaseModel):
    primary: CommitCandidate
    alternatives: list[CommitCandidate] = Field(default_factory=list)
    is_ambiguous: bool = False
    detected_categories: list[WhackiestPrefix] = Field(default_factory=list)
    summary: str = ""
    source: Literal["gemini", "heuristic"] = "heuristic"


@dataclass
class StagedChanges:
    files: list[str]
    statuses: dict[str, str]
    diff_text: str
    stat_text: str

    @property
    def is_empty(self) -> bool:
        return len(self.files) == 0


def load_project_env(repo_root: Path | None = None) -> None:
    """Load .env and api.env from the target repo or package parent if present."""
    search_dirs = [Path.cwd()]
    if repo_root is not None:
        search_dirs.insert(0, repo_root)
    search_dirs.append(Path(__file__).resolve().parent.parent)
    for base in search_dirs:
        for name in (".env", "api.env", "backend/.env"):
            candidate = base / name
            if candidate.is_file():
                load_dotenv(candidate, override=False)


def format_commit_message(prefix: str, description: str) -> str:
    """Normalize a commit message into '<prefix>: <description>' format."""
    clean_prefix = prefix.strip().lower()
    if clean_prefix not in WHACKIEST_PREFIXES:
        clean_prefix = "whack"
    clean_desc = re.sub(r"^[a-zA-Z_-]+:\s*", "", description.strip())
    clean_desc = re.sub(r"\s+", " ", clean_desc).rstrip(".")
    if clean_desc:
        clean_desc = clean_desc[0].lower() + clean_desc[1:]
    else:
        clean_desc = "update repository changes"
    return f"{clean_prefix}: {clean_desc}"


def _run_git(args: list[str], repo_root: Path | None = None) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(repo_root) if repo_root else None,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or f"git {' '.join(args)} failed")
    return proc.stdout


def inspect_staged_changes(repo_root: Path | None = None) -> StagedChanges:
    """Inspect staged files, git statuses, diff stats, and truncated unified diff."""
    name_status_raw = _run_git(["diff", "--cached", "--name-status"], repo_root)
    statuses: dict[str, str] = {}
    files: list[str] = []
    for line in name_status_raw.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            status_code = parts[0].strip()
            file_path = parts[-1].strip()
            statuses[file_path] = status_code
            files.append(file_path)

    stat_text = _run_git(["diff", "--cached", "--stat"], repo_root).strip()
    diff_text = _run_git(["diff", "--cached", "--unified=3"], repo_root)
    if len(diff_text) > MAX_DIFF_CHARS:
        diff_text = diff_text[:MAX_DIFF_CHARS] + "\n\n... [diff truncated for classification] ..."

    return StagedChanges(
        files=files,
        statuses=statuses,
        diff_text=diff_text,
        stat_text=stat_text,
    )


def _extract_added_lines(diff_text: str) -> list[str]:
    return [
        line[1:]
        for line in diff_text.splitlines()
        if line.startswith("+") and not line.startswith("+++")
    ]


def _extract_symbol_hint(changes: StagedChanges, prefix: WhackiestPrefix = "whack") -> str:
    added = _extract_added_lines(changes.diff_text)
    symbol_patterns = (
        re.compile(r"^\s*(?:async\s+)?def\s+([a-zA-Z_][a-zA-Z0-9_]*)"),
        re.compile(r"^\s*class\s+([a-zA-Z_][a-zA-Z0-9_]*)"),
        re.compile(r"^\s*(?:export\s+)?(?:async\s+)?function\s+([a-zA-Z_][a-zA-Z0-9_]*)"),
        re.compile(r"^\s*(?:export\s+)?const\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*="),
    )
    symbols: list[str] = []
    for line in added:
        for pat in symbol_patterns:
            m = pat.match(line)
            if m and not m.group(1).startswith("_"):
                symbols.append(m.group(1).replace("_", " "))
                break
        if len(symbols) >= 2:
            break

    if prefix != "checkpoint":
        non_test = [s for s in symbols if not s.startswith("test ")]
        if non_test:
            return " and ".join(non_test[:2])
    if symbols:
        return " and ".join(symbols[:2])

    stems = [Path(f).stem.replace("_", " ").replace("-", " ") for f in changes.files[:2]]
    return " and ".join(s for s in stems if s) or "project files"


def _build_description(prefix: WhackiestPrefix, changes: StagedChanges) -> str:
    hint = _extract_symbol_hint(changes, prefix)
    added_blob = " ".join(_extract_added_lines(changes.diff_text)).lower()

    if prefix == "unbreak":
        if "timeout" in added_blob:
            return f"resolve timeout issue in {hint}"
        if "retry" in added_blob or "fallback" in added_blob:
            return f"add error handling for {hint}"
        return f"fix issue in {hint}"
    if prefix == "polish":
        if "layout" in added_blob or "grid" in added_blob or "flex" in added_blob:
            return f"improve layout and styling in {hint}"
        return f"refine UI/UX in {hint}"
    if prefix == "brainwave":
        return f"implement AI/ML logic for {hint}"
    if prefix == "experiment":
        return f"prototype {hint}"
    if prefix == "blueprint":
        return f"refactor architecture for {hint}"
    if prefix == "scribble":
        return f"update documentation for {hint}"
    if prefix == "tune":
        if "cache" in added_blob or "lru" in added_blob:
            return f"add caching to optimize {hint}"
        return f"optimize performance in {hint}"
    if prefix == "checkpoint":
        return f"add validation tests for {hint}"

    has_new = any(s.startswith("A") for s in changes.statuses.values())
    verb = "add" if has_new else "implement"
    return f"{verb} {hint}"


def classify_heuristic(changes: StagedChanges) -> ClassificationResult:
    """Deterministic multi-category classifier used offline or as a fallback."""
    if changes.is_empty:
        empty_candidate = CommitCandidate(
            prefix="whack",
            description="update repository changes",
            confidence=0.0,
            reason="No staged changes detected.",
        )
        return ClassificationResult(
            primary=empty_candidate,
            alternatives=[],
            is_ambiguous=False,
            detected_categories=[],
            summary="No staged changes detected.",
            source="heuristic",
        )

    scores: dict[WhackiestPrefix, float] = {k: 0.0 for k in WHACKIEST_PREFIXES}
    reasons: dict[WhackiestPrefix, list[str]] = {k: [] for k in WHACKIEST_PREFIXES}

    added_text = "\n".join(_extract_added_lines(changes.diff_text)).lower()
    full_diff_lower = changes.diff_text.lower()

    for path in changes.files:
        p_low = path.lower()
        status = changes.statuses.get(path, "M")

        if any(tok in p_low for tok in ("test_", "_test.", ".spec.", ".test.", "/tests/", "tests/")):
            scores["checkpoint"] += 4.0
            reasons["checkpoint"].append(f"test file `{path}`")
        if p_low.endswith(".md") or "readme" in p_low or p_low.startswith("docs/"):
            scores["scribble"] += 4.0
            reasons["scribble"].append(f"docs file `{path}`")
        if p_low.endswith((".css", ".scss", ".html", ".svg")) or any(
            tok in p_low for tok in ("component", "ui/", "styles/", "theme", "sidepanel")
        ):
            scores["polish"] += 3.2
            reasons["polish"].append(f"UI file `{path}`")
        if any(tok in p_low for tok in ("experiment", "proto", "sandbox", "poc", ".ipynb")):
            scores["experiment"] += 3.5
            reasons["experiment"].append(f"prototype path `{path}`")
        if re.search(r"(^|[/\\._-])(ml|model|ai|rag|predict|train|llm|classifier|analyzer)([/\\._-]|$)", p_low):
            scores["brainwave"] += 2.5
            reasons["brainwave"].append(f"AI/ML module `{path}`")
        if p_low.startswith((".github/", "scripts/", "hooks/")) or p_low in {
            "pyproject.toml",
            "package.json",
            "requirements.txt",
            ".pre-commit-config.yaml",
        } or status.startswith("R"):
            scores["blueprint"] += 2.5
            reasons["blueprint"].append(f"structure/config `{path}`")
        if status.startswith("A") and scores["checkpoint"] == 0 and scores["scribble"] == 0:
            scores["whack"] += 2.2
            reasons["whack"].append(f"new file `{path}`")

    keyword_rules: list[tuple[WhackiestPrefix, tuple[str, ...], float, str]] = [
        ("unbreak", ("fix", "bug", "resolve", "timeout", "retry", "exception", "error", "crash", "fallback", "null"), 1.2, "error/bug-fix logic"),
        ("brainwave", ("torch", "tensorflow", "sklearn", "transformers", "genai", "openai", "embedding", "predict", "inference", "prompt"), 1.4, "AI/ML SDK or pipeline keywords"),
        ("polish", ("tailwind", "class=", "aria-", "animation", "hover:", "layout", "padding", "responsive", "toast", "modal"), 1.1, "UI/UX styling markup"),
        ("tune", ("cache", "lru_cache", "async", "gather", "batch", "pool", "index", "latency", "optimize", "debounce"), 1.3, "performance/concurrency patterns"),
        ("checkpoint", ("assert ", "pytest", "unittest", "expect(", "describe(", "mock", "validate"), 1.2, "assertions/test helpers"),
        ("blueprint", ("refactor", "extract", "interface", "abstract", "baseclass", "schema", "workflow", "hook"), 1.1, "architecture/refactoring signals"),
        ("experiment", ("prototype", "poc", "experimental", "trial", "ab_test"), 1.4, "experimental markers"),
        ("scribble", ("docstring", "usage:", "installation", "license", "changelog"), 1.0, "documentation terms"),
        ("whack", ("def ", "class ", "app.post", "app.get", "router", "feature", "endpoint", "login", "oauth"), 1.1, "new feature code"),
    ]

    for prefix, keywords, weight, label in keyword_rules:
        hits = sum(1 for kw in keywords if kw in added_text or kw in full_diff_lower)
        if hits:
            scores[prefix] += min(hits, 4) * weight
            reasons[prefix].append(label)

    if max(scores.values()) == 0.0:
        scores["whack"] = 1.5
        reasons["whack"].append("general functional code changes")

    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    top_prefix, top_score = ranked[0]
    total_positive = sum(v for _, v in ranked if v > 0) or 1.0

    detected = [p for p, s in ranked if s > 0 and s >= max(1.8, top_score * 0.45)]
    if top_prefix not in detected:
        detected.insert(0, top_prefix)

    is_ambiguous = len(detected) > 1

    candidates: list[CommitCandidate] = []
    for prefix, score in ranked[:3]:
        if score <= 0:
            continue
        conf = round(min(0.96, max(0.35, score / total_positive + (0.18 if not is_ambiguous else 0.05))), 2)
        why = "; ".join(dict.fromkeys(reasons[prefix])) or WHACKIEST_PREFIXES[prefix]
        candidates.append(
            CommitCandidate(
                prefix=prefix,
                description=_build_description(prefix, changes),
                confidence=conf,
                reason=why,
            )
        )

    primary = candidates[0]
    alternatives = candidates[1:]
    summary = (
        f"Multi-category changes detected ({', '.join(detected)}); primary recommendation is `{primary.prefix}`."
        if is_ambiguous
        else f"Changes clearly map to `{primary.prefix}` ({WHACKIEST_PREFIXES[primary.prefix]})."
    )

    return ClassificationResult(
        primary=primary,
        alternatives=alternatives,
        is_ambiguous=is_ambiguous,
        detected_categories=detected,
        summary=summary,
        source="heuristic",
    )


def classify_with_gemini(changes: StagedChanges) -> ClassificationResult | None:
    """Use Gemini structured output to classify staged changes, returning None if unavailable."""
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key or changes.is_empty:
        return None

    try:
        from google import genai
        from google.genai import types
    except ImportError:
        return None

    prefix_guide = "\n".join(f"- {k}: {v}" for k, v in WHACKIEST_PREFIXES.items())
    prompt = f"""
You are the wHACKiest Git Commit Classifier. Inspect the staged Git changes below and classify them
using ONLY these 9 commit prefixes:
{prefix_guide}

Rules:
1. Pick the single best `primary` prefix and a crisp, specific imperative `description`
   (e.g. "add google login", "resolve API timeout issue", "improve dashboard layout").
   Never put the prefix inside `description`.
2. If the staged diff spans multiple categories or is ambiguous, set `is_ambiguous = true`,
   list all matching prefixes in `detected_categories`, and provide 1-2 `alternatives`
   with appropriate descriptions.
3. Base the description on the actual symbols, files, and behavior changed.

Staged files & status:
{chr(10).join(f"{st}\t{f}" for f, st in changes.statuses.items())}

Diff stats:
{changes.stat_text}

Staged unified diff:
{changes.diff_text}
""".strip()

    try:
        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(
            model=DEFAULT_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=ClassificationResult,
            ),
        )
        parsed: ClassificationResult | None = response.parsed
        if parsed is None:
            return None
        parsed.source = "gemini"
        return parsed
    except Exception:
        return None


def classify_staged_changes(
    repo_root: Path | None = None,
    changes: StagedChanges | None = None,
    use_ai: bool = True,
) -> tuple[StagedChanges, ClassificationResult]:
    """Inspect staged changes (if not provided) and classify with Gemini + heuristic fallback."""
    load_project_env(repo_root)
    staged = changes if changes is not None else inspect_staged_changes(repo_root)
    if staged.is_empty:
        return staged, classify_heuristic(staged)

    if use_ai:
        ai_result = classify_with_gemini(staged)
        if ai_result is not None:
            return staged, ai_result

    return staged, classify_heuristic(staged)


def _open_tty_streams():
    """Return (input_stream, output_stream) connected to the terminal if available."""
    if os.getenv("WHACKIEST_NON_INTERACTIVE") == "1" or os.getenv("CI") == "true":
        return None, None
    if sys.stdin.isatty() and sys.stdout.isatty():
        return sys.stdin, sys.stdout
    try:
        if os.name == "nt":
            return open("CONIN$", "r", encoding="utf-8"), open("CONOUT$", "w", encoding="utf-8")
        return open("/dev/tty", "r+", encoding="utf-8"), open("/dev/tty", "w", encoding="utf-8")
    except OSError:
        return None, None


def interactive_review(result: ClassificationResult) -> str | None:
    """Allow developers to review, pick alternatives, edit, or approve a commit message."""
    tin, tout = _open_tty_streams()
    primary_msg = format_commit_message(result.primary.prefix, result.primary.description)
    if tin is None or tout is None:
        return primary_msg

    close_streams = tin is not sys.stdin
    try:
        tout.write("\n" + "=" * 60 + "\n")
        tout.write(f"wHACKiest Commit Assistant ({result.source})\n")
        tout.write("-" * 60 + "\n")
        tout.write(f"Suggested : {primary_msg}\n")
        tout.write(f"Confidence: {int(result.primary.confidence * 100)}% — {result.primary.reason}\n")
        if result.is_ambiguous:
            cats = ", ".join(result.detected_categories)
            tout.write(f"Ambiguity : Multi-category changes detected ({cats})\n")
        if result.alternatives:
            tout.write("Alternatives:\n")
            for idx, alt in enumerate(result.alternatives, start=1):
                alt_msg = format_commit_message(alt.prefix, alt.description)
                tout.write(f"  [{idx}] {alt_msg} ({int(alt.confidence * 100)}% - {alt.reason})\n")
        tout.write("-" * 60 + "\n")
        tout.write("[Enter/a] Approve  [e] Edit  [1-2] Pick alt  [c] Cancel commit\n")
        tout.write("Choice: ")
        tout.flush()

        choice = tin.readline().strip().lower()
        if choice in ("", "a", "approve", "y", "yes"):
            return primary_msg
        if choice in ("c", "cancel", "q", "quit"):
            return None
        if choice.isdigit():
            alt_idx = int(choice) - 1
            if 0 <= alt_idx < len(result.alternatives):
                picked = result.alternatives[alt_idx]
                return format_commit_message(picked.prefix, picked.description)
        if choice in ("e", "edit"):
            tout.write(f"Allowed prefixes: {', '.join(WHACKIEST_PREFIXES)}\n")
            tout.write("Enter commit message (<prefix>: <description>): ")
            tout.flush()
            custom = tin.readline().strip()
            if not custom:
                return primary_msg
            if ":" in custom:
                p, d = custom.split(":", 1)
                if p.strip().lower() in WHACKIEST_PREFIXES:
                    return format_commit_message(p, d)
            tout.write(f"Prefix missing/unknown — keeping `{result.primary.prefix}`.\n")
            tout.flush()
            return format_commit_message(result.primary.prefix, custom)
        return primary_msg
    finally:
        if close_streams:
            tin.close()
            tout.close()
