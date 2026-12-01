"""Repository analyzer and adaptive personalized README generator."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from whackiest.commit_classifier import DEFAULT_MODEL, load_project_env

ProjectCategory = Literal[
    "ai_ml",
    "fintech",
    "web_app",
    "dev_tool",
    "browser_extension",
    "general",
]

IGNORED_DIRS = {
    ".git",
    "__pycache__",
    "node_modules",
    ".venv",
    "venv",
    "dist",
    "build",
    ".mypy_cache",
    ".pytest_cache",
}

PROBLEM_FILES = (
    "PROBLEM_STATEMENT.md",
    "HACKATHON.md",
    "CHALLENGE.md",
    "problem_statement.txt",
)

PRESERVE_SECTION_KEYWORDS = (
    "team",
    "contributor",
    "author",
    "demo",
    "screenshot",
    "video",
    "license",
    "acknowledg",
    "citation",
    "sponsor",
)

CATEGORY_BLUEPRINTS: dict[ProjectCategory, list[str]] = {
    "ai_ml": [
        "Problem & Purpose",
        "Models & AI Pipeline",
        "Datasets & Input Signals",
        "Evaluation Metrics & Validation",
        "Tech Stack",
        "Setup & Usage",
    ],
    "fintech": [
        "Financial Use Case",
        "Transaction Workflows",
        "Security & Compliance Considerations",
        "Tech Stack",
        "Setup & Usage",
    ],
    "web_app": [
        "Overview",
        "Key Features",
        "System Architecture",
        "Tech Stack",
        "Installation & Usage",
    ],
    "dev_tool": [
        "Overview & Problem Solved",
        "Key Capabilities",
        "Installation & Hook Setup",
        "Commands & GitHub Actions Integration",
        "Project Structure",
    ],
    "browser_extension": [
        "Overview",
        "Key Features",
        "Extension & Backend Architecture",
        "Tech Stack",
        "Installation & Usage",
        "Developer Workflow (Git Hooks & Actions)",
    ],
    "general": [
        "Overview",
        "Key Functionalities",
        "Tech Stack",
        "Project Structure",
        "Setup & Usage",
    ],
}


@dataclass
class ProjectAnalysis:
    repo_name: str
    category: ProjectCategory
    technologies: list[str] = field(default_factory=list)
    functionalities: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    manifests: dict[str, str] = field(default_factory=dict)
    workflows: list[str] = field(default_factory=list)
    problem_statement: str = ""
    existing_readme: str = ""
    preserved_sections: list[tuple[str, str]] = field(default_factory=list)
    preserved_blocks: list[str] = field(default_factory=list)
    code_highlights: list[str] = field(default_factory=list)


def _walk_repo_files(repo_root: Path, max_files: int = 160) -> list[str]:
    collected: list[str] = []
    for root, dirs, files in os.walk(repo_root):
        dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS and not d.startswith(".pytest"))
        for fname in sorted(files):
            rel = (Path(root) / fname).relative_to(repo_root).as_posix()
            collected.append(rel)
            if len(collected) >= max_files:
                return collected
    return collected


def _read_text_safe(path: Path, max_chars: int = 8000) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[:max_chars]
    except OSError:
        return ""


def _parse_existing_readme(existing: str) -> tuple[list[str], list[tuple[str, str]]]:
    """Extract explicit preserve blocks and custom human-authored sections."""
    if not existing.strip():
        return [], []

    blocks = re.findall(
        r"<!--\s*whackiest:preserve\s*-->(.*?)<!--\s*/whackiest:preserve\s*-->",
        existing,
        flags=re.DOTALL | re.IGNORECASE,
    )
    preserved_blocks = [b.strip() for b in blocks if b.strip()]

    preserved_sections: list[tuple[str, str]] = []
    matches = list(re.finditer(r"^##\s+(.+)$", existing, flags=re.MULTILINE))
    for i, m in enumerate(matches):
        heading = m.group(1).strip()
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(existing)
        body = existing[start:end].strip()
        h_low = heading.lower()
        if any(kw in h_low for kw in PRESERVE_SECTION_KEYWORDS) and body:
            preserved_sections.append((heading, body))

    return preserved_blocks, preserved_sections


def _detect_technologies(files: list[str], manifests: dict[str, str], code_blob: str) -> list[str]:
    tech: list[str] = []
    manifest_blob = "\n".join(manifests.values()).lower()
    files_blob = "\n".join(files).lower()
    code_lower = code_blob.lower()

    def has_import(pkg: str) -> bool:
        return bool(re.search(rf"^\s*(?:import|from)\s+{re.escape(pkg)}\b", code_lower, re.MULTILINE))

    checks: list[tuple[str, bool]] = [
        ("Chrome Extension (Manifest V3)", "manifest.json" in manifests and "manifest_version" in manifest_blob),
        ("Python", any(f.endswith(".py") for f in files) or "requirements.txt" in manifests or "pyproject.toml" in manifests),
        ("TypeScript / JavaScript", any(f.endswith((".ts", ".tsx", ".js", ".jsx")) for f in files) or "package.json" in manifests),
        ("FastAPI", "fastapi" in manifest_blob or has_import("fastapi")),
        ("Flask / Django", any(k in manifest_blob for k in ("flask", "django")) or has_import("flask") or has_import("django")),
        ("React / Next.js", any(k in manifest_blob for k in ('"react"', '"next"', '"vite"'))),
        ("Tailwind CSS", "tailwind" in manifest_blob or "cdn.tailwindcss.com" in code_lower),
        ("Google Gemini API", "google-genai" in manifest_blob or has_import("google")),
        ("ElevenLabs TTS", "elevenlabs" in manifest_blob or has_import("elevenlabs")),
        ("PyTorch / TensorFlow", any(k in manifest_blob for k in ("torch", "tensorflow", "keras")) or has_import("torch") or has_import("tensorflow")),
        ("scikit-learn / HuggingFace", any(k in manifest_blob for k in ("scikit-learn", "sklearn", "transformers")) or has_import("sklearn") or has_import("transformers")),
        ("Git Hooks & pre-commit", ".pre-commit-config.yaml" in files or any(f.startswith("hooks/") for f in files)),
        ("GitHub Actions", any(f.startswith(".github/workflows/") for f in files)),
        ("Docker", any(Path(f).name.lower().startswith("dockerfile") for f in files)),
        ("Stripe / Payments", "stripe" in manifest_blob or "razorpay" in manifest_blob or has_import("stripe")),
    ]
    for label, matched in checks:
        if matched:
            tech.append(label)
    return tech


def _detect_category(
    files: list[str],
    manifests: dict[str, str],
    problem_statement: str,
    code_blob: str,
) -> ProjectCategory:
    scores: dict[ProjectCategory, int] = {
        "ai_ml": 0,
        "fintech": 0,
        "web_app": 0,
        "dev_tool": 0,
        "browser_extension": 0,
        "general": 1,
    }
    text = f"{problem_statement}\n{code_blob}\n{' '.join(manifests.values())}".lower()
    files_text = " ".join(files).lower()

    if "manifest.json" in files_text and any(k in text for k in ("chrome", "sidepanel", "side_panel", "content_scripts")):
        scores["browser_extension"] += 9
    if any(k in text for k in ("pre-commit", "git hook", "github action", "cli", "commit classification", "readme generator")):
        scores["dev_tool"] += 6
    if any(k in text for k in ("dataset", "evaluation metric", "f1", "accuracy", "rmse", "pytorch", "tensorflow", "scikit-learn", "train", "neural", "llm", "rag")):
        scores["ai_ml"] += 5
    if any(k in text for k in ("payment", "transaction", "fintech", "invoice", "ledger", "kyc", "fraud", "stripe", "upi", "wallet", "banking")):
        scores["fintech"] += 6
    if any(k in text for k in ("react", "next.js", "fastapi", "express", "dashboard", "frontend", "html", "tailwind", "api")):
        scores["web_app"] += 4

    if scores["dev_tool"] >= 6 and scores["browser_extension"] < 8 and "commit" in text and "github action" in text:
        return "dev_tool"
    return max(scores.items(), key=lambda kv: kv[1])[0]


def _extract_code_highlights(repo_root: Path, files: list[str]) -> tuple[list[str], str]:
    highlights: list[str] = []
    snippets: list[str] = []
    source_exts = {".py", ".ts", ".tsx", ".js", ".jsx", ".html", ".yml", ".yaml", ".md"}

    app_files = [f for f in files if not f.startswith(("whackiest/", "tests/"))] or files
    for rel in app_files:
        p = repo_root / rel
        if p.suffix.lower() not in source_exts:
            continue
        if rel.lower() in {"readme.md", "api.env"} or rel.startswith("api."):
            continue
        content = _read_text_safe(p, max_chars=5000)
        if not content:
            continue
        snippets.append(f"--- {rel} ---\n{content[:3500]}")

        for line in content.splitlines():
            stripped = line.strip()
            if stripped.startswith(("@app.", "@router.", "def ", "async def ", "class ", "on:")):
                highlights.append(f"`{rel}`: {stripped[:90]}")
                if len(highlights) >= 20:
                    break
        if len(snippets) >= 14:
            break

    return highlights, "\n\n".join(snippets)


def analyze_repository(
    repo_root: Path,
    problem_statement_override: str | None = None,
) -> ProjectAnalysis:
    """Scan repository structure, problem statement, dependencies, and existing README."""
    repo_root = repo_root.resolve()
    files = _walk_repo_files(repo_root)

    manifests: dict[str, str] = {}
    for m_name in (
        "requirements.txt",
        "pyproject.toml",
        "package.json",
        "manifest.json",
        "Cargo.toml",
        "go.mod",
        ".pre-commit-config.yaml",
    ):
        m_path = repo_root / m_name
        if m_path.is_file():
            manifests[m_name] = _read_text_safe(m_path, 3000)

    workflows = [f for f in files if f.startswith(".github/workflows/") and f.endswith((".yml", ".yaml"))]
    for wf in workflows[:4]:
        manifests[wf] = _read_text_safe(repo_root / wf, 2500)

    problem_statement = (problem_statement_override or os.getenv("WHACKIEST_PROBLEM_STATEMENT", "")).strip()
    if not problem_statement:
        for p_name in PROBLEM_FILES:
            p_path = repo_root / p_name
            if p_path.is_file():
                problem_statement = _read_text_safe(p_path, 6000).strip()
                if problem_statement:
                    break

    manifest_desc = ""
    manifest_name = ""
    if "manifest.json" in manifests:
        try:
            m_data = json.loads(manifests["manifest.json"])
            manifest_name = str(m_data.get("name", "")).strip()
            manifest_desc = str(m_data.get("description", "")).strip()
        except ValueError:
            pass

    existing_readme = ""
    readme_path = repo_root / "README.md"
    if readme_path.is_file():
        existing_readme = _read_text_safe(readme_path, 10_000)

    preserved_blocks, preserved_sections = _parse_existing_readme(existing_readme)
    highlights, code_blob = _extract_code_highlights(repo_root, files)

    tech = _detect_technologies(files, manifests, code_blob)
    category = _detect_category(files, manifests, problem_statement, code_blob)

    functionalities: list[str] = []
    if manifest_desc:
        functionalities.append(manifest_desc)
    if "fastapi" in code_blob.lower():
        endpoints = sorted(set(re.findall(r'@app\.(?:get|post|put|delete)\("([^"]+)"', code_blob)))
        if endpoints:
            functionalities.append(f"FastAPI backend exposing {', '.join(f'`{e}`' for e in endpoints)} endpoints")
        else:
            functionalities.append("FastAPI backend service for asynchronous API processing")
    if "arctic-shift" in code_blob.lower() or "reddit" in code_blob.lower():
        functionalities.append("Live Reddit evidence retrieval and quality filtering")
    if "elevenlabs" in code_blob.lower():
        functionalities.append("Spoken voice brief synthesis via ElevenLabs TTS")
    if "prepare-commit-msg" in "\n".join(files) or "whackiest/commit_classifier.py" in files:
        functionalities.append("wHACKiest Git hook commit classification (`<prefix>: <description>`)")
    if workflows:
        functionalities.append(f"GitHub Actions automation ({', '.join(Path(w).name for w in workflows)})")
    if not functionalities and highlights:
        functionalities = [f"Core implementation across {len(files)} repository files"]

    display_name = manifest_name or repo_root.name
    if not problem_statement and manifest_desc:
        problem_statement = manifest_desc

    return ProjectAnalysis(
        repo_name=display_name,
        category=category,
        technologies=tech,
        functionalities=functionalities,
        files=files,
        manifests=manifests,
        workflows=workflows,
        problem_statement=problem_statement,
        existing_readme=existing_readme,
        preserved_sections=preserved_sections,
        preserved_blocks=preserved_blocks,
        code_highlights=highlights,
    )


def _merge_preserved_sections(markdown: str, analysis: ProjectAnalysis) -> str:
    """Ensure preserved blocks and custom human sections are not lost."""
    out = markdown.rstrip() + "\n"

    for block in analysis.preserved_blocks:
        if block not in out:
            out += f"\n<!-- whackiest:preserve -->\n{block}\n<!-- /whackiest:preserve -->\n"

    existing_headings = {h.strip().lower() for h in re.findall(r"^##\s+(.+)$", out, flags=re.MULTILINE)}
    for heading, body in analysis.preserved_sections:
        if heading.strip().lower() not in existing_headings:
            out += f"\n## {heading}\n\n{body}\n"

    return out


def _render_deterministic_readme(analysis: ProjectAnalysis) -> str:
    """Build an adaptive, repository-specific README without external API calls."""
    sections = CATEGORY_BLUEPRINTS.get(analysis.category, CATEGORY_BLUEPRINTS["general"])
    tech_bullets = "\n".join(f"- **{t}**" for t in analysis.technologies) or "- Python / Standard Library"
    func_bullets = "\n".join(f"- {f}" for f in analysis.functionalities) or "- Repository modules documented below"
    top_files = "\n".join(f"- `{f}`" for f in analysis.files[:20] if not f.startswith("api."))

    problem_excerpt = ""
    if analysis.problem_statement:
        lines = [ln.strip() for ln in analysis.problem_statement.splitlines() if ln.strip()]
        problem_excerpt = " ".join(lines[:4])[:480]

    lines_out: list[str] = [f"# {analysis.repo_name}", ""]
    if problem_excerpt:
        lines_out.extend([problem_excerpt, ""])

    for sec in sections:
        lines_out.append(f"## {sec}")
        lines_out.append("")
        s_low = sec.lower()

        if "tech stack" in s_low:
            lines_out.append(tech_bullets)
        elif "structure" in s_low:
            lines_out.append(top_files or "- Repository root files")
        elif "model" in s_low or "pipeline" in s_low:
            lines_out.append(func_bullets)
            if analysis.code_highlights:
                lines_out.append("\nKey modules & symbols:\n" + "\n".join(f"- {h}" for h in analysis.code_highlights[:6]))
        elif "dataset" in s_low or "metric" in s_low:
            lines_out.append("- Inputs and evaluation signals derived from repository code and validation scripts.")
            if analysis.code_highlights:
                lines_out.extend(f"- {h}" for h in analysis.code_highlights[:4])
        elif "security" in s_low or "compliance" in s_low:
            lines_out.append(
                "- Never commit `.env` / `api.env` secrets; load credentials via environment variables or GitHub Secrets.\n"
                "- Validate transaction inputs and enforce server-side checks before settlement."
            )
        elif "architecture" in s_low:
            lines_out.append("Repository modules and entrypoints:")
            lines_out.append("")
            lines_out.append(top_files)
            if analysis.code_highlights:
                lines_out.append("\nKey backend & extension functions:\n" + "\n".join(f"- {h}" for h in analysis.code_highlights[:8]))
        elif "overview" in s_low or "purpose" in s_low or "use case" in s_low:
            lines_out.append(
                problem_excerpt
                or f"`{analysis.repo_name}` is categorized as a `{analysis.category}` project built with {', '.join(analysis.technologies[:4]) or 'modern tooling'}."
            )
        elif "workflow" in s_low or "command" in s_low or "hook" in s_low or "integration" in s_low:
            if analysis.workflows:
                lines_out.append("Configured GitHub Actions workflows:")
                for wf in analysis.workflows:
                    lines_out.append(f"- `{wf}`")
                lines_out.append("")
            lines_out.append(
                "```bash\n"
                "git config core.hooksPath hooks\n"
                "python -m whackiest.cli classify\n"
                "python -m whackiest.cli generate-readme --repo . --write\n"
                "```"
            )
        elif "install" in s_low or "setup" in s_low or "usage" in s_low:
            cmds: list[str] = []
            if "requirements.txt" in analysis.manifests:
                cmds.append("pip install -r requirements.txt")
            if "main.py" in analysis.files and "fastapi" in "\n".join(analysis.manifests.values()).lower():
                cmds.append("uvicorn main:app --reload --port 8000")
            if "package.json" in analysis.manifests:
                cmds.append("npm install")
            if cmds:
                lines_out.append("```bash\n" + "\n".join(cmds) + "\n```")
            if "manifest.json" in analysis.manifests:
                lines_out.append(
                    "\nTo load the Chrome Extension:\n"
                    "1. Open `chrome://extensions` and enable **Developer mode**.\n"
                    "2. Click **Load unpacked** and select this repository folder."
                )
        else:
            lines_out.append(func_bullets)

        lines_out.append("")

    return _merge_preserved_sections("\n".join(lines_out), analysis)


def generate_personalized_readme(
    repo_root: Path,
    problem_statement_override: str | None = None,
    use_ai: bool = True,
) -> tuple[ProjectAnalysis, str, str]:
    """Analyze a repository and produce an adapted, personalized README.md."""
    load_project_env(repo_root)
    analysis = analyze_repository(repo_root, problem_statement_override=problem_statement_override)

    api_key = os.getenv("GEMINI_API_KEY")
    if use_ai and api_key:
        try:
            from google import genai

            blueprint = CATEGORY_BLUEPRINTS.get(analysis.category, CATEGORY_BLUEPRINTS["general"])
            manifests_text = "\n\n".join(
                f"### {name}\n```\n{body[:1500]}\n```"
                for name, body in analysis.manifests.items()
            )
            prompt = f"""
