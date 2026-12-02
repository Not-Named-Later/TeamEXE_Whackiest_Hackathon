import math
import re
import time
from typing import Any, Literal
from urllib.parse import urlparse

try:
    from backend.schemas import SellerSafety, SourceBreakdown, Telemetry
except ImportError:
    from schemas import SellerSafety, SourceBreakdown, Telemetry

SeverityTier = Literal["dealbreaker", "usability", "cosmetic"]

_VALID_REDDIT_URL_RE = re.compile(
    r"^https://www\.reddit\.com/r/[A-Za-z0-9_]+/comments/[a-z0-9]{4,12}(?:/.*)?$",
    re.IGNORECASE,
)

_SPAM_MARKERS = (
    "amzn.to",
    "fkrt.it",
    "bit.ly",
    "tinyurl",
    "sent to me by",
    "review unit",
    "sponsored",
    "commission",
    "affiliate",
    "use my code",
    "referral",
    "paid partnership",
    "pr sample",
    "gifted by",
    "as an amazon associate",
    "check price on amazon",
    "buy now on amazon",
    "check out my channel",
    "promo code",
)

_HYPE_ONLY_RE = re.compile(
    r"\b(?:best\s+product\s+ever|100%\s+recommended|must\s+buy\s+now|amazing\s+deal|"
    r"mind\s+blowing|game\s+changer\s+product|buy\s+without\s+thinking)\b",
    re.IGNORECASE,
)

_LISTICLE_RE = re.compile(
    r"\b(?:"
    r"top\s+\d+|"
    r"best\s+.{1,45}\s+of\s+202\d|"
    r"\d+\s+best\s+(?:phones|smartphones|laptops|earbuds|headphones|products|serums|creams)|"
    r"best\s+(?:phones|laptops|earbuds|skincare)\s+under\s+[₹$]?\d+|"
    r"deals\s+of\s+the\s+day"
    r")\b",
    re.IGNORECASE,
)

_BLOCKED_SPAM_DOMAINS = {
    "cashkaro.com",
    "paisawapas.com",
    "coupondunia.in",
    "grabon.in",
    "slickdeals.net",
}

_GENUINE_OWNER_RE = re.compile(
    r"\b(?:"
    r"i\s+bought|i\s+got|my\s+unit|using\s+(?:it\s+)?(?:since|for)|i\s+own|"
    r"i'?ve\s+(?:been\s+using|had|owned)|been\s+using|owned\s+it|"
    r"returned|switched\s+to|switched\s+from|regret|upgraded\s+from|"
    r"my\s+experience|daily\s+driver|in\s+my\s+testing|honestly|"
    r"battery|heating|broke|broken|hinge|mic|anc|camera|display|screen|"
    r"irritation|breakout|breakouts|rashes?|purging|allergic|comfortable|fit|"
    r"cooling|pump|motor|noise|warranty|service\s+cent(?:er|re)"
    r")\b",
    re.IGNORECASE,
)

_DURATION_EXPERIENCE_RE = re.compile(
    r"\b(?:"
    r"(?:after|for|since|over)\s+(?:a\s+few\s+|almost\s+|about\s+)?(?:\d+\s+)?(?:weeks?|months?|years?|days?)|"
    r"\d+\s*(?:months?|years?|weeks?)\s+(?:later|in|of\s+use|update|review)|"
    r"long[- ]term|daily\s+driver|returned\s+it|sent\s+it\s+back|rma"
    r")\b",
    re.IGNORECASE,
)

_BULLET_NOISE_RE = re.compile(
    r"\b(?:"
    r"no\s+cost\s+emi|bank\s+offer|instant\s+discount|cashback|credit\s+card\s+offer|"
    r"free\s+delivery|fast\s+delivery|express\s+shipping|exchange\s+offer|"
    r"gst\s+invoice|limited\s+time\s+deal|coupon\s+applicable|save\s+extra|"
    r"partner\s+offers?|buy\s+\d+\s+get|pay\s+on\s+delivery|inclusive\s+of\s+all\s+taxes"
    r")\b",
    re.IGNORECASE,
)

_TITLE_PROMO_STRIP_RE = re.compile(
    r"\b(?:with\s+no\s+cost\s+emi|no\s+cost\s+emi|with\s+exchange|additional\s+exchange|"
    r"bank\s+offer|free\s+delivery|amazon\s+special|limited\s+edition)\b.*$",
    re.IGNORECASE,
)

_REMOVED_MARKERS = {"[deleted]", "[removed]"}
_MIN_WORDS = 12
_MIN_OFFICIAL_SPEC_WORDS = 8
_MAX_OWNER_SNIPPETS = 10
_MAX_SPEC_SNIPPETS = 1
_MAX_OWNER_CHARS = 320
_MAX_SPEC_CHARS = 220
_MAX_TITLE_CHARS = 100
_MAX_BULLET_COUNT = 6
_MAX_BULLET_CHARS = 180
_NEAR_DUP_THRESHOLD = 0.65
_MIN_PRODUCT_MATCH = 0.50

_SEVERITY_WEIGHTS: dict[SeverityTier, float] = {
    "dealbreaker": 1.35,
    "usability": 1.0,
    "cosmetic": 0.70,
}

_DEALBREAKER_RE = re.compile(
    r"\b(?:"
    r"battery\s+(?:drain|draining|swelling|swollen|bulg\w*|died|failure|degrad\w*|health\s+drop)|"
    r"drains?\s+(?:fast|quickly|rapidly|overnight)|"
    r"overheat\w*|thermal\s+throttl\w*|throttl\w*|heating\s+issue|runs?\s+very\s+hot|"
    r"green\s+line|pink\s+line|burn[- ]in|dead\s+pixel|screen\s+(?:flicker|failure|died|black|issue)|"
    r"display\s+(?:failure|died|flicker|issue|green\s+tint)|ghost\s+touch|touch\s+stopped|"
    r"charging\s+port|usb\s+port\s+(?:fail\w*|loose|broken)|stopped\s+charging|won'?t\s+charge|not\s+charging|"
    r"hinge\s+(?:broke|broken|snapped|crack\w*|issue|fail\w*)|"
    r"motherboard|board\s+failure|bootloop|bricked|won'?t\s+turn\s+on|"
    r"irritation|breakout\w*|rashes?|allergic|burning\s+sensation|chemical\s+burn|hair\s+fall|side\s+effects?|"
    r"died\s+after|stopped\s+working|failed\s+after|defective\s+unit|rma|warranty\s+claim|returned\s+it"
    r")\b",
    re.IGNORECASE,
)

