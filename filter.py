import re
import time
from typing import Any

try:
    from backend.schemas import SellerSafety, Telemetry
except ImportError:
    from schemas import SellerSafety, Telemetry

_SPAM_MARKERS = (
    "amzn.to",
    "fkrt.it",
    "bit.ly",
    "tinyurl",
    "use my code",
    "referral",
)

_REMOVED_MARKERS = {"[deleted]", "[removed]"}
_MIN_WORDS = 15
_MAX_CLEAN_ITEMS = 20
_SEARCH_FALLBACK_THRESHOLD = 5
_ONE_YEAR_SECONDS = 365 * 24 * 60 * 60


def _is_removed_or_deleted(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return True
    lowered = stripped.lower()
    if lowered in _REMOVED_MARKERS:
        return True
    for line in lowered.splitlines():
        if line.strip() in _REMOVED_MARKERS:
            return True
    return False


def _has_spam(text: str) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in _SPAM_MARKERS)


def _dedup_key(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def _rank_score(item: dict[str, Any], now_ts: float) -> float:
    try:
        upvotes = int(float(item.get("score") or 0))
    except (TypeError, ValueError):
        upvotes = 0

    try:
        created_utc = float(item.get("created_utc") or 0)
    except (TypeError, ValueError):
        created_utc = 0.0

    age_seconds = max(0.0, now_ts - created_utc) if created_utc > 0 else float("inf")
    if age_seconds <= _ONE_YEAR_SECONDS:
        # Boost items from the last 365 days (up to 2.0x for fresh posts, 1.5x at 1 year).
        freshness = 1.0 - (age_seconds / _ONE_YEAR_SECONDS)
        recency_multiplier = 1.5 + 0.5 * freshness
    else:
        recency_multiplier = 1.0

    if upvotes >= 0:
        return (upvotes + 1.0) * recency_multiplier
    return float(upvotes) / recency_multiplier


def clean_and_score_evidence(
    raw_items: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], Telemetry, bool]:
    """Filter spam/noise, deduplicate, rank by upvotes + recency, and keep top 20."""
    scanned = len(raw_items)
    now_ts = time.time()

    best_by_text: dict[str, tuple[float, int, int, dict[str, Any]]] = {}

    for item in raw_items:
        if not isinstance(item, dict):
            continue

        raw_text = item.get("text")
        if not isinstance(raw_text, str):
            continue

        text = raw_text.strip()
        if _is_removed_or_deleted(text):
            continue

        if len(text.split()) < _MIN_WORDS:
            continue

        if _has_spam(text):
            continue

        key = _dedup_key(text)
        rank = _rank_score(item, now_ts)

        try:
            score_val = int(float(item.get("score") or 0))
        except (TypeError, ValueError):
            score_val = 0

        try:
            created_val = int(float(item.get("created_utc") or 0))
        except (TypeError, ValueError):
            created_val = 0

        normalized_item = {
            "text": text,
            "score": score_val,
            "created_utc": created_val,
            "url": str(item.get("url") or ""),
            "subreddit": str(item.get("subreddit") or ""),
        }

        candidate = (rank, score_val, created_val, normalized_item)
        existing = best_by_text.get(key)
        if existing is None or candidate[:3] > existing[:3]:
            best_by_text[key] = candidate

    ranked_entries = sorted(
        best_by_text.values(),
        key=lambda entry: (entry[0], entry[1], entry[2]),
        reverse=True,
    )

    clean_items = [entry[3] for entry in ranked_entries[:_MAX_CLEAN_ITEMS]]
    verified = len(clean_items)
    dropped = scanned - verified

    telemetry = Telemetry(scanned=scanned, dropped=dropped, verified=verified)
    needs_search_fallback = verified < _SEARCH_FALLBACK_THRESHOLD

    return clean_items, telemetry, needs_search_fallback


def evaluate_seller_safety(seller_name: str, return_policy: str) -> SellerSafety:
    """Deterministically inspect seller metadata and return policy for buyer-risk red flags."""
    clean_seller = (seller_name or "").strip()
    policy_lower = (return_policy or "").strip().lower()

    warnings: list[str] = []
    high_risk_flags = 0
    medium_risk_flags = 0

    if not clean_seller or clean_seller.lower() in {"unknown", "n/a", "none"}:
        warnings.append(
            "Seller name is missing or unverified; confirm the storefront rating and warranty authorization before ordering."
        )
        medium_risk_flags += 1

    if (
        "service center replacement" in policy_lower
        or "service centre replacement" in policy_lower
    ):
        warnings.append(
            "Service center replacement only: defective units must be taken to a brand service center rather than returned directly to the seller."
        )
        high_risk_flags += 1

    if "non-returnable" in policy_lower or "non returnable" in policy_lower:
        warnings.append(
            "Item is marked non-returnable; refunds or standard returns will not be accepted after delivery."
        )
        high_risk_flags += 1

    if (
        "no return" in policy_lower
        or "no returns" in policy_lower
        or "no refund" in policy_lower
    ):
        warnings.append(
            "Listing states no returns or no refunds, leaving little recourse if the item arrives defective or misdescribed."
        )
        high_risk_flags += 1

    if "open box" in policy_lower or "open-box" in policy_lower:
        warnings.append(
            "Open-box delivery policy: inspect physical condition, seals, and accessories at the doorstep before sharing the delivery OTP."
        )
        medium_risk_flags += 1

    if (
        "replacement only" in policy_lower
        and "service center replacement" not in policy_lower
        and "service centre replacement" not in policy_lower
    ):
        warnings.append(
            "Replacement-only policy detected; cash refunds are typically unavailable once delivered."
        )
        medium_risk_flags += 1

    if high_risk_flags >= 1 or (medium_risk_flags >= 2):
        risk_level = "high"
    elif medium_risk_flags == 1:
        risk_level = "medium"
    else:
        risk_level = "low"

    return SellerSafety(
        seller_name=clean_seller or "Unknown Seller",
        risk_level=risk_level,
        warnings=warnings,
    )
