"""wHACKiest — Intelligent Commit Classification & Personalized README Generation."""

from whackiest.commit_classifier import (
    WHACKIEST_PREFIXES,
    ClassificationResult,
    CommitCandidate,
    StagedChanges,
    classify_staged_changes,
    format_commit_message,
    inspect_staged_changes,
)
from whackiest.readme_generator import (
    ProjectAnalysis,
    analyze_repository,
    generate_personalized_readme,
)

__all__ = [
    "WHACKIEST_PREFIXES",
    "ClassificationResult",
    "CommitCandidate",
    "ProjectAnalysis",
    "StagedChanges",
    "analyze_repository",
    "classify_staged_changes",
    "format_commit_message",
    "generate_personalized_readme",
    "inspect_staged_changes",
]