_COSMETIC_RE = re.compile(
    r"\b(?:"
    r"plastic\s+back|polycarbonate\s+back|glossy\s+(?:finish|back)|matte\s+finish|"
    r"fingerprint\s+magnet|smudges?|box\s+contents?|in\s+the\s+box|packaging|"
    r"dented\s+box|shipping\s+(?:damage|scuff\w*|dent\w*)|minor\s+scuff\w*|cosmetic"
    r")\b",
    re.IGNORECASE,
)

_USABILITY_RE = re.compile(
    r"\b(?:"
    r"camera|low\s+light|autofocus|shutter\s+lag|zoom|portrait|night\s+mode|video\s+stabiliz\w*|"
    r"mic(?:rophone)?|call\s+quality|speaker|audio|bluetooth|noise\s+cancell\w*|\banc\b|"
    r"software|ui\s+lag|stutter\w*|bloatware|buggy|ads\s+in\s+ui|jitter|frame\s+drop|fingerprint\s+sensor|haptics|"
    r"charging\s+speed|slow\s+charg\w*|fast\s+charg\w*|ergonomic\w*|heavy|bulky|slippery|curved\s+screen|"
    r"texture|fragrance|absorbs?|sticky|greasy|white\s+cast|comfort|clamp"
    r")\b",
    re.IGNORECASE,
)

_PRIORITY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "battery": ("battery", "sot", "screen on time", "mah", "charging", "charger", "standby", "drain", "endurance", "watt"),
    "camera": ("camera", "photo", "video", "lens", "zoom", "low light", "night mode", "portrait", "sensor", "ois", "megapixel"),
    "performance": ("performance", "gaming", "fps", "snapdragon", "dimensity", "chipset", "throttl", "thermal", "lag", "benchmark", "processor", "gpu", "cpu", "ryzen"),
    "display": ("display", "screen", "amoled", "oled", "ltpo", "brightness", "nits", "120hz", "refresh rate", "green line", "flicker"),
    "thermals": ("thermal", "throttl", "heating", "overheat", "fan noise", "cooling", "temp", "hot"),
    "sound": ("sound", "audio", "bass", "treble", "eq", "driver", "mic", "codec", "ldac"),
    "anc": ("anc", "noise cancell", "transparency", "isolation", "wind noise"),
    "comfort": ("comfort", "fit", "clamp", "ear tip", "weight", "heavy", "ergonomic"),
    "best value": ("value", "worth", "price", "bang for buck", "alternative", "cheaper", "budget", "deal", "overpriced", "better option"),
    "cheapest": ("cheaper", "cheapest", "budget", "affordable", "price", "cost", "discount", "value", "save money", "alternative"),
    "build quality": ("build", "hinge", "plastic", "metal", "sturdy", "durable", "quality", "creak"),
    "reliability": ("reliable", "reliability", "months", "years", "broke", "failed", "warranty", "issue", "problem"),
}

_TIER_MODIFIERS = {
    "pro", "plus", "ultra", "max", "mini", "lite", "air", "fe", "se", "neo",
    "ce", "gt", "xl", "fold", "flip", "ti", "super", "studio", "extreme", "edge",
}

_ALNUM_MODEL_RE = re.compile(r"^([a-z]{0,3})(\d+)([a-z]{0,3})$")


def _extract_domain(url: str) -> str:
    try:
        host = urlparse(url or "").netloc.lower().strip()
        if host.startswith("www."):
            host = host[4:]
        return host
    except ValueError:
        return ""


def _trim_text(text: str, max_chars: int, *, add_ellipsis: bool = True) -> str:
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if len(cleaned) <= max_chars:
        return cleaned
    if add_ellipsis and max_chars > 4:
        cut = cleaned[: max_chars - 3].rsplit(" ", 1)[0].rstrip(" ,;:-")
        return f"{cut}..." if cut else cleaned[: max_chars - 3] + "..."
    cut = cleaned[:max_chars].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return cut or cleaned[:max_chars]


def clean_listing_inputs(
    title: str,
    bullets: list[str] | None = None,
) -> tuple[str, list[str]]:
    """Trim title (<=120 chars) and keep up to 10 concrete spec bullets (<=240 chars each)."""
    raw_title = re.sub(r"\s+", " ", (title or "").strip())
    stripped_title = _TITLE_PROMO_STRIP_RE.sub("", raw_title).strip(" -–—|/,;")
    clean_title = _trim_text(
        stripped_title or raw_title, _MAX_TITLE_CHARS, add_ellipsis=False
    )

    clean_bullets: list[str] = []
    seen: set[str] = set()
    for raw_bullet in bullets or []:
        text = re.sub(r"\s+", " ", str(raw_bullet or "").strip())
        if len(text) < 8:
            continue
        if _BULLET_NOISE_RE.search(text):
            continue
        trimmed = _trim_text(text, _MAX_BULLET_CHARS, add_ellipsis=False)
        key = trimmed.lower()
        if key in seen:
            continue
        seen.add(key)
        clean_bullets.append(trimmed)
        if len(clean_bullets) >= _MAX_BULLET_COUNT:
            break

    return clean_title, clean_bullets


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


def _has_spam_or_listicle(text: str, permalink: str = "") -> bool:
    lowered = text.lower()
    if any(marker in lowered for marker in _SPAM_MARKERS):
        return True
    if _LISTICLE_RE.search(text):
        return True
    domain = _extract_domain(permalink)
    if domain in _BLOCKED_SPAM_DOMAINS:
        return True
    return False


def _is_valid_source_url(url: str, source: str) -> bool:
    clean = (url or "").strip()
    if not clean.startswith(("http://", "https://")):
        return False
    if source == "reddit" or "reddit.com" in clean.lower():
        return bool(_VALID_REDDIT_URL_RE.match(clean))
    parsed = urlparse(clean)
    return bool(parsed.netloc) and parsed.path not in {"", "/"}


def has_genuine_owner_signal(text: str) -> bool:
    return bool(_GENUINE_OWNER_RE.search(text or ""))


def _content_token_set(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]{2,}", (text or "").lower()))


