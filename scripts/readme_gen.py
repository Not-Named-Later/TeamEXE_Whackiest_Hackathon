#!/usr/bin/env python3
"""Generate/update README.md tailored to the project's category.

Inputs: PROBLEM_STATEMENT.md (the hackathon problem), repo tree, manifests,
code samples, and the existing README (preserved where relevant).
Needs ANTHROPIC_API_KEY.
"""
import json, os, pathlib, sys, urllib.request

SKIP = {".git", "node_modules", "venv", ".venv", "__pycache__", "dist", "build", ".github"}
MANIFESTS = ["package.json", "requirements.txt", "pyproject.toml", "pom.xml", "go.mod",
             "Cargo.toml", "Dockerfile", "docker-compose.yml", ".env.example"]
CODE_EXT = {".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".go", ".rs", ".c", ".cpp", ".ipynb", ".kt", ".dart"}


def read(path, limit):
    try:
        return pathlib.Path(path).read_text(errors="ignore")[:limit]
    except Exception:
        return ""


def repo_files():
    return [p for p in sorted(pathlib.Path(".").rglob("*"))
            if p.is_file() and not any(part in SKIP for part in p.parts)]


def build_context():
    files = repo_files()
    tree = "\n".join(str(p) for p in files[:200])
    manifests = "\n\n".join(f"## {m}\n{read(m, 3000)}" for m in MANIFESTS if pathlib.Path(m).exists())
    code = [p for p in files if p.suffix in CODE_EXT][:10]
    samples = "\n\n".join(f"## {p}\n{read(p, 1800)}" for p in code)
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


def main():
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        sys.exit("ANTHROPIC_API_KEY not set")
    body = json.dumps({"model": os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-5-5"),
                       "max_tokens": 4000,
                       "messages": [{"role": "user", "content": PROMPT + build_context()}]}).encode()
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages", data=body,
        headers={"x-api-key": key, "anthropic-version": "2023-06-01",
                 "content-type": "application/json"})
    text = json.load(urllib.request.urlopen(req, timeout=120))["content"][0]["text"].strip()
    pathlib.Path("README.md").write_text(text + "\n")
    print("README.md updated")


if __name__ == "__main__":
    main()
