#!/usr/bin/env python3
"""Generate/update README.md tailored to the project's category."""
import json, os, pathlib, sys, time, urllib.error, urllib.request

SKIP = {".git", "node_modules", "venv", ".venv", "__pycache__", "dist", "build", ".github"}
MANIFESTS = ["package.json", "requirements.txt", "pyproject.toml", "pom.xml", "go.mod",
             "Cargo.toml", "Dockerfile", "docker-compose.yml", ".env.example"]
CODE_EXT = {".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".go", ".rs", ".c", ".cpp", ".ipynb", ".kt", ".dart"}


def read(path, limit):
    try:
        return pathlib.Path(path).read_text(encoding="utf-8", errors="ignore")[:limit]
    except Exception:
        return ""


def repo_files():
    return [p for p in sorted(pathlib.Path(".").rglob("*"))
            if p.is_file() and not any(part in SKIP for part in p.parts)]


def build_context():
    files = repo_files()
    tree = "\n".join(str(p).replace("\\", "/") for p in files[:200])
    manifests = "\n\n".join(f"## {m}\n{read(m, 3000)}" for m in MANIFESTS if pathlib.Path(m).exists())
    code = [p for p in files if p.suffix in CODE_EXT][:10]
    samples = "\n\n".join(f"## {str(p).replace(chr(92), '/')}\n{read(p, 1800)}" for p in code)
    return (f"# PROBLEM STATEMENT\n{read('PROBLEM_STATEMENT.md', 6000) or '(not provided)'}\n\n"
            f"# FILE TREE\n{tree}\n\n# MANIFESTS\n{manifests}\n\n# CODE SAMPLES\n{samples}\n\n"
            f"# EXISTING README\n{read('README.md', 8000) or '(none)'}")


PROMPT = """You write READMEs for hackathon projects. Using ONLY the context below:

1. Decide the project category: AI/ML, fintech, web app, developer tool, mobile app, data/analytics, IoT/hardware, or other.
2. Pick sections that fit THAT category, e.g.
  - AI/ML: problem, approach, models, datasets, evaluation metrics, results, how to run inference/training
  - fintech: financial use case, transaction workflow, security & compliance, architecture, setup
  - web app: features, architecture, tech stack, installation, usage
  - developer tool: what it does, installation, commands, integrations/config, examples
3. Keep valuable existing content (team name, demo links, screenshots, badges, accurate sections).
4. Never invent features, metrics, URLs or team members. If something is unknown, omit it.
5. Open with a one-paragraph description of what the project does and why, tied to the problem statement.
Output only the final README markdown.

CONTEXT:
"""


def call_gemini(key, body):
    preferred = os.environ.get("GEMINI_MODEL", "gemini-3.8-flash")
    models = list(dict.fromkeys([preferred, "gemini-3.8-flash-lite", "gemini-2.5-flash"]))

    for model in models:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        for attempt in range(1, 4):
            req = urllib.request.Request(
                url,
                data=body,
                headers={"x-goog-api-key": key, "content-type": "application/json"},
            )
            try:
                with urllib.request.urlopen(req, timeout=120) as resp:
                    print(f"Generated README using {model}", flush=True)
                    data = json.load(resp)
                    return data["candidates"][0]["content"]["parts"][0]["text"].strip()
            except urllib.error.HTTPError as e:
                if e.code in (429, 500, 502, 503, 504) and attempt < 3:
                    wait = attempt * 8
                    print(f"{model} returned HTTP {e.code}, retrying in {wait}s ({attempt}/3)...", flush=True)
                    time.sleep(wait)
                else:
                    print(f"Switching away from {model} (HTTP {e.code})...", flush=True)
                    break
    return None


def fallback_readme():
    files = [str(p).replace("\\", "/") for p in repo_files()]
    problem = read("PROBLEM_STATEMENT.md", 2000).strip()
    existing = read("README.md", 4000).strip()
    tree_block = "\n".join(f"- `{f}`" for f in files[:30])
    intro = problem.splitlines()[0].lstrip("# ").strip() if problem else "Automated developer workflow and repository documentation tool."
    return (f"# {pathlib.Path.cwd().name}\n\n{intro}\n\n"
            f"## Project Structure\n{tree_block}\n\n"
            f"## Setup & Usage\n1. Configure `GEMINI_API_KEY` in your local environment and GitHub Repository Secrets.\n"
            f"2. Enable local hooks via `git config core.hooksPath hooks`.\n"
            f"3. Push changes to trigger automatic README updates.\n"
            + (f"\n## Existing Notes\n{existing}\n" if existing and "# Project Structure" not in existing else ""))


def main():
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        sys.exit("GEMINI_API_KEY not set")
    body = json.dumps({"contents": [{"parts": [{"text": PROMPT + build_context()}]}],
                       "generationConfig": {"maxOutputTokens": 8000, "temperature": 0.3}}).encode("utf-8")
    text = call_gemini(key, body)
    if text:
        if text.startswith("```"):
            text = text.strip("`").removeprefix("markdown").strip()
    else:
        print("All Gemini models returned 503/429; using structured repo fallback.", flush=True)
        text = fallback_readme()
    pathlib.Path("README.md").write_text(text + "\n", encoding="utf-8")
    print("README.md updated", flush=True)


if __name__ == "__main__":
    main()