def _token_similarity(tokens_a: set[str], tokens_b: set[str]) -> float:
    if not tokens_a or not tokens_b:
        return 0.0
    union = len(tokens_a | tokens_b)
    if union == 0:
        return 0.0
    return len(tokens_a & tokens_b) / union


def _is_near_duplicate(
    cand_tokens: set[str],
    accepted_token_sets: list[set[str]],
    threshold: float = _NEAR_DUP_THRESHOLD,
) -> bool:
    for existing in accepted_token_sets:
        if _token_similarity(cand_tokens, existing) > threshold:
            return True
    return False


def _dedup_key(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def classify_evidence_severity(text: str) -> SeverityTier:
    if _DEALBREAKER_RE.search(text or ""):
        return "dealbreaker"
    if _USABILITY_RE.search(text or ""):
        return "usability"
    if _COSMETIC_RE.search(text or ""):
        return "cosmetic"
    return "usability"


def matches_user_priority(
    text: str,
    user_priorities: str | list[str] | None,
) -> bool:
    if not user_priorities:
        return False
    priorities = [user_priorities] if isinstance(user_priorities, str) else list(user_priorities)
    lowered = (text or "").lower()
    for priority in priorities:
        clean_priority = str(priority or "").strip().lower()
        if not clean_priority:
            continue
        keywords = _PRIORITY_KEYWORDS.get(clean_priority)
        if keywords:
            if any(kw in lowered for kw in keywords):
                return True
        else:
            tokens = [tok for tok in re.findall(r"[a-z0-9]+", clean_priority) if len(tok) >= 3]
            if any(tok in lowered for tok in tokens):
                return True
    return False


def matches_specific_query(text: str, specific_query: str) -> bool:
    clean = (specific_query or "").strip().lower()
    if not clean:
        return False
    lowered = (text or "").lower()
    if clean in lowered:
        return True
    tokens = [tok for tok in re.findall(r"[a-z0-9]+", clean) if len(tok) >= 3]
    return bool(tokens) and all(tok in lowered for tok in tokens)


def _tokenize_text(text: str) -> list[str]:
    raw_tokens = re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)?", (text or "").lower())
    expanded: list[str] = []
    for tok in raw_tokens:
        expanded.append(tok)
        if "-" in tok:
            for part in tok.split("-"):
                if part:
                    expanded.append(part)
    return expanded


def _has_conflicting_sibling_variant(
    text_tokens: list[str],
    token_set: set[str],
    core_tokens: list[str],
    variant_tokens: list[str],
) -> bool:
    if not text_tokens:
        return False

    norm_core = [t.lower() for t in core_tokens if t]
    norm_variants = [t.lower() for t in variant_tokens if t]
    target_all = set(norm_core) | set(norm_variants)
    # Include letter prefixes of glued alphanumeric variants (e.g., 'ce4' -> 'ce')
    # so 'Nord CE 4' is never falsely flagged as a conflicting sibling of 'Nord CE4'.
    for v in norm_variants:
        m_pre = re.match(r"^([a-z]{1,4})(\d{1,3})$", v)
        if m_pre:
            target_all.add(m_pre.group(1))
            target_all.add(m_pre.group(2))

    anchor_tokens = set(norm_variants) | (set(norm_core[-1:]) if norm_core else set())
    for idx, tok in enumerate(text_tokens[:-1]):
        if tok in anchor_tokens:
            next_tok = text_tokens[idx + 1]
            if next_tok in _TIER_MODIFIERS and next_tok not in target_all:
                return True

    missing_alnum_variants = [
        v for v in norm_variants if v not in token_set and _ALNUM_MODEL_RE.match(v)
    ]
    if missing_alnum_variants:
        for v in missing_alnum_variants:
            match = _ALNUM_MODEL_RE.match(v)
            if not match:
                continue
            prefix, num_str, suffix = match.groups()
            target_num = int(num_str)
            for tok in token_set:
                cand = _ALNUM_MODEL_RE.match(tok)
                if not cand:
                    continue
                c_prefix, c_num_str, c_suffix = cand.groups()
                if c_prefix != prefix:
                    continue
                c_num = int(c_num_str)
                if (c_num == target_num and c_suffix != suffix) or (
                    abs(c_num - target_num) == 1 and c_suffix == suffix
                ):
                    return True

    return False


def compute_product_match(
    text: str,
    core_tokens: list[str],
    variant_tokens: list[str],
) -> float:
    norm_core = [t.strip().lower() for t in (core_tokens or []) if t and t.strip()]
    norm_variants = [t.strip().lower() for t in (variant_tokens or []) if t and t.strip()]

    if not norm_core and not norm_variants:
        return 1.0

    text_tokens = _tokenize_text(text)
    if not text_tokens:
        return 0.0

    token_set = set(text_tokens)
    lowered_text = (text or "").lower()

    def _token_present(tok: str) -> bool:
        if tok in token_set:
            return True
        if "-" in tok:
            collapsed = tok.replace("-", "")
            if collapsed in token_set or tok in lowered_text:
                return True
            # Match shortened model suffixes like 'xm5' from 'wh-1000xm5'
            short_m = re.search(r"([a-z]{1,3}\d{1,2})$", collapsed)
            if short_m and len(short_m.group(1)) >= 3 and short_m.group(1) in token_set:
                return True
        # Match space-split alphanumeric variants: 'ce4' <-> 'ce 4', 's24' <-> 's 24', '12r' <-> '12 r'
        m_ld = re.match(r"^([a-z]{1,4})(\d{1,3})$", tok)
        if m_ld:
            if re.search(rf"\b{re.escape(m_ld.group(1))}[\s-]?{re.escape(m_ld.group(2))}\b", lowered_text):
                return True
        m_dl = re.match(r"^(\d{1,3})([a-z]{1,3})$", tok)
        if m_dl:
            if re.search(rf"\b{re.escape(m_dl.group(1))}[\s-]?{re.escape(m_dl.group(2))}\b", lowered_text):
                return True
        return False

    if norm_core:
        core_hits = sum(1 for tok in norm_core if _token_present(tok))
        core_overlap = core_hits / len(norm_core)
    else:
        core_overlap = 0.0

    if norm_variants:
        variant_hits = sum(1 for tok in norm_variants if _token_present(tok))
        variant_overlap = variant_hits / len(norm_variants)
    else:
        variant_overlap = core_overlap

    if norm_core and norm_variants:
        score = 0.4 * core_overlap + 0.6 * variant_overlap
    elif norm_core:
        score = core_overlap
    else:
        score = variant_overlap

    if _has_conflicting_sibling_variant(text_tokens, token_set, norm_core, norm_variants):
        score *= 0.25

    return round(min(1.0, max(0.0, score)), 4)