You are an expert technical writer generating a personalized README.md for `{analysis.repo_name}`.

Detected Project Category: {analysis.category}
Recommended Adaptive Sections: {', '.join(blueprint)}
Detected Technologies: {', '.join(analysis.technologies) or 'Unknown'}
Detected Functionalities:
{chr(10).join('- ' + f for f in analysis.functionalities)}

Hackathon Problem Statement / Project Context:
{analysis.problem_statement or 'Infer from repository files and manifests.'}

Repository Files:
{chr(10).join('- ' + f for f in analysis.files[:80])}

Code Highlights:
{chr(10).join(analysis.code_highlights[:16]) or 'None extracted'}

Manifests & Workflows:
{manifests_text or 'None'}

Existing README.md (preserve relevant existing custom info such as team credits, badges, licenses, demos, or <!-- whackiest:preserve --> blocks, and avoid generic boilerplate):
{analysis.existing_readme[:4000] or 'No existing README.md'}

Requirements:
1. Tailor sections specifically to this project's category ({analysis.category}) and actual files/commands.
2. Do NOT invent files, commands, or metrics not evidenced above.
3. Preserve valuable custom sections from Existing README.md if present.
4. Output ONLY clean Markdown for README.md (no outer code fence).
""".strip()

            client = genai.Client(api_key=api_key)
            response = client.models.generate_content(
                model=DEFAULT_MODEL,
                contents=prompt,
            )
            text = (response.text or "").strip()
            if text.startswith("```markdown"):
                text = text[len("```markdown"):].strip()
            if text.startswith("```"):
                text = text[3:].strip()
            if text.endswith("```"):
                text = text[:-3].strip()
            if len(text) > 120 and text.lstrip().startswith("#"):
                return analysis, _merge_preserved_sections(text, analysis), "gemini"
        except Exception:
            pass

    return analysis, _render_deterministic_readme(analysis), "heuristic"
