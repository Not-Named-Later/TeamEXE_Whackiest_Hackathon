# GroundTruth

Audit e-commerce product claims against verified Reddit owner discussions.

## Overview

Audit e-commerce product claims against verified Reddit owner discussions.

## Key Features

- Audit e-commerce product claims against verified Reddit owner discussions.
- FastAPI backend exposing `/audio`, `/audit`, `/health` endpoints
- Live Reddit evidence retrieval and quality filtering
- Spoken voice brief synthesis via ElevenLabs TTS
- wHACKiest Git hook commit classification (`<prefix>: <description>`)
- GitHub Actions automation (readme.yml)

## Extension & Backend Architecture

Repository modules and entrypoints:

- `.gitignore`
- `.pre-commit-config.yaml`
- `PROBLEM_STATEMENT.md`
- `analyzer.py`
- `background.js`
- `content.js`
- `filter.py`
- `main.py`
- `manifest.json`
- `requirements.txt`
- `retriever.py`
- `schemas.py`
- `sidepanel.css`
- `sidepanel.html`
- `sidepanel.js`
- `.githooks/commit-msg`
- `.githooks/prepare-commit-msg`
- `.github/workflows/readme.yml`
- `hooks/pre-commit`
- `hooks/prepare-commit-msg`

Key backend & extension functions:
- `analyzer.py`: def _format_evidence_block(evidence: list[dict[str, Any]]) -> str:
- `analyzer.py`: def _build_audit_prompt(
- `filter.py`: def _is_removed_or_deleted(text: str) -> bool:
- `filter.py`: def _has_spam(text: str) -> bool:
- `filter.py`: def _dedup_key(text: str) -> str:
- `filter.py`: def _rank_score(item: dict[str, Any], now_ts: float) -> float:
- `filter.py`: def clean_and_score_evidence(
- `filter.py`: def evaluate_seller_safety(seller_name: str, return_policy: str) -> SellerSafety:

## Tech Stack

- **Chrome Extension (Manifest V3)**
- **Python**
- **TypeScript / JavaScript**
- **FastAPI**
- **Google Gemini API**
- **ElevenLabs TTS**
- **Git Hooks & pre-commit**
- **GitHub Actions**

## Installation & Usage

```bash
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```

To load the Chrome Extension:
1. Open `chrome://extensions` and enable **Developer mode**.
2. Click **Load unpacked** and select this repository folder.

## Developer Workflow (Git Hooks & Actions)

Configured GitHub Actions workflows:
- `.github/workflows/readme.yml`

```bash
git config core.hooksPath hooks
python -m whackiest.cli classify
python -m whackiest.cli generate-readme --repo . --write
```