def compute_authenticity_score(
    item: dict[str, Any],
    now_utc: float,
) -> tuple[int, Literal["High Trust", "Genuine", "Caution"], list[str]]:
    """Transparent 0-100 authenticity score explaining WHY a review was picked as genuine.

    Components:
      1. Account Trust (0-30 pts): account age, karma, post/subreddit diversity
      2. Community Consensus (0-25 pts): upvotes + reply-thread agreement/dispute
      3. Ownership & Substance Depth (0-25 pts): first-person usage, duration, concrete specifics
      4. Product Exactness & Recency (0-20 pts): P_match + discussion age
    """
    reasons: list[str] = []
    source = str(item.get("source") or "reddit").lower()
    text = str(item.get("raw_body") or item.get("text") or "")

    # 1. Account Trust (0-30 pts)
    acct_age = item.get("account_age_days")
    karma = item.get("author_karma")
    post_count = item.get("author_post_count")
    sub_div = item.get("subreddit_diversity")
    acct_pts = 0

    if acct_age is not None or karma is not None or sub_div is not None:
        if isinstance(acct_age, (int, float)):
            if acct_age >= 730:
                acct_pts += 12
                reasons.append(f"{acct_age / 365.0:.1f}yr account")
            elif acct_age >= 365:
                acct_pts += 10
                reasons.append(f"{acct_age / 365.0:.1f}yr account")
            elif acct_age >= 180:
                acct_pts += 7
                reasons.append(f"{int(acct_age // 30)}mo account")
            elif acct_age >= 60:
                acct_pts += 4
                reasons.append(f"{int(acct_age // 30)}mo account")
            elif acct_age < 30:
                acct_pts -= 5
                reasons.append("New account (<30d)")

        if isinstance(karma, (int, float)):
            if karma >= 5000:
                acct_pts += 10
                reasons.append(f"{karma / 1000.0:.1f}k karma")
            elif karma >= 1000:
                acct_pts += 8
                reasons.append(f"{karma / 1000.0:.1f}k karma")
            elif karma >= 250:
                acct_pts += 5
                reasons.append(f"{int(karma)} karma")
            elif karma >= 50:
                acct_pts += 3
                reasons.append(f"{int(karma)} karma")
            elif karma < 15:
                acct_pts -= 3
                reasons.append("Low karma")

        if isinstance(sub_div, (int, float)):
            if sub_div >= 5:
                acct_pts += 8
                reasons.append(f"Active in {int(sub_div)}+ subs")
            elif sub_div >= 3:
                acct_pts += 6
                reasons.append(f"Active in {int(sub_div)} subs")
            elif sub_div >= 2:
                acct_pts += 3
            elif sub_div == 1 and isinstance(post_count, (int, float)) and post_count >= 5:
                acct_pts -= 4
                reasons.append("Single-subreddit history")
        else:
            acct_pts += 4
    else:
        # Neutral baseline when external user profile API was rate-limited or non-Reddit source
        acct_pts = 16 if source in {"reddit", "hackernews", "stackexchange"} else 14

    acct_pts = max(0, min(30, acct_pts))

    # 2. Community Consensus (0-25 pts)
    score_val = int(item.get("score") or 0)
    if score_val >= 0:
        upvote_pts = min(14, int(round(3.8 * math.log1p(score_val))))
    else:
        upvote_pts = 0
        reasons.append(f"Downvoted ({score_val})")

    if score_val >= 10:
        reasons.append(f"{score_val} upvotes")
    elif score_val >= 3:
        reasons.append(f"{score_val}↑")

    reply_agreement = str(item.get("reply_agreement") or "none")
    agree_n = int(item.get("agreeing_replies") or 0)
    disagree_n = int(item.get("disagreeing_replies") or 0)
    if reply_agreement == "agreed":
        consensus_pts = 11
        reasons.append(f"{agree_n} agreeing {'reply' if agree_n == 1 else 'replies'}")
    elif reply_agreement == "mixed":
        consensus_pts = 5
        reasons.append("Mixed thread replies")
    elif reply_agreement == "disputed":
        consensus_pts = -6
        reasons.append(f"Disputed in replies ({disagree_n})")
    else:
        consensus_pts = 5

    if int(item.get("controversiality") or 0) > 0:
        consensus_pts -= 3
        reasons.append("Controversial comment")

    comm_pts = max(0, min(25, upvote_pts + consensus_pts))

    # 3. Ownership & Substance Depth (0-25 pts)
    depth_pts = 0
    if has_genuine_owner_signal(text):
        depth_pts += 12
    if _DURATION_EXPERIENCE_RE.search(text):
        depth_pts += 7
        reasons.append("Long-term owner report")
    word_count = len(text.split())
    if word_count >= 45:
        depth_pts += 6
    elif word_count >= 25:
        depth_pts += 4
    elif word_count >= 15:
        depth_pts += 2
    if _HYPE_ONLY_RE.search(text) and not _DURATION_EXPERIENCE_RE.search(text):
        depth_pts -= 8
        reasons.append("Generic hype phrasing")
    depth_pts = max(0, min(25, depth_pts))

    # 4. Product Match & Discussion Age (0-20 pts)
    p_match = float(item.get("p_match") or 0.7)
    match_pts = int(round(12 * min(1.0, max(0.0, p_match))))

    created_utc = float(item.get("created_utc") or 0.0)
    age_days: int | None = None
    if created_utc > 0:
        age_days = max(0, int((now_utc - created_utc) / 86400.0))
        if age_days <= 180:
            recency_pts = 8
        elif age_days <= 365:
            recency_pts = 7
        elif age_days <= 730:
            recency_pts = 5
        else:
            recency_pts = 2
            reasons.append(f"Older thread ({age_days // 365}y+ ago)")
    else:
        recency_pts = 5

    rel_pts = max(0, min(20, match_pts + recency_pts))

    total = max(5, min(100, acct_pts + comm_pts + depth_pts + rel_pts))
    if total >= 76:
        tier: Literal["High Trust", "Genuine", "Caution"] = "High Trust"
    elif total >= 54:
        tier = "Genuine"
    else:
        tier = "Caution"

    if not reasons:
        reasons.append("Verified community discussion")

    return total, tier, reasons[:5]


