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
    "desidime.com",
    "slickdeals.net",
}

_GENUINE_OWNER_RE = re.compile(
    r"\b(?:"
    r"i\s+bought|my\s+unit|using\s+since|i\s+own|i'?ve\s+been\s+using|been\s+using|"
    r"after|months?|weeks?|returned|switched|regret|"
    r"battery|heating|broke|broken|irritation|breakout|breakouts|rashes?|purging|allergic"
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
_MIN_WORDS = 15
_MIN_OFFICIAL_SPEC_WORDS = 8
_MAX_OWNER_SNIPPETS = 6
_MAX_SPEC_SNIPPETS = 2
_MAX_OWNER_CHARS = 240
_MAX_SPEC_CHARS = 200
_MAX_TITLE_CHARS = 80
_MAX_BULLET_COUNT = 5
_MAX_BULLET_CHARS = 120
_NEAR_DUP_THRESHOLD = 0.65
_MIN_PRODUCT_MATCH = 0.60
_HALF_LIFE_DECAY_RATE = 0.00385  # ln(2) / 180 days (~180-day half-life)
_MAX_SINGLE_SOURCE_SHARE = 0.60
_MAX_SINGLE_WEB_DOMAIN_ITEMS = 3

_SEVERITY_WEIGHTS: dict[SeverityTier, float] = {
    "dealbreaker": 1.65,
    "usability": 1.0,
    "cosmetic": 0.45,
}
_OFFICIAL_SPEC_BOOST = 1.35
_PRIORITY_MATCH_BOOST = 1.35
_SPECIFIC_QUERY_BOOST = 1.45

_DEALBREAKER_RE = re.compile(
    r"\b(?:"
    r"battery\s+(?:drain|draining|swelling|swollen|bulg\w*|died|failure|degrad\w*|health\s+drop)|"
    r"drains?\s+(?:fast|quickly|rapidly|overnight)|"
    r"overheat\w*|thermal\s+throttl\w*|throttl\w*|heating\s+issue|runs?\s+very\s+hot|"
    r"green\s+line|pink\s+line|burn[- ]in|dead\s+pixel|screen\s+(?:flicker|failure|died|black|issue)|"
    r"display\s+(?:failure|died|flicker|issue|green\s+tint)|ghost\s+touch|touch\s+stopped|"
    r"charging\s+port|usb\s+port\s+(?:fail\w*|loose|broken)|stopped\s+charging|won'?t\s+charge|not\s+charging|"
    r"motherboard|board\s+failure|bootloop|bricked|won'?t\s+turn\s+on|"
    r"irritation|breakout\w*|rashes?|allergic|burning\s+sensation|chemical\s+burn|hair\s+fall|side\s+effects?|"
    r"after\s+(?:a\s+few\s+)?(?:\d+\s+)?months?|months?\s+later|weeks?\s+later|"
    r"died\s+after|stopped\s+working|failed\s+after|defective\s+unit|rma|warranty\s+claim"
    r")\b",
    re.IGNORECASE,
)

_COSMETIC_RE = re.compile(
    r"\b(?:"
    r"plastic\s+back|polycarbonate\s+back|metal\s+back|aluminum\s+frame|aluminium\s+frame|"
    r"back\s+(?:panel|cover)\s+(?:material|feels?|is\s+plastic|is\s+glass)|"
    r"glossy\s+(?:finish|back)|matte\s+finish|fingerprint\s+magnet|smudges?|"
    r"box\s+contents?|in\s+the\s+box|packaging|dented\s+box|shipping\s+(?:damage|scuff\w*|dent\w*)|"
    r"delivery\s+(?:scuff\w*|dent\w*|scratch\w*)|minor\s+scuff\w*|cosmetic\s+(?:issue|defect|blemish|scuff)"
    r")\b",
    re.IGNORECASE,
)

_USABILITY_RE = re.compile(
    r"\b(?:"
    r"camera|low\s+light|autofocus|shutter\s+lag|zoom|portrait|night\s+mode|video\s+stabiliz\w*|"
    r"mic(?:rophone)?|call\s+quality|speaker|audio|bluetooth|noise\s+cancell\w*|\banc\b|"
    r"software|ui\s+lag|stutter\w*|bloatware|buggy|ads\s+in\s+ui|jitter|frame\s+drop|fingerprint\s+sensor|haptics|"
    r"charging\s+speed|slow\s+charg\w*|fast\s+charg\w*|ergonomic\w*|heavy|bulky|slippery|curved\s+screen|"
    r"texture|fragrance|absorbs?|sticky|greasy|white\s+cast"
    r")\b",
    re.IGNORECASE,
)

_PRIORITY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "battery": (
        "battery",
        "sot",
        "screen on time",
        "mah",
        "charging",
        "charger",
        "standby",
        "drain",
        "endurance",
        "watt",
    ),
    "camera": (
        "camera",
        "photo",
        "video",
        "lens",
        "zoom",
        "low light",
        "night mode",
        "portrait",
        "sensor",
        "ois",
        "megapixel",
    ),
    "performance": (
        "performance",
        "gaming",
        "fps",
        "snapdragon",
        "dimensity",
        "chipset",
        "throttl",
        "thermal",
        "lag",
        "benchmark",
        "processor",
        "gpu",
        "cpu",
        "ryzen",
    ),
    "display": (
        "display",
        "screen",
        "amoled",
        "oled",
        "ltpo",
        "brightness",
        "nits",
        "120hz",
        "refresh rate",
        "green line",
        "flicker",
    ),
    "thermals": (
        "thermal",
        "throttl",
        "heating",
        "overheat",
        "fan noise",
        "cooling",
        "temp",
        "hot",
    ),
    "sound": (
        "sound",
        "audio",
        "bass",
        "treble",
        "eq",
        "driver",
        "mic",
        "codec",
        "ldac",
    ),
    "anc": (
        "anc",
        "noise cancell",
        "transparency",
        "isolation",
        "wind noise",
    ),
    "comfort": (
        "comfort",
        "fit",
        "clamp",
        "ear tip",
        "weight",
        "heavy",
        "ergonomic",
    ),
    "best value": (
        "value",
        "worth",
        "price",
        "bang for buck",
        "alternative",
        "cheaper",
        "budget",
        "deal",
        "overpriced",
        "better option",
    ),
    "cheapest": (
        "cheaper",
        "cheapest",
        "budget",
        "affordable",
        "price",
        "cost",
        "discount",
        "value",
        "save money",
        "alternative",
    ),
}

