# TeamEXE_Whackiest_Hackathon

Automated developer workflow and repository documentation tool.

## Project Structure
- ` (2).gitignore`
- `.githooks/commit-msg`
- `.githooks/prepare-commit-msg`
- `.gitignore`
- `.pre-commit-config.yaml`
- `backend/analyzer.py`
- `backend/filter.py`
- `backend/main.py`
- `backend/requirements.txt`
- `backend/retriever.py`
- `backend/schemas.py`
- `demo_page.html`
- `extension/background.js`
- `extension/content.js`
- `extension/manifest.json`
- `extension/permission.html`
- `extension/permission.js`
- `extension/sidepanel.css`
- `extension/sidepanel.html`
- `extension/sidepanel.js`
- `hooks/pre-commit`
- `hooks/prepare-commit-msg`
- `scripts/commit_classifier.py`
- `scripts/readme_gen.py`
- `tests/test_whackiest.py`
- `whackiest/__init__.py`
- `whackiest/cli.py`
- `whackiest/commit_classifier.py`
- `whackiest/hooks.py`
- `whackiest/readme_generator.py`

## Setup & Usage
1. Configure `GEMINI_API_KEY` in your local environment and GitHub Repository Secrets.
2. Enable local hooks via `git config core.hooksPath hooks`.
3. Push changes to trigger automatic README updates.