def prefilter_community_evidence(
    raw_items: list[dict[str, Any]],
    core_tokens: list[str] | None = None,
    variant_tokens: list[str] | None = None,
    user_priority: str = "Best Value",
    user_priorities: list[str] | None = None,
    specific_query: str = "",
) -> tuple[list[dict[str, Any]], int]:
    """Stage 1 surface filter: remove spam/invalid URLs/off-product noise & shortlist top candidates."""
    scanned = len(raw_items)
    now_utc = time.time()

    effective_priorities = [p.strip() for p in (user_priorities or []) if p and p.strip()]
    if not effective_priorities and user_priority and user_priority.strip():
        effective_priorities = [user_priority.strip()]

    best_by_key: dict[str, tuple[float, dict[str, Any]]] = {}

    for item in raw_items:
        if not isinstance(item, dict):
            continue
        raw_text = item.get("text")
        if not isinstance(raw_text, str):
            continue
        text = raw_text.strip()
        if _is_removed_or_deleted(text):
            continue

        is_official_spec = bool(item.get("is_official_spec", False))
        min_words = _MIN_OFFICIAL_SPEC_WORDS if is_official_spec else _MIN_WORDS
        if len(text.split()) < min_words:
            continue

        source_raw = str(item.get("source") or "reddit").strip().lower()
        source = (
            source_raw
            if source_raw in {"reddit", "hackernews", "stackexchange", "exa"}
            else "reddit"
        )
        permalink = str(item.get("permalink") or item.get("url") or "").strip()
        if not _is_valid_source_url(permalink, source):
            continue
        if _has_spam_or_listicle(text, permalink):
            continue

        match_haystack = f"{text} {permalink}"
        p_match = compute_product_match(
            match_haystack, core_tokens or [], variant_tokens or []
        )
        # Comments extracted from an already product-verified Reddit thread inherit thread relevance
        if item.get("thread_matched") and p_match < 0.78:
            body_tokens = _tokenize_text(str(item.get("raw_body") or text))
            if item.get("is_alternative_thread") or not _has_conflicting_sibling_variant(
                body_tokens, set(body_tokens), core_tokens or [], variant_tokens or []
            ):
                p_match = max(p_match, 0.78)
        if p_match < _MIN_PRODUCT_MATCH:
            continue

        try:
            score_val = int(float(item.get("score") or 0))
        except (TypeError, ValueError):
            score_val = 0
        try:
            created_val = float(item.get("created_utc") or 0.0)
        except (TypeError, ValueError):
            created_val = 0.0

        severity = classify_evidence_severity(text)
        priority_hit = matches_user_priority(text, effective_priorities)
        query_hit = matches_specific_query(text, specific_query)
        owner_sig = has_genuine_owner_signal(text)

        age_days = (
            max(0, int((now_utc - created_val) / 86400.0)) if created_val > 0 else None
        )
        age_decay = math.exp(-0.0022 * (age_days if age_days is not None else 365))
        prelim_rank = (
            p_match
            * (1.0 + math.log1p(max(0, score_val)))
            * age_decay
            * (_SEVERITY_WEIGHTS.get(severity, 1.0))
            * (1.35 if owner_sig else 0.85)
            * (1.25 if priority_hit else 1.0)
            * (1.35 if query_hit else 1.0)
            * (1.25 if item.get("reply_agreement") == "agreed" else 1.0)
            * (0.65 if item.get("reply_agreement") == "disputed" else 1.0)
        )

        community = str(item.get("community") or item.get("subreddit") or "")
        domain = _extract_domain(permalink) or community.lower() or source

        display_body = str(item.get("display_text") or text).strip()
        normalized = {
            "source": source,
            "community": community,
            "domain": domain,
            "title": str(item.get("title") or "").strip()[:120],
            "text": _trim_text(
                display_body, _MAX_SPEC_CHARS if is_official_spec else _MAX_OWNER_CHARS
            ),
            "raw_body": str(item.get("raw_body") or display_body),
            "author": str(item.get("author") or "").strip(),
            "score": score_val,
            "created_utc": created_val,
            "discussion_age_days": age_days,
            "controversiality": int(item.get("controversiality") or 0),
            "permalink": permalink,
            "reply_count": int(item.get("reply_count") or 0),
            "reply_agreement": str(item.get("reply_agreement") or "none"),
            "agreeing_replies": int(item.get("agreeing_replies") or 0),
            "disagreeing_replies": int(item.get("disagreeing_replies") or 0),
            "top_reply_excerpt": str(item.get("top_reply_excerpt") or ""),
            "is_alternative_thread": bool(item.get("is_alternative_thread", False)),
            "is_official_spec": is_official_spec,
            "severity": severity,
            "matches_priority": priority_hit or query_hit,
            "p_match": p_match,
            "prelim_rank": round(prelim_rank, 4),
            "account_age_days": item.get("account_age_days"),
            "author_karma": item.get("author_karma"),
            "author_post_count": item.get("author_post_count"),
            "subreddit_diversity": item.get("subreddit_diversity"),
        }

        key = _dedup_key(normalized["text"])
        existing = best_by_key.get(key)
        if existing is None or prelim_rank > existing[0]:
            best_by_key[key] = (prelim_rank, normalized)

    ranked = [
        entry[1]
        for entry in sorted(best_by_key.values(), key=lambda x: x[0], reverse=True)
    ]
    # Keep top 35 pre-filtered candidates for Stage 2 author enrichment + final selection
    return ranked[:35], scanned


