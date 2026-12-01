"""Automated tests for wHACKiest commit classification, hooks, and README generation."""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from whackiest.cli import main as cli_main
from whackiest.commit_classifier import (
    WHACKIEST_PREFIXES,
    StagedChanges,
    classify_heuristic,
    format_commit_message,
    interactive_review,
)
from whackiest.hooks import install_hooks
from whackiest.readme_generator import generate_personalized_readme


class TestCommitClassification(unittest.TestCase):
    def test_all_nine_prefixes_defined(self) -> None:
        expected = {
            "whack",
            "unbreak",
            "polish",
            "brainwave",
            "experiment",
            "blueprint",
            "scribble",
            "tune",
            "checkpoint",
        }
        self.assertEqual(set(WHACKIEST_PREFIXES.keys()), expected)

    def test_format_commit_message_normalizes(self) -> None:
        self.assertEqual(
            format_commit_message("unbreak", "unbreak: Resolve API timeout issue."),
            "unbreak: resolve API timeout issue",
        )

    def test_single_category_bugfix_and_ml(self) -> None:
        bug = StagedChanges(
            files=["api/client.py"],
            statuses={"api/client.py": "M"},
            stat_text="",
            diff_text="+except TimeoutError:\n+    retry_request()\n",
        )
        res_bug = classify_heuristic(bug)
        self.assertEqual(res_bug.primary.prefix, "unbreak")

        ml = StagedChanges(
            files=["ml/pipeline.py"],
            statuses={"ml/pipeline.py": "A"},
            stat_text="",
            diff_text="+from sklearn.metrics import f1_score\n+def predict_batch(x):\n+    return model.predict(x)\n",
        )
        res_ml = classify_heuristic(ml)
        self.assertEqual(res_ml.primary.prefix, "brainwave")

    def test_ambiguous_multi_category_detection(self) -> None:
        mixed = StagedChanges(
            files=["ui/page.html", "tests/test_api.py"],
            statuses={"ui/page.html": "M", "tests/test_api.py": "A"},
            stat_text="",
            diff_text=(
                "+<div class=\"flex p-4\">Improved layout</div>\n"
                "+def test_endpoint():\n+    assert True\n"
            ),
        )
        res = classify_heuristic(mixed)
        self.assertTrue(res.is_ambiguous)
        self.assertGreaterEqual(len(res.detected_categories), 2)
        self.assertGreaterEqual(len(res.alternatives), 1)


class TestReadmeGenerator(unittest.TestCase):
    def test_ai_ml_adapts_sections_and_preserves_existing_docs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "vision-ai"
            repo.mkdir()
            (repo / "PROBLEM_STATEMENT.md").write_text(
                "Detect anomalies using neural networks and evaluate F1-score on medical datasets.",
                encoding="utf-8",
            )
            (repo / "requirements.txt").write_text("torch\nscikit-learn\n", encoding="utf-8")
            (repo / "model.py").write_text("import torch\ndef train_epoch(): pass\n", encoding="utf-8")
            (repo / "README.md").write_text(
                "# Old Title\n\n<!-- whackiest:preserve -->\nCustom badge block\n<!-- /whackiest:preserve -->\n\n## Team\n- Alice\n- Bob\n",
                encoding="utf-8",
            )

            analysis, md, source = generate_personalized_readme(repo, use_ai=False)
            self.assertEqual(source, "heuristic")
            self.assertEqual(analysis.category, "ai_ml")
            self.assertIn("## Models & AI Pipeline", md)
            self.assertIn("## Evaluation Metrics & Validation", md)
            self.assertIn("Custom badge block", md)
            self.assertIn("## Team", md)
            self.assertIn("- Alice", md)

    def test_fintech_adapts_sections(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "payflow"
            repo.mkdir()
            (repo / "PROBLEM_STATEMENT.md").write_text(
                "Process UPI & card payment transactions with ledger audit trails.",
                encoding="utf-8",
            )
            (repo / "requirements.txt").write_text("fastapi\nstripe\n", encoding="utf-8")
            (repo / "payments.py").write_text("def settle_payment(): pass\n", encoding="utf-8")

            analysis, md, _ = generate_personalized_readme(repo, use_ai=False)
            self.assertEqual(analysis.category, "fintech")
            self.assertIn("## Financial Use Case", md)
            self.assertIn("## Transaction Workflows", md)
            self.assertIn("## Security & Compliance Considerations", md)


class TestHooksAndCli(unittest.TestCase):
    def test_install_hooks_and_pre_commit_plus_prepare_commit_msg(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            if shutil.which("git"):
                subprocess.run(["git", "init"], cwd=str(repo), check=True, capture_output=True)
                (repo / "docs_guide.md").write_text("# Install Guide\nRun pip install.\n", encoding="utf-8")
                subprocess.run(["git", "add", "docs_guide.md"], cwd=str(repo), check=True, capture_output=True)
                ctx = mock.MagicMock()
                ctx.__enter__ = mock.Mock(return_value=None)
                ctx.__exit__ = mock.Mock(return_value=False)
            else:
                (repo / ".git" / "hooks").mkdir(parents=True)
                mock_changes = StagedChanges(
                    files=["docs_guide.md"],
                    statuses={"docs_guide.md": "A"},
                    stat_text=" docs_guide.md | 2 ++",
                    diff_text="+# Install Guide\n+Run pip install.\n",
                )
                ctx = mock.patch("whackiest.commit_classifier.inspect_staged_changes", return_value=mock_changes)

            hooks = install_hooks(repo)
            self.assertEqual(len(hooks), 2)
            for h in hooks:
                self.assertTrue(h.is_file())

            editmsg = repo / ".git" / "COMMIT_EDITMSG"
            editmsg.write_text("# Please enter the commit message\n", encoding="utf-8")
            with ctx, mock.patch.dict(os.environ, {"WHACKIEST_NON_INTERACTIVE": "1"}):
                rc_pre = cli_main(["hook-pre-commit", "--repo", str(repo), "--no-ai"])
                self.assertEqual(rc_pre, 0)
                rc_prep = cli_main(["hook-prepare-commit-msg", str(editmsg), "", "--repo", str(repo), "--no-ai"])
            self.assertEqual(rc_prep, 0)
            written = editmsg.read_text(encoding="utf-8")
            self.assertTrue(written.startswith("scribble: "), written)

    def test_interactive_review_approve_edit_and_cancel(self) -> None:
        mixed = StagedChanges(
            files=["ui/page.html", "tests/test_api.py"],
            statuses={"ui/page.html": "M", "tests/test_api.py": "A"},
            stat_text="",
            diff_text="+<div class=\"flex p-4\">Improved layout</div>\n+def test_endpoint():\n+    assert True\n",
        )
        res = classify_heuristic(mixed)

        with mock.patch("whackiest.commit_classifier._open_tty_streams", return_value=(io.StringIO("e\nwhack: add custom auth\n"), io.StringIO())):
            self.assertEqual(interactive_review(res), "whack: add custom auth")

        with mock.patch("whackiest.commit_classifier._open_tty_streams", return_value=(io.StringIO("c\n"), io.StringIO())):
            self.assertIsNone(interactive_review(res))


if __name__ == "__main__":
    unittest.main()