_TIER_MODIFIERS = {
    "pro",
    "plus",
    "ultra",
    "max",
    "mini",
    "lite",
    "air",
    "fe",
    "se",
    "neo",
    "ce",
    "gt",
    "xl",
    "fold",
    "flip",
    "ti",
    "super",
    "studio",
    "extreme",
    "edge",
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
    """Trim title (<=80 chars) and keep top 5 concrete spec bullets (<=120 chars each)."""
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


def has_genuine_owner_signal(text: str) -> bool:
    """Return True if snippet shows genuine first-person ownership or real-use signal."""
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
    """Classify an evidence snippet into 'dealbreaker', 'usability', or 'cosmetic'."""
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
    """Return True if snippet matches any active user priority."""
    if not user_priorities:
        return False

    if isinstance(user_priorities, str):
        priorities = [user_priorities]
    else:
        priorities = list(user_priorities)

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
            tokens = [
                tok for tok in re.findall(r"[a-z0-9]+", clean_priority) if len(tok) >= 3
            ]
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
    """Detect whether the text discusses a sibling tier/model variant instead of the target."""
    if not text_tokens:
        return False

    norm_core = [t.lower() for t in core_tokens if t]
    norm_variants = [t.lower() for t in variant_tokens if t]
    target_all = set(norm_core) | set(norm_variants)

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
    """Compute product relevance score P_match in [0.0, 1.0].

    Formula:
      0.4 * core_overlap + 0.6 * variant_overlap
    Multiplied by 0.25 if a conflicting sibling variant is detected.
    """
    norm_core = [t.strip().lower() for t in (core_tokens or []) if t and t.strip()]
    norm_variants = [
        t.strip().lower() for t in (variant_tokens or []) if t and t.strip()
    ]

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


def compute_evidence_weight(
    item: dict[str, Any],
    p_match: float,
    now_utc: float,
    severity: SeverityTier = "usability",
    priority_match: bool = False,
    specific_query_match: bool = False,
) -> float:
    """Compute time-decayed, severity-aware, and priority/query-boosted evidence weight."""
    try:
        score = int(float(item.get("score") or 0))
    except (TypeError, ValueError):
        score = 0

    try:
        created_utc = float(item.get("created_utc") or 0.0)
    except (TypeError, ValueError):
        created_utc = 0.0

    age_days = (
        max(0.0, (now_utc - created_utc) / 86400.0) if created_utc > 0 else 365.0
    )
    base_weight = (
        p_match * math.log1p(max(0, score)) * math.exp(-_HALF_LIFE_DECAY_RATE * age_days)
    )
    severity_multiplier = _SEVERITY_WEIGHTS.get(severity, 1.0)
    priority_multiplier = _PRIORITY_MATCH_BOOST if priority_match else 1.0
    query_multiplier = _SPECIFIC_QUERY_BOOST if specific_query_match else 1.0
    spec_multiplier = _OFFICIAL_SPEC_BOOST if item.get("is_official_spec") else 1.0

    return float(
        base_weight
        * severity_multiplier
        * priority_multiplier
        * query_multiplier
        * spec_multiplier
    )


def clean_and_score_evidence(
    raw_items: list[dict[str, Any]],
    core_tokens: list[str] | None = None,
    variant_tokens: list[str] | None = None,
    user_priority: str = "Best Value",
    user_priorities: list[str] | None = None,
    specific_query: str = "",
) -> tuple[list[dict[str, Any]], Telemetry, SourceBreakdown]:
    """Filter paid/spam/non-owner noise, deduplicate >65% overlap, and enforce strict token caps.

    Caps:
      - Up to 6 genuine owner snippets (<= 240 chars each)
      - Up to 2 reference spec snippets (<= 200 chars each)
    """
    scanned = len(raw_items)
    now_utc = time.time()

    effective_priorities = [
        p.strip() for p in (user_priorities or []) if p and p.strip()
    ]
    if not effective_priorities and user_priority and user_priority.strip():
        effective_priorities = [user_priority.strip()]

    best_owner_by_text: dict[str, tuple[float, float, int, float, dict[str, Any]]] = {}
    best_spec_by_text: dict[str, tuple[float, float, int, float, dict[str, Any]]] = {}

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

        permalink = str(item.get("permalink") or item.get("url") or "")
        if _has_spam_or_listicle(text, permalink):
            continue

        # Community threads must show genuine first-person/ownership signals.
        if not is_official_spec and not has_genuine_owner_signal(text):
            continue

        p_match = compute_product_match(
            text,
            core_tokens or [],
            variant_tokens or [],
        )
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

        source_raw = str(item.get("source") or "reddit").strip().lower()
        source = (
            source_raw
            if source_raw in {"reddit", "hackernews", "stackexchange", "exa"}
            else "reddit"
        )
        community = str(item.get("community") or item.get("subreddit") or "")
        domain = _extract_domain(permalink) or community.lower() or source
        is_alt = bool(item.get("is_alternative_thread", False))

        severity = classify_evidence_severity(text)
        priority_hit = matches_user_priority(text, effective_priorities)
        query_hit = matches_specific_query(text, specific_query)

        weight = compute_evidence_weight(
            {
                "score": score_val,
                "created_utc": created_val,
                "is_official_spec": is_official_spec,
            },
            p_match,
            now_utc,
            severity=severity,
            priority_match=priority_hit,
            specific_query_match=query_hit,
        )

        capped_text = _trim_text(
            text, _MAX_SPEC_CHARS if is_official_spec else _MAX_OWNER_CHARS
        )

        normalized_item = {
            "source": source,
            "community": community,
            "domain": domain,
            "text": capped_text,
            "score": score_val,
            "created_utc": created_val,
            "permalink": permalink,
            "is_alternative_thread": is_alt,
            "is_official_spec": is_official_spec,
            "severity": severity,
            "matches_priority": priority_hit or query_hit,
            "p_match": p_match,
            "weight": round(weight, 4),
        }

        key = _dedup_key(text)
        candidate = (weight, p_match, score_val, created_val, normalized_item)
        target_map = best_spec_by_text if is_official_spec else best_owner_by_text
        existing = target_map.get(key)
        if existing is None or candidate[:4] > existing[:4]:
            target_map[key] = candidate

    ranked_owners = sorted(
        best_owner_by_text.values(),
        key=lambda entry: (entry[0], entry[1], entry[2], entry[3]),
        reverse=True,
    )
    ranked_specs = sorted(
        best_spec_by_text.values(),
        key=lambda entry: (entry[0], entry[1], entry[2], entry[3]),
        reverse=True,
    )

    # Select up to 6 genuine owner snippets with cross-source/domain caps + >65% near-dup drop.
    present_sources = {entry[4]["source"] for entry in ranked_owners}
    present_domains = {entry[4]["domain"] for entry in ranked_owners if entry[4]["domain"]}
    enforce_source_cap = len(present_sources) >= 2
    enforce_domain_cap = len(present_domains) >= 2
    max_per_source = max(1, int(math.floor(_MAX_OWNER_SNIPPETS * _MAX_SINGLE_SOURCE_SHARE)))

    source_counts: dict[str, int] = {}
    domain_counts: dict[str, int] = {}
    accepted_owner_tokens: list[set[str]] = []
    selected_owners: list[dict[str, Any]] = []

    for entry in ranked_owners:
        item_dict = entry[4]
        src = item_dict["source"]
        dom = item_dict["domain"]

        if enforce_source_cap and source_counts.get(src, 0) >= max_per_source:
            continue
        if enforce_domain_cap and dom:
            dom_cap = max_per_source if dom == "reddit.com" else _MAX_SINGLE_WEB_DOMAIN_ITEMS
            if domain_counts.get(dom, 0) >= dom_cap:
                continue

        cand_tokens = _content_token_set(item_dict["text"])
        if _is_near_duplicate(cand_tokens, accepted_owner_tokens):
            continue

        selected_owners.append(item_dict)
        accepted_owner_tokens.append(cand_tokens)
        source_counts[src] = source_counts.get(src, 0) + 1
        if dom:
            domain_counts[dom] = domain_counts.get(dom, 0) + 1
        if len(selected_owners) >= _MAX_OWNER_SNIPPETS:
            break

    # Select up to 2 reference spec snippets with near-dup drop.
    accepted_spec_tokens: list[set[str]] = []
    selected_specs: list[dict[str, Any]] = []
    for entry in ranked_specs:
        item_dict = entry[4]
        cand_tokens = _content_token_set(item_dict["text"])
        if _is_near_duplicate(cand_tokens, accepted_spec_tokens):
            continue
        selected_specs.append(item_dict)
        accepted_spec_tokens.append(cand_tokens)
        if len(selected_specs) >= _MAX_SPEC_SNIPPETS:
            break

    selected = selected_owners + selected_specs
    verified = len(selected)
    dropped = scanned - verified
    telemetry = Telemetry(scanned=scanned, dropped=dropped, verified=verified)

    breakdown_counts = {"reddit": 0, "hackernews": 0, "stackexchange": 0, "exa": 0}
    for item_dict in selected:
        src = item_dict["source"]
        if src in breakdown_counts:
            breakdown_counts[src] += 1

    source_breakdown = SourceBreakdown(**breakdown_counts)
    return selected, telemetry, source_breakdown


_GENERIC_STORE_REVIEW_RE = re.compile(
    r"^(?:[1-5](?:\.[0-9])?/5:\s*)?"
    r"(?:good|nice|super|awesome|best|ok|okay|great|bad|worst|amazing|excellent|superb|"
    r"value\s+for\s+money|worth\s+(?:it|buying)|good\s+product|nice\s+product|very\s+good|very\s+nice)"
    r"[.!,\s]*$",
    re.IGNORECASE,
)

_MAX_PAGE_REVIEWS = 2
_MAX_COUNTERPART_REVIEWS = 2
_MAX_STORE_REVIEW_CHARS = 180


def select_and_rank_store_reviews(
    page_reviews: list[str] | None = None,
    counterpart_reviews: list[dict[str, Any]] | None = None,
    current_url: str = "",
    user_priorities: list[str] | None = None,
    specific_query: str = "",
) -> list[dict[str, Any]]:
    """Deduplicate and severity-rank up to 2 on-page + 2 counterpart store reviews (<=180 chars each)."""
    url_lower = (current_url or "").lower()
    if "amazon." in url_lower:
        current_platform = "Amazon (current page)"
    elif "flipkart." in url_lower:
        current_platform = "Flipkart (current page)"
    else:
        current_platform = "Current Store Buyer"

    def _score_review(text: str) -> tuple[float, SeverityTier]:
        sev = classify_evidence_severity(text)
        weight = _SEVERITY_WEIGHTS.get(sev, 1.0)
        if matches_user_priority(text, user_priorities):
            weight *= _PRIORITY_MATCH_BOOST
        if matches_specific_query(text, specific_query):
            weight *= _SPECIFIC_QUERY_BOOST
        return weight, sev

    accepted_tokens: list[set[str]] = []

    # 1. Rank & cap on-page buyer reviews (max 2)
    scored_page: list[tuple[float, dict[str, Any]]] = []
    for raw in page_reviews or []:
        text = re.sub(r"\s+", " ", str(raw or "").strip())
        if len(text) < 20 or _GENERIC_STORE_REVIEW_RE.match(text):
            continue
        if _has_spam_or_listicle(text):
            continue
        trimmed = _trim_text(text, _MAX_STORE_REVIEW_CHARS)
        weight, sev = _score_review(trimmed)
        scored_page.append(
            (
                weight,
                {
                    "store_source": "Current Store Buyer",
                    "platform_label": current_platform,
                    "severity": sev,
                    "text": trimmed,
                    "url": current_url or "",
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

    # 2. Rank & cap counterpart store reviews (max 2)
    scored_counterpart: list[tuple[float, dict[str, Any]]] = []
    for raw_item in counterpart_reviews or []:
        if not isinstance(raw_item, dict):
            continue
        text = re.sub(r"\s+", " ", str(raw_item.get("text") or "").strip())
        if len(text) < 20 or _GENERIC_STORE_REVIEW_RE.match(text):
            continue
        url = str(raw_item.get("url") or "")
        if _has_spam_or_listicle(text, url):
            continue
        trimmed = _trim_text(text, _MAX_STORE_REVIEW_CHARS)
        weight, sev = _score_review(trimmed)
        store_src = str(raw_item.get("store_source") or "Counterpart Store Review")
        platform = str(raw_item.get("platform") or "")
        if not platform:
            platform = "Flipkart" if "flipkart" in store_src.lower() else "Amazon"
        scored_counterpart.append(
            (
                weight,
                {
                    "store_source": store_src,
                    "platform_label": f"{platform} (same model)",
                    "severity": sev,
                    "text": trimmed,
                    "url": url,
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

    return selected_page + selected_counterpart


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