def score_and_finalize_evidence(
    candidates: list[dict[str, Any]],
    scanned: int,
    authors_checked: int = 0,
) -> tuple[list[dict[str, Any]], Telemetry, SourceBreakdown]:
    """Stage 2 finalization: compute transparent Authenticity Score, deduplicate, and assign [S#] IDs."""
    now_utc = time.time()
    owners: list[dict[str, Any]] = []
    specs: list[dict[str, Any]] = []

    for item in candidates:
        auth_score, auth_tier, auth_reasons = compute_authenticity_score(item, now_utc)
        enriched = dict(item)
        enriched["authenticity_score"] = auth_score
        enriched["authenticity_tier"] = auth_tier
        enriched["authenticity_reasons"] = auth_reasons
        # Composite final rank: Authenticity * relevance/priority/severity
        final_rank = (
            (auth_score / 100.0)
            * (1.0 + 0.25 * float(item.get("prelim_rank") or 0.0))
            * (1.2 if item.get("matches_priority") else 1.0)
            * (1.15 if item.get("is_alternative_thread") else 1.0)
        )
        enriched["weight"] = round(final_rank, 4)

        if enriched.get("is_official_spec"):
            specs.append(enriched)
        else:
            owners.append(enriched)

    owners.sort(
        key=lambda d: (
            1 if d.get("source") == "reddit" else 0,
            d["authenticity_score"],
            d["weight"],
        ),
        reverse=True,
    )
    specs.sort(key=lambda d: d["weight"], reverse=True)

    present_sources = {d.get("source", "reddit") for d in owners}
    has_reddit_or_forums = bool(present_sources & {"reddit", "exa"})

    accepted_owner_tokens: list[set[str]] = []
    selected_owners: list[dict[str, Any]] = []
    url_counts: dict[str, int] = {}
    src_counts: dict[str, int] = {}

    # Seed up to 2 high-trust comparison/alternative sources first so peer mentions reach synthesis
    for item in owners:
        if not item.get("is_alternative_thread") or item["authenticity_score"] < 45:
            continue
        post_base = item["permalink"].split("/_/")[0]
        if url_counts.get(post_base, 0) >= 1:
            continue
        cand_tokens = _content_token_set(item["text"])
        if _is_near_duplicate(cand_tokens, accepted_owner_tokens):
            continue
        src = str(item.get("source") or "reddit")
        selected_owners.append(item)
        accepted_owner_tokens.append(cand_tokens)
        url_counts[post_base] = url_counts.get(post_base, 0) + 1
        src_counts[src] = src_counts.get(src, 0) + 1
        if len(selected_owners) >= 2:
            break

    seeded_links = {x["permalink"] for x in selected_owners}
    for item in owners:
        if item["permalink"] in seeded_links:
            continue
        src = str(item.get("source") or "reddit")
        # Keep diverse cross-forum coverage: don't let HN drown out Reddit & web review forums
        if has_reddit_or_forums and src == "hackernews" and src_counts.get(src, 0) >= 2:
            continue
        if len(present_sources) >= 2 and src == "reddit" and src_counts.get(src, 0) >= 6:
            continue
        if len(present_sources) >= 2 and src == "exa" and src_counts.get(src, 0) >= 3:
            continue

        # Avoid too many comments from the exact same thread drowning out other threads
        post_base = item["permalink"].split("/_/")[0]
        if url_counts.get(post_base, 0) >= 2:
            continue
        cand_tokens = _content_token_set(item["text"])
        if _is_near_duplicate(cand_tokens, accepted_owner_tokens):
            continue
        selected_owners.append(item)
        accepted_owner_tokens.append(cand_tokens)
        url_counts[post_base] = url_counts.get(post_base, 0) + 1
        src_counts[src] = src_counts.get(src, 0) + 1
        if len(selected_owners) >= _MAX_OWNER_SNIPPETS:
            break

    # Backfill if strict source caps left open slots
    if len(selected_owners) < _MAX_OWNER_SNIPPETS:
        selected_links = {x["permalink"] for x in selected_owners}
        for item in owners:
            if item["permalink"] in selected_links:
                continue
            cand_tokens = _content_token_set(item["text"])
            if _is_near_duplicate(cand_tokens, accepted_owner_tokens):
                continue
            selected_owners.append(item)
            accepted_owner_tokens.append(cand_tokens)
            selected_links.add(item["permalink"])
            if len(selected_owners) >= _MAX_OWNER_SNIPPETS:
                break

    accepted_spec_tokens: list[set[str]] = []
    selected_specs: list[dict[str, Any]] = []
    for item in specs:
        cand_tokens = _content_token_set(item["text"])
        if _is_near_duplicate(cand_tokens, accepted_spec_tokens):
            continue
        selected_specs.append(item)
        accepted_spec_tokens.append(cand_tokens)
        if len(selected_specs) >= _MAX_SPEC_SNIPPETS:
            break

    selected = selected_owners + selected_specs
    for idx, item in enumerate(selected, start=1):
        item["source_id"] = f"S{idx}"
        # Drop bulky raw_body once scored
        item.pop("raw_body", None)

    verified = len(selected)
    dropped = max(0, scanned - verified)
    telemetry = Telemetry(
        scanned=scanned,
        dropped=dropped,
        verified=verified,
        authors_checked=authors_checked,
    )

    breakdown_counts = {
        "reddit": 0,
        "hackernews": 0,
        "stackexchange": 0,
        "exa": 0,
        "stores": 0,
    }
    for item in selected:
        src = item.get("source", "reddit")
        if src in breakdown_counts:
            breakdown_counts[src] += 1

    return selected, telemetry, SourceBreakdown(**breakdown_counts)


def clean_and_score_evidence(
    raw_items: list[dict[str, Any]],
    core_tokens: list[str] | None = None,
    variant_tokens: list[str] | None = None,
    user_priority: str = "Best Value",
    user_priorities: list[str] | None = None,
    specific_query: str = "",
) -> tuple[list[dict[str, Any]], Telemetry, SourceBreakdown]:
    """Convenience one-shot wrapper combining Stage 1 pre-filter and Stage 2 scoring."""
    prefiltered, scanned = prefilter_community_evidence(
        raw_items,
        core_tokens=core_tokens,
        variant_tokens=variant_tokens,
        user_priority=user_priority,
        user_priorities=user_priorities,
        specific_query=specific_query,
    )
    return score_and_finalize_evidence(prefiltered, scanned, authors_checked=0)


_GENERIC_STORE_REVIEW_RE = re.compile(
    r"^(?:[1-5](?:\.[0-9])?/5:\s*)?"
    r"(?:good|nice|super|awesome|best|ok|okay|great|bad|worst|amazing|excellent|superb|"
    r"value\s+for\s+money|worth\s+(?:it|buying)|good\s+product|nice\s+product|very\s+good|very\s+nice)"
    r"[.!,\s]*$",
    re.IGNORECASE,
)

_MAX_PAGE_REVIEWS = 3
_MAX_COUNTERPART_REVIEWS = 3
_MAX_STORE_REVIEW_CHARS = 240


def select_and_rank_store_reviews(
    page_reviews: list[Any] | None = None,
    counterpart_reviews: list[dict[str, Any]] | None = None,
    current_url: str = "",
    user_priorities: list[str] | None = None,
    specific_query: str = "",
    start_source_num: int = 1,
) -> list[dict[str, Any]]:
    """Rank on-page + counterpart store reviews, score authenticity, and assign [S#] IDs."""
    url_lower = (current_url or "").lower()
    if "amazon." in url_lower:
        current_platform = "Amazon"
    elif "flipkart." in url_lower:
        current_platform = "Flipkart"
    elif "croma." in url_lower:
        current_platform = "Croma"
    elif "nykaa." in url_lower:
        current_platform = "Nykaa"
    elif "myntra." in url_lower:
        current_platform = "Myntra"
    else:
        current_platform = "Store Page"

    def _score_review(
        text: str,
        *,
        verified_purchase: bool = False,
        helpful_votes: int = 0,
    ) -> tuple[float, SeverityTier, int, list[str]]:
        sev = classify_evidence_severity(text)
        weight = _SEVERITY_WEIGHTS.get(sev, 1.0)
        if matches_user_priority(text, user_priorities):
            weight *= 1.3
        if matches_specific_query(text, specific_query):
            weight *= 1.4
        if verified_purchase:
            weight *= 1.25
        if helpful_votes > 0:
            weight *= 1.0 + min(0.6, 0.15 * math.log1p(helpful_votes))

        # Store review authenticity score (0-100)
        auth = 52
        reasons: list[str] = []
        if verified_purchase:
            auth += 22
            reasons.append("Verified Purchase")
        if helpful_votes >= 5:
            auth += 12
            reasons.append(f"{helpful_votes} found helpful")
        elif helpful_votes >= 1:
            auth += 6
            reasons.append(f"{helpful_votes} helpful")
        if len(text.split()) >= 25:
            auth += 10
            reasons.append("Detailed buyer review")
        elif len(text.split()) >= 12:
            auth += 5
        if _DURATION_EXPERIENCE_RE.search(text):
            auth += 6
            reasons.append("Long-term usage noted")
        if _HYPE_ONLY_RE.search(text):
            auth -= 15
            reasons.append("Generic hype phrasing")

        auth = max(20, min(98, auth))
        if not reasons:
            reasons.append("Customer review")
        return weight, sev, auth, reasons

    accepted_tokens: list[set[str]] = []

    # 1. On-page buyer reviews
    scored_page: list[tuple[float, dict[str, Any]]] = []
    for raw in page_reviews or []:
        if isinstance(raw, dict):
            title_part = re.sub(r"\s+", " ", str(raw.get("title") or "").strip())
            body_part = re.sub(r"\s+", " ", str(raw.get("body") or "").strip())
            rating_val = raw.get("rating")
            verified = bool(raw.get("verified_purchase", False))
            helpful = int(raw.get("helpful_votes") or 0)
            date_str = str(raw.get("date") or "").strip()
            rating_prefix = f"{rating_val}/5: " if rating_val else ""
            full_text = (
                f"{rating_prefix}{title_part} — {body_part}"
                if title_part and body_part
                else f"{rating_prefix}{body_part or title_part}"
            )
        else:
            full_text = re.sub(r"\s+", " ", str(raw or "").strip())
            title_part = f"{current_platform} Buyer Review"
            verified = "verified purchase" in full_text.lower() or "certified buyer" in full_text.lower()
            helpful = 0
            date_str = ""

        if len(full_text) < 20 or _GENERIC_STORE_REVIEW_RE.match(full_text):
            continue
        if _has_spam_or_listicle(full_text):
            continue

        trimmed = _trim_text(full_text, _MAX_STORE_REVIEW_CHARS)
        weight, sev, auth, reasons = _score_review(
            trimmed, verified_purchase=verified, helpful_votes=helpful
        )
        tier: Literal["High Trust", "Genuine", "Caution"] = (
            "High Trust" if auth >= 76 else ("Genuine" if auth >= 54 else "Caution")
        )
        scored_page.append(
            (
                weight,
                {
                    "store_source": f"{current_platform} (on-page)",
                    "platform": current_platform,
                    "platform_label": f"{current_platform} (on-page)",
                    "title": title_part or f"{current_platform} Customer Review",
                    "severity": sev,
                    "text": trimmed,
                    "url": current_url or "",
                    "upvotes": helpful,
                    "date": date_str,
                    "authenticity_score": auth,
                    "authenticity_tier": tier,
                    "authenticity_reasons": reasons,
                },
            )
        )

    scored_page.sort(key=lambda pair: pair[0], reverse=True)
    selected_page: list[dict[str, Any]] = []
    for _, item in scored_page:
        toks = _content_token_set(item["text"])
        if _is_near_duplicate(toks, accepted_tokens):
            continue
        accepted_tokens.append(toks)
        selected_page.append(item)
        if len(selected_page) >= _MAX_PAGE_REVIEWS:
            break

    # 2. Counterpart store reviews
    scored_counterpart: list[tuple[float, dict[str, Any]]] = []
    for raw_item in counterpart_reviews or []:
        if not isinstance(raw_item, dict):
            continue
        text = re.sub(r"\s+", " ", str(raw_item.get("text") or "").strip())
        url = str(raw_item.get("url") or "").strip()
        if len(text) < 20 or not url.startswith("http") or _GENERIC_STORE_REVIEW_RE.match(text):
            continue
        if _has_spam_or_listicle(text, url):
            continue

        trimmed = _trim_text(text, _MAX_STORE_REVIEW_CHARS)
        verified = (
            "verified" in trimmed.lower() or "certified buyer" in trimmed.lower()
        )
        weight, sev, auth, reasons = _score_review(trimmed, verified_purchase=verified)
        tier = "High Trust" if auth >= 76 else ("Genuine" if auth >= 54 else "Caution")
        platform = str(raw_item.get("platform") or "Store")
        scored_counterpart.append(
            (
                weight,
                {
                    "store_source": str(raw_item.get("store_source") or f"{platform} Store Review"),
                    "platform": platform,
                    "platform_label": f"{platform} (cross-store)",
                    "title": str(raw_item.get("title") or f"{platform} Customer Review"),
                    "severity": sev,
                    "text": trimmed,
                    "url": url,
                    "upvotes": 0,
                    "authenticity_score": auth,
                    "authenticity_tier": tier,
                    "authenticity_reasons": reasons,
                },
            )
        )

    scored_counterpart.sort(key=lambda pair: pair[0], reverse=True)
    selected_counterpart: list[dict[str, Any]] = []
    for _, item in scored_counterpart:
        toks = _content_token_set(item["text"])
        if _is_near_duplicate(toks, accepted_tokens):
            continue
        accepted_tokens.append(toks)
        selected_counterpart.append(item)
        if len(selected_counterpart) >= _MAX_COUNTERPART_REVIEWS:
            break

    combined = selected_page + selected_counterpart
    for offset, item in enumerate(combined):
        item["source_id"] = f"S{start_source_num + offset}"
    return combined


def evaluate_seller_safety(
    seller_name: str,
    return_policy: str,
    seller_rating: str = "",
    seller_badges: list[str] | None = None,
    current_url: str = "",
) -> SellerSafety:
    """Evaluate seller reliability using seller identity, rating, fulfillment badges, & return policy."""
    clean_seller = (seller_name or "").strip()
    policy_clean = (return_policy or "").strip()
    policy_lower = policy_clean.lower()
    rating_clean = (seller_rating or "").strip()
    badges = [str(b).strip() for b in (seller_badges or []) if str(b).strip()]
    badges_lower = " ".join(badges).lower()
    url_lower = (current_url or "").lower()

    warnings: list[str] = []
    positive_signals: list[str] = []
    trust_score = 72
    high_risk_flags = 0
    medium_risk_flags = 0

    # Seller identity
    if not clean_seller or clean_seller.lower() in {"unknown", "n/a", "none"}:
        if any(d in url_lower for d in ("croma.com", "reliancedigital.in", "nykaa.com", "apple.com", "samsung.com")):
            host = _extract_domain(current_url)
            clean_seller = host or "Direct Retailer"
            positive_signals.append("Direct authorized retailer storefront")
            trust_score += 12
        else:
            warnings.append(
                "Seller name not detected on page; verify storefront rating and brand warranty authorization before ordering."
            )
            medium_risk_flags += 1
            trust_score -= 14
    else:
        known_authorized = (
            "appario", "cocoblu", "clicktech", "retailnet", "supercomnet", "btpld",
            "treasure haul", "rk world", "amazon", "flipkart", "croma", "reliance",
            "nykaa", "official", "brand store", "apple", "samsung", "sony", "oneplus",
        )
        if any(k in clean_seller.lower() for k in known_authorized):
            positive_signals.append(f"Recognized high-volume/authorized seller ({clean_seller})")
            trust_score += 12

    # Fulfillment / Assurance badges
    if any(b in badges_lower for b in ("fulfilled", "assured", "official", "authorized", "prime")):
        positive_signals.append(f"Platform protection badge: {', '.join(badges[:2])}")
        trust_score += 10

    # Seller rating parsing (e.g., "4.6/5" or "88% positive")
    if rating_clean:
        pct_m = re.search(r"(\d{2,3})\s*%", rating_clean)
        star_m = re.search(r"([1-5](?:\.[0-9])?)\s*(?:/\s*5|★|out\s+of\s+5)?", rating_clean)
        if pct_m:
            pct = int(pct_m.group(1))
            if pct >= 85:
                positive_signals.append(f"Strong seller feedback ({rating_clean})")
                trust_score += 8
            elif pct < 70:
                warnings.append(f"Low seller positive rating ({rating_clean}) — higher risk of fulfillment or returns issues.")
                high_risk_flags += 1
                trust_score -= 22
            else:
                warnings.append(f"Mixed seller feedback ({rating_clean}); check recent seller reviews.")
                medium_risk_flags += 1
                trust_score -= 8
        elif star_m:
            st = float(star_m.group(1))
            if st >= 4.2:
                positive_signals.append(f"High seller rating ({st:.1f}/5)")
                trust_score += 8
            elif st < 3.6:
                warnings.append(f"Below-average seller rating ({st:.1f}/5).")
                high_risk_flags += 1
                trust_score -= 20

    # Return policy checks
    if "service center replacement" in policy_lower or "service centre replacement" in policy_lower:
        warnings.append(
            "Service center replacement only: defective units must go to a brand service center rather than easy marketplace return."
        )
        high_risk_flags += 1
        trust_score -= 18

    if "non-returnable" in policy_lower or "non returnable" in policy_lower:
        warnings.append(
            "Marked non-returnable: refunds or standard returns are not accepted after delivery."
        )
        high_risk_flags += 1
        trust_score -= 22

    if "no return" in policy_lower or "no returns" in policy_lower or "no refund" in policy_lower:
        warnings.append(
            "States no returns/no refunds, leaving limited buyer protection if defective."
        )
        high_risk_flags += 1
        trust_score -= 22

    if "open box" in policy_lower or "open-box" in policy_lower:
        warnings.append(
            "Open-box delivery: inspect seal, physical condition, and serial/IMEI before sharing the OTP."
        )
        medium_risk_flags += 1
        trust_score -= 6

    if (
        "replacement only" in policy_lower
        and "service center replacement" not in policy_lower
        and "service centre replacement" not in policy_lower
    ):
        warnings.append(
            "Replacement-only policy: cash refunds are typically unavailable once delivered."
        )
        medium_risk_flags += 1
        trust_score -= 8

    if re.search(r"\b(?:7|10|14|15|30)[- ]?days?\s+(?:return|refund|easy\s+return)", policy_lower):
        positive_signals.append("Standard return/refund window detected")
        trust_score += 8

    trust_score = max(10, min(98, trust_score))
    if high_risk_flags >= 1 or trust_score < 50:
        risk_level: Literal["low", "medium", "high"] = "high"
    elif medium_risk_flags >= 1 or trust_score < 72:
        risk_level = "medium"
    else:
        risk_level = "low"

    return SellerSafety(
        seller_name=clean_seller or "Unknown Seller",
        risk_level=risk_level,
        trust_score=trust_score,
        seller_rating=rating_clean,
        fulfillment_badges=badges[:4],
        return_policy=policy_clean[:180],
        positive_signals=positive_signals[:4],
        warnings=warnings[:4],
    )
