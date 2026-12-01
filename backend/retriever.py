import asyncio
import html
import json
import logging
import math
import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from dotenv import load_dotenv

try:
    from exa_py import AsyncExa
except ImportError:
    AsyncExa = None  # type: ignore[assignment]

try:
    from backend.filter import compute_product_match
except ImportError:
    from filter import compute_product_match

logger = logging.getLogger(__name__)

# Load backend/.env reliably regardless of current working directory.
load_dotenv(Path(__file__).resolve().parent / ".env")
load_dotenv()

ARCTIC_SHIFT_POSTS_URL = "https://arctic-shift.photon-reddit.com/api/posts/search"
ARCTIC_SHIFT_TREE_URL = "https://arctic-shift.photon-reddit.com/api/comments/tree"
ARCTIC_SHIFT_COMMENTS_URL = "https://arctic-shift.photon-reddit.com/api/comments/search"
ARCTIC_SHIFT_USERS_URL = "https://arctic-shift.photon-reddit.com/api/users/search"
REDDIT_SEARCH_URL = "https://www.reddit.com/search.json"
REDDIT_USER_ABOUT_URL = "https://www.reddit.com/user/{author}/about.json"
HN_ALGOLIA_URL = "https://hn.algolia.com/api/v1/search"
STACKEXCHANGE_SEARCH_URL = "https://api.stackexchange.com/2.3/search/advanced"
EXA_SEARCH_URL = "https://api.exa.ai/search"
SERPER_SEARCH_URL = "https://google.serper.dev/search"

COMMENT_FIELDS = (
    "id,body,score,created_utc,permalink,subreddit,author,link_id,parent_id,controversiality"
)
POST_FIELDS = (
    "id,title,selftext,score,num_comments,created_utc,permalink,subreddit,author"
)
USER_AGENT = "GroundTruth-ConsumerAudit/2.0 (by /u/groundtruth_audit)"
REQUEST_TIMEOUT_SECONDS = 5.5
DDGS_TIMEOUT_SECONDS = 7.5
AUTHOR_TIMEOUT_SECONDS = 2.5

# Strict Reddit URL validation: MUST contain /r/{sub}/comments/{post_id}/...
_VALID_REDDIT_URL_RE = re.compile(
    r"^https://www\.reddit\.com/r/[A-Za-z0-9_]+/comments/[a-z0-9]{4,12}(?:/.*)?$",
    re.IGNORECASE,
)

# In-memory TTL cache for Reddit author profiles (1 hour TTL).
_AUTHOR_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_AUTHOR_CACHE_TTL_SECONDS = 3600.0

_SPEC_PAREN_RE = re.compile(
    r"\b(?:gb|tb|mb|ram|rom|storage|mah|hz|inch|cm|mm|mp|watt|w|kg|pack|edition|"
    r"black|white|blue|gray|grey|silver|gold|green|red|pink|purple|orange|titanium|"
    r"midnight|starlight|obsidian|graphite|onyx|phantom|cosmic|emerald|pearl)\b",
    re.IGNORECASE,
)

_PROMO_TAIL_RE = re.compile(
    r"\b(?:with\s+no\s+cost\s+emi|no\s+cost\s+emi|with\s+exchange|additional\s+exchange|"
    r"bank\s+offer|combo\s+offer|free\s+delivery|limited\s+edition|new\s+launch|"
    r"latest\s+model|best\s+seller|amazon\s+special)\b.*$",
    re.IGNORECASE,
)

_TRAILING_FILLER_RE = re.compile(
    r"(?:\b(?:5g|4g|lte|ai|volte|dual\s+sim|unlocked|smartphone|mobile\s+phone|mobile|"
    r"wireless|bluetooth|true\s+wireless|tws|active\s+noise\s+cancelling|anc|"
    r"over[- ]ear|in[- ]ear|on[- ]ear|gaming\s+laptop|thin\s+and\s+light)\b\s*)+$",
    re.IGNORECASE,
)

_VARIANT_TIER_WORDS = {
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

_STOPWORDS = {"with", "for", "the", "and", "from", "new", "by", "of", "in", "on"}

_ALT_INTENT_RE = re.compile(
    r"\b(?:alternative|alternatives|instead\s+of|better\s+than|worth\s+it\s+or|versus|\bvs\.?\b)\b",
    re.IGNORECASE,
)

_AGREE_REPLY_RE = re.compile(
    r"\b(?:i\s+agree|agreed|100%|same\s+here|same\s+issue|same\s+experience|"
    r"can\s+confirm|confirmed|spot\s+on|exactly|second\s+this|this\s+is\s+true|"
    r"happened\s+to\s+me|can\s+vouch|accurate|plus\s+one|\+1|totally\s+agree|"
    r"my\s+unit\s+also|mine\s+does\s+the\s+same)\b",
    re.IGNORECASE,
)

_DISAGREE_REPLY_RE = re.compile(
    r"\b(?:disagree|not\s+true|false|wrong|actually\s+no|mine\s+doesn'?t|"
    r"never\s+had\s+this|no\s+issues?\s+with\s+mine|misleading|nonsense|bullshit|"
    r"shill|fake\s+review|paid\s+shill|completely\s+opposite|that'?s\s+not\s+accurate)\b",
    re.IGNORECASE,
)

_HTML_TAG_RE = re.compile(r"<[^>]+>")

_SE_DOMAIN_MAP: list[tuple[tuple[str, ...], list[str]]] = [
    (
        (
            "headphone",
            "earbud",
            "earphone",
            "speaker",
            "soundbar",
            "microphone",
            "mic",
            "audio",
            "dac",
            "amplifier",
            "iem",
            "tws",
            "anc",
            "wh-1000",
            "wf-1000",
        ),
        ["sound", "superuser"],
    ),
    (
        (
            "camera",
            "lens",
            "dslr",
            "mirrorless",
            "tripod",
            "canon",
            "nikon",
            "fujifilm",
            "gopro",
            "photography",
        ),
        ["photo"],
    ),
    (
        (
            "espresso",
            "coffee",
            "air fryer",
            "blender",
            "cookware",
            "skillet",
            "knife",
            "oven",
            "microwave",
            "kettle",
            "toaster",
            "kitchen",
        ),
        ["cooking"],
    ),
    (
        (
            "treadmill",
            "dumbbell",
            "barbell",
            "fitness",
            "garmin",
            "running shoe",
            "workout",
            "gym",
            "kettlebell",
        ),
        ["fitness"],
    ),
    (
        (
            "bicycle",
            "bike",
            "ebike",
            "e-bike",
            "cycling",
            "shimano",
            "derailleur",
            "helmet",
        ),
        ["bicycles"],
    ),
    (
        (
            "drill",
            "impact driver",
            "saw",
            "wrench",
            "power tool",
            "thermostat",
            "plumbing",
            "pressure washer",
            "vacuum",
            "inverter",
            "air conditioner",
        ),
        ["diy"],
    ),
    (
        (
            "laptop",
            "macbook",
            "thinkpad",
            "monitor",
            "router",
            "keyboard",
            "mouse",
            "ssd",
            "gpu",
            "cpu",
            "motherboard",
            "phone",
            "smartphone",
            "iphone",
            "android",
            "oneplus",
            "galaxy",
            "pixel",
            "charger",
            "usb",
        ),
        ["superuser", "electronics"],
    ),
]


_MID_MARKETING_CUT_RE = re.compile(
    r"\b(?:designed\s+by|powered\s+by|engineered\s+by|from\s+the\s+house\s+of|made\s+with|"
    r"wireless\s+industry|industry[- ]leading|active\s+noise\s+cancell\w*|"
    r"noise\s+cancell\w*|true\s+wireless|bluetooth\s+(?:over|in|on|head|ear|speaker)|"
    r"over[- ]ear|in[- ]ear|on[- ]ear|with\s+\d+\s*mics?|with\s+mic|hd\s+sound|"
    r"fast\s+charging|flagship|all[- ]new|ultra[- ]lightweight|for\s+men|for\s+women|"
    r"single\s+seater|two\s+seater|three\s+seater|durable\s+spring)\b.*$",
    re.IGNORECASE,
)

_TRAILING_DANGLING_WORDS = {
    "by", "with", "for", "of", "in", "on", "to", "from", "the", "and", "or", "at", "a", "an",
    "designed", "powered", "engineered", "durable", "premium", "original", "latest",
}


def extract_search_query(title: str) -> str:
    """Extract a clean, concise product search phrase from a noisy listing title."""
    raw = (title or "").strip()
    if not raw:
        return ""

    text = raw.split("|", 1)[0].strip()
    text = _PROMO_TAIL_RE.sub("", text).strip()

    def _strip_paren(match: re.Match[str]) -> str:
        inner = match.group(1).strip()
        if not inner:
            return " "
        if "," in inner or len(inner) > 6 or _SPEC_PAREN_RE.search(inner):
            return " "
        return f" {inner} "

    text = re.sub(r"\(([^)]*)\)", _strip_paren, text)
    text = re.sub(r"\[([^\]]*)\]", _strip_paren, text)

    for sep in (" - ", " – ", " — ", ",", ";"):
        if sep in text:
            head = text.split(sep, 1)[0].strip()
            if len(head.split()) >= 2:
                text = head

    cut_marketing = _MID_MARKETING_CUT_RE.sub("", text).strip(" -–—,;/")
    if len(cut_marketing.split()) >= 2:
        text = cut_marketing

    stripped = _TRAILING_FILLER_RE.sub("", text).strip(" -–—,;/")
    if len(stripped.split()) >= 2:
        text = stripped

    tokens = re.sub(r"\s+", " ", text).strip(" -–—,;/").split()
    while len(tokens) > 2 and tokens[-1].lower().strip("-.,") in _TRAILING_DANGLING_WORDS:
        tokens.pop()
    if not tokens:
        tokens = re.sub(r"\s+", " ", raw).split()

    return " ".join(tokens[:4])


def extract_product_tokens(title: str) -> tuple[str, list[str], list[str]]:
    """Return (clean_product, core_tokens, variant_tokens) from a product title."""
    clean_product = extract_search_query(title)
    if not clean_product:
        return "", [], []

    raw_tokens = re.findall(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)?", clean_product)
    core_tokens: list[str] = []
    variant_tokens: list[str] = []

    for tok in raw_tokens:
        low = tok.lower()
        if low in _STOPWORDS:
            continue
        has_digit = any(ch.isdigit() for ch in low)
        if has_digit or low in _VARIANT_TIER_WORDS:
            if low not in variant_tokens:
                variant_tokens.append(low)
        elif len(low) >= 2:
            if low not in core_tokens:
                core_tokens.append(low)

    return clean_product, core_tokens, variant_tokens


_COOLING_APPLIANCE_RE = re.compile(
    r"\b(?:air\s*cooler|desert\s*cooler|tower\s*cooler|personal\s*cooler|room\s*cooler|"
    r"window\s*ac|split\s*ac|inverter\s*ac|portable\s*ac|air\s*conditioner|"
    r"ceiling\s*fan|pedestal\s*fan|table\s*fan|wall\s*fan|exhaust\s*fan|bldc\s*fan|"
    r"tower\s*fan|honeycomb\s*pad|air\s*throw|ton\s*\d\s*star\s*(?:inverter\s*)?(?:split|window)?\s*ac)\b",
    re.IGNORECASE,
)

_PC_COOLER_GUARD_RE = re.compile(
    r"\b(?:cpu\s*cooler|laptop\s*cool(?:er|ing\s*pad)|liquid\s*cooler|aio\s*cooler|heatsink)\b",
    re.IGNORECASE,
)

_HOME_APPLIANCE_RE = re.compile(
    r"\b(?:refrigerator|fridge|washing\s*machine|washer\s*dryer|microwave|air\s*fryer|"
    r"air\s*purifier|water\s*purifier|ro\s*purifier|mixer\s*grinder|juicer\s*mixer|"
    r"induction\s*cooktop|dishwasher|vacuum\s*cleaner|robot\s*vacuum|geyser|"
    r"water\s*heater|room\s*heater|steam\s*iron|dry\s*iron|electric\s*kettle|"
    r"toaster|otg\s*oven|kitchen\s*chimney|coffee\s*maker|espresso\s*machine|"
    r"wet\s*grinder|food\s*processor|voltage\s*stabilizer)\b",
    re.IGNORECASE,
)

_FOOTWEAR_APPAREL_RE = re.compile(
    r"\b(?:running\s*shoes?|sports\s*shoes?|walking\s*shoes?|casual\s*shoes?|"
    r"formal\s*shoes?|sneakers?|loafers?|boots|sandals?|slippers?|flip\s*flops?|"
    r"clogs|crocs|footwear|shoes?\b|t-?shirt|polo\s*shirt|jeans|trousers|joggers|"
    r"hoodie|sweatshirt|jacket|blazer|kurta|kurti|saree|lehenga|backpack|luggage|"
    r"suitcase|trolley\s*bag|sunglasses)\b",
    re.IGNORECASE,
)

_BEAUTY_PERSONAL_CARE_RE = re.compile(
    r"\b(?:serum|sunscreen|moisturi[sz]er|cleanser|face\s*wash|facewash|toner|"
    r"retinol|niacinamide|salicylic|hyaluronic|glycolic|spf\s*\d+|shampoo|"
    r"conditioner|hair\s*(?:oil|mask|dryer|straightener)|body\s*(?:lotion|wash)|"
    r"perfume|deodorant|fragrance|lipstick|foundation|mascara|skincare|cosmetic|"
    r"whey\s*protein|creatine|multivitamin|supplement|trimmer|shaver|epilator|"
    r"electric\s*toothbrush)\b",
    re.IGNORECASE,
)

_LAPTOP_PC_RE = re.compile(
    r"\b(?:laptop|macbook|notebook|chromebook|ultrabook|gaming\s*laptop|desktop\s*pc|"
    r"mini\s*pc|monitor|graphics\s*card|rtx\s*\d{3,4}|gtx\s*\d{3,4}|radeon|ryzen|"
    r"intel\s*core|motherboard|nvme|internal\s*ssd|external\s*ssd|ddr[45]|"
    r"mechanical\s*keyboard|gaming\s*mouse|wi-?fi\s*router|mesh\s*router)\b",
    re.IGNORECASE,
)

_SMARTPHONE_TABLET_RE = re.compile(
    r"\b(?:smartphone|5g\s*phone|mobile\s*phone|iphone|galaxy\s*[smafz]\d|"
    r"pixel\s*\d|oneplus|redmi|realme|poco\s*[a-z0-9]|iqoo|vivo\s*[a-z0-9]|"
    r"oppo\s*[a-z0-9]|motorola|moto\s*[ge]|nothing\s*phone|ipad|tablet|galaxy\s*tab|kindle)\b",
    re.IGNORECASE,
)

_AUDIO_WEARABLE_RE = re.compile(
    r"\b(?:earbuds?|tws|true\s*wireless|headphones?|headset|earphones?|neckband|"
    r"in-?ear\s*monitor|soundbar|bluetooth\s*speaker|party\s*speaker|smart\s*speaker|"
    r"smart\s*watch|fitness\s*(?:band|tracker)|smart\s*ring|airpods|wh-1000|wf-1000)\b",
    re.IGNORECASE,
)

_CAMERA_TV_RE = re.compile(
    r"\b(?:dslr|mirrorless|action\s*camera|gopro|dash\s*cam|security\s*camera|cctv|"
    r"webcam|camera\s*lens|smart\s*tv|led\s*tv|qled\s*tv|oled\s*tv|4k\s*tv|uhd\s*tv|"
    r"google\s*tv|fire\s*tv|projector)\b",
    re.IGNORECASE,
)


def detect_product_category(
    title: str,
    bullets: list[str] | None = None,
    url: str = "",
) -> str:
    """Deterministically classify any e-commerce product into an accurate category."""
    title_text = (title or "").strip()
    url_slug = re.sub(r"[^a-z0-9]+", " ", (url or "").lower())
    bullets_text = " ".join((bullets or [])[:4])
    primary = f"{title_text} {url_slug}"
    combined = f"{primary} {bullets_text}"

    for text in (primary, combined):
        if _PC_COOLER_GUARD_RE.search(text):
            return "laptop_pc"
        if _COOLING_APPLIANCE_RE.search(text):
            return "cooling_appliance"
        if _HOME_APPLIANCE_RE.search(text):
            return "home_appliance"
        if _FOOTWEAR_APPAREL_RE.search(text):
            return "footwear_apparel"
        if _BEAUTY_PERSONAL_CARE_RE.search(text):
            return "beauty_personal_care"
        if _LAPTOP_PC_RE.search(text):
            return "laptop_pc"
        if _SMARTPHONE_TABLET_RE.search(text):
            return "smartphone_tablet"
        if _AUDIO_WEARABLE_RE.search(text):
            return "audio_wearable"
        if _CAMERA_TV_RE.search(text):
            return "camera_tv"

    return "general_goods"


def _fallback_subreddits(
    title: str,
    bullets: list[str] | None = None,
    product_category: str = "general_goods",
) -> list[str]:
    """Fallback subreddit list if post search returns no discoverable subreddits."""
    cat = product_category or detect_product_category(title, bullets)
    if cat in {"beauty_personal_care", "sensitive_beauty"}:
        return ["IndianSkincareAddicts", "SkincareAddiction", "AsianBeauty"]
    if cat == "cooling_appliance":
        return ["AirConditioners", "india", "GadgetsIndia"]
    if cat == "home_appliance":
        return ["Appliances", "BuyItForLife", "india"]
    if cat == "footwear_apparel":
        return ["Sneakers", "IndianFashionAddicts", "RunningShoeGeeks"]
    if cat == "audio_wearable":
        return ["headphones", "Earbuds", "GadgetsIndia"]
    if cat == "laptop_pc":
        return ["laptops", "LaptopDealsIndia", "GamingLaptops"]
    if cat == "smartphone_tablet":
        return ["GadgetsIndia", "Smartphones", "PickAnAndroidForMe", "oneplus"]
    if cat == "camera_tv":
        return ["4kTV", "Cameras", "hometheater"]
    return ["BuyItForLife", "india", "reviews"]


def select_stackexchange_sites(
    title: str, bullets: list[str] | None = None
) -> list[str]:
    """Map detected domain keywords to relevant Stack Exchange sites."""
    combined = f"{title or ''} {' '.join(bullets or [])}".lower()
    for keywords, sites in _SE_DOMAIN_MAP:
        if any(kw in combined for kw in keywords):
            return sites
    return ["superuser", "electronics"]


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _clean_html_text(raw: str) -> str:
    if not raw:
        return ""
    unescaped = html.unescape(raw)
    no_tags = _HTML_TAG_RE.sub(" ", unescaped)
    return re.sub(r"\s+", " ", no_tags).strip()


def _strip_reddit_prefix(raw_id: Any) -> str:
    cleaned = str(raw_id or "").strip()
    if re.match(r"^t[1-6]_", cleaned, re.IGNORECASE):
        cleaned = cleaned[3:]
    cleaned = re.sub(r"[^a-zA-Z0-9]", "", cleaned)
    return cleaned


def is_valid_reddit_url(url: str) -> bool:
    return bool(_VALID_REDDIT_URL_RE.match((url or "").strip()))


def _build_reddit_permalink(
    permalink: str,
    subreddit: str,
    post_id: str = "",
    comment_id: str = "",
) -> str:
    """Build and strictly validate a canonical Reddit discussion URL with a real post ID.

    Returns "" if no valid /r/{sub}/comments/{post_id}/... URL can be guaranteed.
    """
    clean_link = (permalink or "").strip()
    candidate = ""
    if clean_link:
        if clean_link.startswith(("http://", "https://")):
            candidate = re.sub(
                r"^https?://(?:old\.|np\.|m\.)?reddit\.com",
                "https://www.reddit.com",
                clean_link,
                flags=re.IGNORECASE,
            )
        elif clean_link.startswith("/r/"):
            candidate = f"https://www.reddit.com{clean_link}"
        elif clean_link.startswith("r/"):
            candidate = f"https://www.reddit.com/{clean_link}"

    if is_valid_reddit_url(candidate):
        return candidate

    clean_sub = re.sub(r"[^A-Za-z0-9_]", "", (subreddit or "").strip())
    clean_post = _strip_reddit_prefix(post_id)
    clean_comment = _strip_reddit_prefix(comment_id)

    if clean_sub and clean_post and len(clean_post) >= 4:
        if clean_comment and clean_comment != clean_post:
            built = (
                f"https://www.reddit.com/r/{clean_sub}/comments/"
                f"{clean_post}/_/{clean_comment}/"
            )
        else:
            built = f"https://www.reddit.com/r/{clean_sub}/comments/{clean_post}/"
        if is_valid_reddit_url(built):
            return built

    return ""


def _is_alternative_text(text: str) -> bool:
    return bool(_ALT_INTENT_RE.search(text or ""))


def _extract_host(url: str) -> str:
    try:
        host = urlparse(url or "").netloc.lower().strip()
        return host[4:] if host.startswith("www.") else host
    except ValueError:
        return ""


def _parse_iso_timestamp(value: Any) -> float:
    if not value:
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return 0.0
    try:
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        return datetime.fromisoformat(text).timestamp()
    except ValueError:
        return 0.0


# =========================================================================
# Source 1: Arctic Shift Native Posts + Preserved Reply Trees + Author Check
# =========================================================================
async def _fetch_arctic_posts(
    client: httpx.AsyncClient,
    title_query: str,
    subreddit: str = "",
    limit: int = 15,
) -> list[dict[str, Any]]:
    # Arctic Shift /api/posts/search requires subreddit or author when filtering by title.
    if not title_query.strip() or not subreddit.strip():
        return []
    params: dict[str, Any] = {
        "subreddit": subreddit.strip(),
        "title": title_query.strip(),
        "after": "2023-01-01",
        "limit": limit,
        "sort": "desc",
    }
    try:
        resp = await client.get(
            ARCTIC_SHIFT_POSTS_URL,
            params=params,
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        if resp.status_code != 200:
            logger.warning(
                "Arctic Shift posts search HTTP %s for r/%s '%s'",
                resp.status_code,
                subreddit,
                title_query,
            )
            return []
        payload = resp.json()
        if isinstance(payload, dict):
            rows = payload.get("data", [])
            return rows if isinstance(rows, list) else []
        return payload if isinstance(payload, list) else []
    except (httpx.HTTPError, ValueError, asyncio.TimeoutError) as exc:
        logger.warning("Arctic Shift posts search failed for '%s': %s", title_query, exc)
        return []


async def _fetch_reddit_public_posts(
    client: httpx.AsyncClient,
    query: str,
    limit: int = 15,
) -> list[dict[str, Any]]:
    """Lightweight Reddit JSON search fallback if Arctic Shift post search is sparse."""
    if not query.strip():
        return []
    try:
        resp = await client.get(
            REDDIT_SEARCH_URL,
            params={"q": query.strip(), "sort": "relevance", "limit": limit, "t": "all"},
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        if resp.status_code != 200:
            return []
        payload = resp.json()
        children = (
            payload.get("data", {}).get("children", [])
            if isinstance(payload, dict)
            else []
        )
        out: list[dict[str, Any]] = []
        for child in children:
            data = child.get("data") if isinstance(child, dict) else None
            if isinstance(data, dict):
                out.append(data)
        return out
    except (httpx.HTTPError, ValueError, asyncio.TimeoutError):
        return []


def _extract_direct_replies(node: dict[str, Any]) -> list[dict[str, Any]]:
    """Return immediate child comment dicts from an Arctic Shift / Reddit node."""
    raw_replies = node.get("replies")
    children: list[Any] = []
    if isinstance(raw_replies, list):
        children = raw_replies
    elif isinstance(raw_replies, dict):
        if isinstance(raw_replies.get("data"), dict):
            children = raw_replies["data"].get("children", []) or []
        elif isinstance(raw_replies.get("data"), list):
            children = raw_replies["data"]
        elif isinstance(raw_replies.get("children"), list):
            children = raw_replies["children"]
    if not children and isinstance(node.get("children"), list):
        children = node["children"]

    out: list[dict[str, Any]] = []
    for child in children:
        if not isinstance(child, dict):
            continue
        if "data" in child and isinstance(child["data"], dict):
            c_data = child["data"]
            if isinstance(c_data.get("body"), str):
                out.append(c_data)
        elif isinstance(child.get("body"), str):
            out.append(child)
    return out


def _analyze_reply_consensus(
    parent_score: int,
    direct_replies: list[dict[str, Any]],
) -> tuple[str, int, int, int, str]:
    """Inspect direct replies to measure whether the community agrees or pushes back."""
    agree_count = 0
    disagree_count = 0
    best_reply_excerpt = ""
    best_reply_score = -9999

    for rep in direct_replies:
        body = (rep.get("body") or "").strip()
        if not body or body.lower() in {"[deleted]", "[removed]"}:
            continue
        rep_score = _safe_int(rep.get("score"), 0)
        is_agree = bool(_AGREE_REPLY_RE.search(body))
        is_disagree = bool(_DISAGREE_REPLY_RE.search(body))

        if is_agree and not is_disagree:
            agree_count += 1
        elif is_disagree and not is_agree:
            disagree_count += 1
            # Strong pushback if disagreeing reply has more upvotes than parent
            if rep_score > max(3, parent_score):
                disagree_count += 1

        if rep_score > best_reply_score and len(body) >= 20:
            best_reply_score = rep_score
            best_reply_excerpt = re.sub(r"\s+", " ", body)[:140]

    total_replies = len(direct_replies)
    if agree_count > 0 and disagree_count == 0:
        consensus = "agreed"
    elif disagree_count > 0 and agree_count == 0:
        consensus = "disputed"
    elif agree_count > 0 and disagree_count > 0:
        consensus = "agreed" if agree_count >= disagree_count + 1 else "mixed"
    else:
        consensus = "none"

    return consensus, agree_count, disagree_count, total_replies, best_reply_excerpt


def _walk_comment_tree_with_context(
    node: Any,
    out: list[dict[str, Any]],
    *,
    post_id: str,
    post_title: str,
    fallback_subreddit: str,
    is_alt_thread: bool,
    depth: int = 0,
) -> None:
    """Recursively traverse Arctic Shift comment trees while preserving reply consensus."""
    if isinstance(node, list):
        for child in node:
            _walk_comment_tree_with_context(
                child,
                out,
                post_id=post_id,
                post_title=post_title,
                fallback_subreddit=fallback_subreddit,
                is_alt_thread=is_alt_thread,
                depth=depth,
            )
        return
    if not isinstance(node, dict):
        return

    if "data" in node and isinstance(node["data"], list):
        _walk_comment_tree_with_context(
            node["data"],
            out,
            post_id=post_id,
            post_title=post_title,
            fallback_subreddit=fallback_subreddit,
            is_alt_thread=is_alt_thread,
            depth=depth,
        )
        return
    if "data" in node and isinstance(node["data"], dict) and "body" in node["data"]:
        node = node["data"]

    direct_replies = _extract_direct_replies(node)
    body = (node.get("body") or "").strip()
    if isinstance(node.get("body"), str) and body:
        subreddit = str(node.get("subreddit") or fallback_subreddit).strip()
        comment_id = _strip_reddit_prefix(node.get("id"))
        link_id = _strip_reddit_prefix(node.get("link_id")) or post_id
        permalink = _build_reddit_permalink(
            str(node.get("permalink") or ""),
            subreddit,
            post_id=link_id,
            comment_id=comment_id,
        )
        if permalink:
            score = _safe_int(node.get("score"), 0)
            consensus, agree_n, disagree_n, reply_n, top_reply = _analyze_reply_consensus(
                score, direct_replies
            )
            # Always attach thread context for product matching while keeping clean body for display
            context_text = (
                f"[r/{subreddit}: {post_title}] {body}"
                if post_title
                else body
            )
            out.append(
                {
                    "source": "reddit",
                    "community": subreddit or "reddit",
                    "title": post_title or f"r/{subreddit} discussion",
                    "text": context_text,
                    "display_text": body,
                    "raw_body": body,
                    "thread_matched": True,
                    "author": str(node.get("author") or "").strip(),
                    "score": score,
                    "created_utc": _safe_float(node.get("created_utc"), 0.0),
                    "controversiality": _safe_int(node.get("controversiality"), 0),
                    "permalink": permalink,
                    "post_id": link_id,
                    "comment_id": comment_id,
                    "reply_count": reply_n,
                    "reply_agreement": consensus,
                    "agreeing_replies": agree_n,
                    "disagreeing_replies": disagree_n,
                    "top_reply_excerpt": top_reply,
                    "is_alternative_thread": is_alt_thread or _is_alternative_text(body),
                }
            )

    # Recurse into replies up to depth 3
    if depth < 3:
        for child in direct_replies:
            _walk_comment_tree_with_context(
                child,
                out,
                post_id=post_id,
                post_title=post_title,
                fallback_subreddit=fallback_subreddit,
                is_alt_thread=is_alt_thread,
                depth=depth + 1,
            )


async def _fetch_arctic_comment_tree(
    client: httpx.AsyncClient,
    post_id: str,
    post_title: str,
    fallback_subreddit: str,
    is_alt_thread: bool,
) -> list[dict[str, Any]]:
    clean_id = _strip_reddit_prefix(post_id)
    if not clean_id:
        return []

    try:
        resp = await client.get(
            ARCTIC_SHIFT_TREE_URL,
            params={"link_id": clean_id, "limit": 40},
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        if resp.status_code != 200:
            logger.warning(
                "Arctic Shift comment tree HTTP %s for link_id=%s",
                resp.status_code,
                clean_id,
            )
            return []
        payload = resp.json()
    except (httpx.HTTPError, ValueError, asyncio.TimeoutError) as exc:
        logger.warning("Arctic Shift tree failed for link_id=%s: %s", clean_id, exc)
        return []

    normalized: list[dict[str, Any]] = []
    _walk_comment_tree_with_context(
        payload,
        normalized,
        post_id=clean_id,
        post_title=post_title,
        fallback_subreddit=fallback_subreddit,
        is_alt_thread=is_alt_thread,
        depth=0,
    )
    return normalized


async def _fetch_arctic_comments_by_subreddit(
    client: httpx.AsyncClient,
    subreddit: str,
    query: str,
) -> list[dict[str, Any]]:
    clean_sub = (subreddit or "").strip()
    if not clean_sub or not query:
        return []

    try:
        resp = await client.get(
            ARCTIC_SHIFT_COMMENTS_URL,
            params={
                "subreddit": clean_sub,
                "body": query,
                "after": "2025-01-01",
                "limit": 20,
                "sort": "desc",
                "fields": COMMENT_FIELDS,
            },
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        if resp.status_code != 200:
            return []
        payload = resp.json()
        rows = (
            payload.get("data", [])
            if isinstance(payload, dict)
            else (payload if isinstance(payload, list) else [])
        )
        normalized: list[dict[str, Any]] = []
        for item in rows:
            if not isinstance(item, dict):
                continue
            body = (item.get("body") or "").strip()
            sub = str(item.get("subreddit") or clean_sub).strip()
            comment_id = _strip_reddit_prefix(item.get("id"))
            post_id = _strip_reddit_prefix(item.get("link_id"))
            permalink = _build_reddit_permalink(
                str(item.get("permalink") or ""),
                sub,
                post_id=post_id,
                comment_id=comment_id,
            )
            if not body or not permalink:
                continue
            normalized.append(
                {
                    "source": "reddit",
                    "community": sub,
                    "title": f"r/{sub} discussion",
                    "text": body,
                    "display_text": body,
                    "raw_body": body,
                    "thread_matched": True,
                    "author": str(item.get("author") or "").strip(),
                    "score": _safe_int(item.get("score"), 0),
                    "created_utc": _safe_float(item.get("created_utc"), 0.0),
                    "controversiality": _safe_int(item.get("controversiality"), 0),
                    "permalink": permalink,
                    "post_id": post_id,
                    "comment_id": comment_id,
                    "reply_count": 0,
                    "reply_agreement": "none",
                    "agreeing_replies": 0,
                    "disagreeing_replies": 0,
                    "top_reply_excerpt": "",
                    "is_alternative_thread": _is_alternative_text(body),
                }
            )
        return normalized
    except (httpx.HTTPError, ValueError, asyncio.TimeoutError):
        return []


_WEB_REVIEW_SIGNAL_RE = re.compile(
    r"\b(?:pros|cons|verdict|battery|camera|display|performance|cooling|heating|"
    r"build|hinge|comfort|sound|anc|noise|durability|issue|problem|complaint|"
    r"worth|recommend|disappoint|impressive|solid|weak|flaw|drawback|charging)\b",
    re.IGNORECASE,
)


async def _fetch_web_article_excerpt(
    client: httpx.AsyncClient,
    url: str,
    core_tokens: list[str],
    variant_tokens: list[str],
) -> str:
    """Fetch high-signal pros/cons/verdict sentences from a public HTTP 200 review or forum page."""
    try:
        resp = await client.get(url, timeout=3.2, follow_redirects=True)
        if resp.status_code != 200 or "text/html" not in resp.headers.get("content-type", "").lower():
            return ""
        raw = resp.text[:350_000]
        # Strip scripts, styles, nav, header, footer
        cleaned = re.sub(
            r"<(?:script|style|noscript|svg|nav|header|footer)[^>]*>.*?</(?:script|style|noscript|svg|nav|header|footer)>",
            " ",
            raw,
            flags=re.DOTALL | re.IGNORECASE,
        )
        # Extract meaningful paragraphs/list items
        blocks = re.findall(r"<(?:p|li)[^>]*>(.*?)</(?:p|li)>", cleaned, re.DOTALL | re.IGNORECASE)
        scored_sents: list[tuple[float, str]] = []
        seen_s: set[str] = set()
        for blk in blocks[:120]:
            txt = _clean_html_text(blk)
            if len(txt) < 45 or len(txt) > 360:
                continue
            if re.search(r"\b(?:cookie|privacy\s+policy|subscribe|sign\s+up|advertisement|all\s+rights\s+reserved)\b", txt, re.IGNORECASE):
                continue
            key = txt[:65].lower()
            if key in seen_s:
                continue
            seen_s.add(key)
            p_m = compute_product_match(txt, core_tokens, variant_tokens)
            sig_hits = len(_WEB_REVIEW_SIGNAL_RE.findall(txt))
            if sig_hits == 0 and p_m < 0.35:
                continue
            score = sig_hits * 1.2 + p_m * 3.0
            scored_sents.append((score, txt))

        if not scored_sents:
            return ""
        scored_sents.sort(key=lambda x: x[0], reverse=True)
        picked = [s for _, s in scored_sents[:2]]
        return " ".join(picked)[:460]
    except Exception:
        return ""


async def _fetch_reddit_source(
    client: httpx.AsyncClient,
    title: str,
    bullets: list[str] | None,
    clean_product: str,
    core_tokens: list[str],
    variant_tokens: list[str],
    product_category: str = "general_goods",
) -> list[dict[str, Any]]:
    """Source 1: Multi-query Yahoo Reddit+Forum+Review discovery -> Arctic Shift comment trees + article enrichment."""
    short_query = " ".join(clean_product.split()[:4])
    use_serper = bool(os.getenv("SERPER_API_KEY", "").strip())

    # Query 1: Plain-word Reddit + owner opinions + problems (NO 'site:' or 'OR' operators — Yahoo rejects them!)
    q1 = f"{short_query} reddit opinions problems"
    search_rows = (
        await _serper_search(client, f"site:reddit.com {short_query} review", num_results=10)
        if use_serper
        else await _ddgs_search_safe(q1, max_results=10, backends=("yahoo",))
    )

    discovered_posts: list[tuple[float, str, str, str, bool, str, str]] = []
    unified_items: list[dict[str, Any]] = []
    seen_post_ids: set[str] = set()
    seen_web_urls: set[str] = set()
    now_ts = time.time()

    skip_store_hosts = {
        "amazon.in", "amazon.com", "flipkart.com", "croma.com", "myntra.com",
        "nykaa.com", "reliancedigital.in", "tatacliq.com", "vijaysales.com",
        "bestbuy.com", "walmart.com", "youtube.com",
    }

    def _ingest_search_rows(rows: list[dict[str, Any]]) -> None:
        for idx, row in enumerate(rows):
            if not isinstance(row, dict):
                continue
            url = str(row.get("href") or row.get("url") or "").strip()
            if not url.startswith("http"):
                continue
            norm_url = re.sub(
                r"^https?://(?:www\.|old\.|np\.|m\.)?reddit(?:media)?\.com",
                "https://www.reddit.com",
                url,
                flags=re.IGNORECASE,
            )
            r_title = re.sub(r"\s+", " ", str(row.get("title") or "").strip())
            r_body = re.sub(r"\s+", " ", str(row.get("body") or "").strip())
            full_text = f"{r_title}\n{r_body} {norm_url}".strip()

            m = re.search(
                r"reddit\.com/r/([A-Za-z0-9_]+)/comments/([a-z0-9]{4,12})",
                norm_url,
                re.IGNORECASE,
            )
            if m:
                sub, pid = m.group(1), _strip_reddit_prefix(m.group(2))
                if not pid or pid in seen_post_ids:
                    continue
                p_match = compute_product_match(full_text, core_tokens, variant_tokens)
                min_thread_match = 0.50 if variant_tokens else 0.35
                if p_match < min_thread_match:
                    continue
                permalink = _build_reddit_permalink(norm_url, sub, post_id=pid)
                if not permalink:
                    continue
                seen_post_ids.add(pid)
                is_alt = _is_alternative_text(full_text)
                contrib = p_match * (10.0 - min(idx, 8) * 0.5)
                discovered_posts.append(
                    (contrib, pid, r_title, sub, is_alt, r_body, permalink)
                )
            else:
                domain = _extract_host(norm_url)
                if "reddit.com" in domain or any(
                    domain == d or domain.endswith(f".{d}") for d in skip_store_hosts
                ):
                    continue
                if url in seen_web_urls:
                    continue
                text = (
                    f"{r_title}: {r_body}".strip(": ")
                    if r_title and r_body
                    else (r_title or r_body)
                )
                if len(text) >= 40:
                    seen_web_urls.add(url)
                    unified_items.append(
                        {
                            "source": "exa",
                            "community": domain or "forum",
                            "title": r_title or domain,
                            "text": text,
                            "display_text": text,
                            "score": 8,
                            "created_utc": now_ts,
                            "permalink": url,
                            "reply_agreement": "none",
                            "is_alternative_thread": _is_alternative_text(text),
                        }
                    )

    _ingest_search_rows(search_rows)

    # Query 2: Broaden to independent review/forum sites (GSMArena, XDA, RTINGS, TechRadar, SoundGuys, etc.)
    # and additional Reddit threads whenever Q1 found fewer than 2 Reddit threads or fewer than 4 web items
    if (len(discovered_posts) < 2 or len(unified_items) < 4) and not use_serper:
        q2 = f"{short_query} review" if len(discovered_posts) >= 1 else f"{short_query} reddit review"
        rows_q2 = await _ddgs_search_safe(q2, max_results=10, backends=("yahoo",))
        _ingest_search_rows(rows_q2)

    # Query 3: If STILL 0 Reddit threads found, try broader model name + 'reddit' (drops 4th qualifier like 8K/5G)
    if not discovered_posts and not use_serper:
        broader_q = (
            " ".join(short_query.split()[:3])
            if len(short_query.split()) >= 4
            else short_query
        )
        rows_q3 = await _ddgs_search_safe(
            f"{broader_q} reddit",
            max_results=8,
            backends=("yahoo",),
        )
        _ingest_search_rows(rows_q3)

    # Query 4 (only if still 0 web/forum review items at all): clean '<product> review'
    if not unified_items and not discovered_posts and not use_serper:
        rows_q4 = await _ddgs_search_safe(
            f"{short_query} review",
            max_results=8,
            backends=("yahoo",),
        )
        _ingest_search_rows(rows_q4)

    # Prepare Arctic Shift comment trees on top 4 discovered Reddit posts
    discovered_posts.sort(key=lambda x: x[0], reverse=True)
    alt_posts = [p for p in discovered_posts if p[4]]
    reg_posts = [p for p in discovered_posts if not p[4]]
    candidate_tree_posts = (reg_posts[:3] + alt_posts[:1]) if alt_posts else discovered_posts[:4]
    if len(candidate_tree_posts) < 4:
        chosen_ids = {p[1] for p in candidate_tree_posts}
        for p in discovered_posts:
            if p[1] not in chosen_ids:
                candidate_tree_posts.append(p)
                chosen_ids.add(p[1])
                if len(candidate_tree_posts) >= 4:
                    break

    # Pick top 3 product-matched web review/forum pages to enrich with real article excerpts
    enrichable_web = [
        item
        for item in unified_items
        if item.get("source") == "exa"
        and compute_product_match(
            f"{item.get('title', '')} {item.get('text', '')} {item.get('permalink', '')}",
            core_tokens,
            variant_tokens,
        )
        >= 0.40
    ][:3]

    # Run Arctic Shift comment trees AND public web review/forum enrichment IN PARALLEL!
    tree_coros = [
        _fetch_arctic_comment_tree(client, pid, ptitle, sub, is_alt)
        for _, pid, ptitle, sub, is_alt, _, _ in candidate_tree_posts
    ]
    web_coros = [
        _fetch_web_article_excerpt(client, str(it.get("permalink") or ""), core_tokens, variant_tokens)
        for it in enrichable_web
    ]
    if tree_coros or web_coros:
        all_results = await asyncio.gather(
            *(tree_coros + web_coros),
            return_exceptions=True,
        )
        tree_results = all_results[: len(tree_coros)]
        web_results = all_results[len(tree_coros) :]

        for (_, pid, ptitle, sub, is_alt, r_body, permalink), res in zip(
            candidate_tree_posts, tree_results
        ):
            if isinstance(res, list) and res:
                unified_items.extend(res)
            elif r_body and len(r_body.split()) >= 10:
                unified_items.append(
                    {
                        "source": "reddit",
                        "community": sub,
                        "title": ptitle,
                        "text": f"{ptitle}: {r_body}",
                        "display_text": f"{ptitle}: {r_body}",
                        "raw_body": r_body,
                        "thread_matched": True,
                        "author": "",
                        "score": 8,
                        "created_utc": now_ts,
                        "controversiality": 0,
                        "permalink": permalink,
                        "post_id": pid,
                        "comment_id": "",
                        "reply_count": 0,
                        "reply_agreement": "none",
                        "agreeing_replies": 0,
                        "disagreeing_replies": 0,
                        "top_reply_excerpt": "",
                        "is_alternative_thread": is_alt,
                    }
                )

        for item, excerpt in zip(enrichable_web, web_results):
            if isinstance(excerpt, str) and len(excerpt) >= 80:
                title_part = str(item.get("title") or "").strip()
                enriched_text = f"{title_part}: {excerpt}" if title_part else excerpt
                item["text"] = enriched_text
                item["display_text"] = excerpt
                item["score"] = 14

    return unified_items


# =========================================================================
# Stage 2: Fast Arctic Shift Reddit Author Check (1 call/author, 2.5s cap)
# =========================================================================
async def _lookup_single_reddit_author(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    author: str,
) -> dict[str, Any]:
    now = time.time()
    key = author.lower()
    cached = _AUTHOR_CACHE.get(key)
    if cached and (now - cached[0]) < _AUTHOR_CACHE_TTL_SECONDS:
        return dict(cached[1])

    meta: dict[str, Any] = {
        "author_checked": False,
        "account_age_days": None,
        "author_karma": None,
        "author_post_count": None,
        "subreddit_diversity": None,
    }

    async with sem:
        # Single fast indexed Arctic Shift call (skips slow 403/429 reddit.com/about.json)
        try:
            hist_resp = await client.get(
                ARCTIC_SHIFT_COMMENTS_URL,
                params={
                    "author": author,
                    "limit": 20,
                    "sort": "desc",
                    "fields": "subreddit,created_utc,score",
                },
                timeout=AUTHOR_TIMEOUT_SECONDS,
            )
            if hist_resp.status_code == 200:
                h_payload = hist_resp.json()
                rows = (
                    h_payload.get("data", [])
                    if isinstance(h_payload, dict)
                    else (h_payload if isinstance(h_payload, list) else [])
                )
                if rows:
                    subs = {
                        str(r.get("subreddit") or "").lower()
                        for r in rows
                        if isinstance(r, dict) and r.get("subreddit")
                    }
                    meta["author_post_count"] = len(rows)
                    meta["subreddit_diversity"] = len(subs)
                    meta["author_checked"] = True
                    timestamps = [
                        _safe_float(r.get("created_utc"), 0.0)
                        for r in rows
                        if isinstance(r, dict) and _safe_float(r.get("created_utc"), 0.0) > 0
                    ]
                    if timestamps:
                        meta["account_age_days"] = max(
                            1, int((now - min(timestamps)) / 86400.0)
                        )
                    meta["author_karma"] = sum(
                        max(0, _safe_int(r.get("score"), 0))
                        for r in rows
                        if isinstance(r, dict)
                    )
        except (httpx.HTTPError, ValueError, asyncio.TimeoutError):
            pass

    _AUTHOR_CACHE[key] = (now, meta)
    return dict(meta)


async def enrich_reddit_authors(
    candidates: list[dict[str, Any]],
    max_authors: int = 6,
) -> tuple[list[dict[str, Any]], int]:
    """Stage 2 Funnel: enrich top 6 pre-filtered Reddit authors via fast Arctic Shift lookup."""
    skip_authors = {"", "[deleted]", "[removed]", "automoderator", "none"}
    unique_authors: list[str] = []
    seen: set[str] = set()
    for item in candidates:
        if item.get("source") != "reddit":
            continue
        author = str(item.get("author") or "").strip()
        if author.lower() in skip_authors or author.lower() in seen:
            continue
        seen.add(author.lower())
        unique_authors.append(author)
        if len(unique_authors) >= max_authors:
            break

    if not unique_authors:
        return candidates, 0

    sem = asyncio.Semaphore(6)
    headers = {"User-Agent": USER_AGENT}
    author_map: dict[str, dict[str, Any]] = {}
    async with httpx.AsyncClient(headers=headers, timeout=AUTHOR_TIMEOUT_SECONDS) as client:
        results = await asyncio.gather(
            *[_lookup_single_reddit_author(client, sem, a) for a in unique_authors],
            return_exceptions=True,
        )
        for author, res in zip(unique_authors, results):
            if isinstance(res, dict):
                author_map[author.lower()] = res

    checked_count = sum(1 for m in author_map.values() if m.get("author_checked"))
    for item in candidates:
        author = str(item.get("author") or "").strip().lower()
        meta = author_map.get(author)
        if meta:
            item.update(meta)

    return candidates, checked_count


# =========================================================================
# Source 2 & 3: Hacker News + StackExchange
# =========================================================================
async def _fetch_hackernews_source(
    client: httpx.AsyncClient,
    clean_product: str,
) -> list[dict[str, Any]]:
    """Source 2: Hacker News comments via Algolia search API."""
    try:
        resp = await client.get(
            HN_ALGOLIA_URL,
            params={
                "query": clean_product,
                "tags": "comment",
                "hitsPerPage": 15,
            },
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        if resp.status_code != 200:
            return []
        payload = resp.json()
    except (httpx.HTTPError, ValueError, asyncio.TimeoutError):
        return []

    hits = payload.get("hits", []) if isinstance(payload, dict) else []
    normalized: list[dict[str, Any]] = []
    for hit in hits:
        if not isinstance(hit, dict):
            continue
        comment_text = _clean_html_text(str(hit.get("comment_text") or ""))
        if not comment_text:
            continue
        story_title = str(hit.get("story_title") or "").strip()
        object_id = str(hit.get("objectID") or "").strip()
        if not object_id:
            continue
        raw_points = hit.get("points")
        score = _safe_int(raw_points, 2) if raw_points is not None else 2
        created_utc = _safe_float(hit.get("created_at_i"), 0.0)
        permalink = f"https://news.ycombinator.com/item?id={object_id}"
        text = (
            f"{story_title}: {comment_text}"
            if story_title and clean_product.lower() not in comment_text.lower()
            else comment_text
        )
        normalized.append(
            {
                "source": "hackernews",
                "community": "HackerNews",
                "title": story_title or "Hacker News Discussion",
                "text": text,
                "author": str(hit.get("author") or "").strip(),
                "score": score,
                "created_utc": created_utc,
                "permalink": permalink,
                "reply_agreement": "none",
                "is_alternative_thread": _is_alternative_text(
                    f"{story_title} {comment_text}"
                ),
            }
        )
    return normalized


async def _fetch_stackexchange_site(
    client: httpx.AsyncClient,
    clean_product: str,
    site: str,
) -> list[dict[str, Any]]:
    try:
        resp = await client.get(
            STACKEXCHANGE_SEARCH_URL,
            params={
                "order": "desc",
                "sort": "votes",
                "q": clean_product,
                "site": site,
                "pagesize": 8,
                "filter": "withbody",
            },
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        if resp.status_code != 200:
            return []
        payload = resp.json()
    except (httpx.HTTPError, ValueError, asyncio.TimeoutError):
        return []

    items = payload.get("items", []) if isinstance(payload, dict) else []
    normalized: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        q_title = _clean_html_text(str(item.get("title") or ""))
        q_body = _clean_html_text(str(item.get("body") or ""))
        text = f"{q_title}\n{q_body}".strip() if q_title and q_body else (q_title or q_body)
        permalink = str(item.get("link") or "").strip()
        if not text or not permalink.startswith("http"):
            continue
        owner = item.get("owner") if isinstance(item.get("owner"), dict) else {}
        normalized.append(
            {
                "source": "stackexchange",
                "community": f"{site}.stackexchange",
                "title": q_title,
                "text": text,
                "author": str(owner.get("display_name") or "").strip(),
                "author_karma": _safe_int(owner.get("reputation"), 0) or None,
                "score": _safe_int(item.get("score"), 0),
                "created_utc": _safe_float(item.get("creation_date"), 0.0),
                "permalink": permalink,
                "reply_agreement": "none",
                "is_alternative_thread": _is_alternative_text(q_title),
            }
        )
    return normalized


async def _fetch_stackexchange_source(
    client: httpx.AsyncClient,
    title: str,
    bullets: list[str] | None,
    clean_product: str,
) -> list[dict[str, Any]]:
    sites = select_stackexchange_sites(title, bullets)
    results = await asyncio.gather(
        *[_fetch_stackexchange_site(client, clean_product, site) for site in sites],
        return_exceptions=True,
    )
    combined: list[dict[str, Any]] = []
    for res in results:
        if isinstance(res, list):
            combined.extend(res)
    return combined


# =========================================================================
# Source 4: Hybrid Search (Exa + Serper + ddgs) for Forums & Cross-Store
# =========================================================================
_VAGUE_MATERIAL_RE = re.compile(
    r"\b(?:metal(?:lic)?[- ]?(?:look|like|style|finish)|"
    r"alumin(?:i)?um[- ]?(?:look|like|style|finish)|"
    r"glass[- ]?(?:look|like|style|finish)|"
    r"leather[- ]?(?:look|like|style|finish)|"
    r"faux\s+(?:metal|leather|glass)|inspired\s+finish)\b",
    re.IGNORECASE,
)

_EXPLICIT_SPEC_CLAIM_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bmetal\s+back\b", re.IGNORECASE), "metal back"),
    (re.compile(r"\balumin(?:i)?um\s+back\b", re.IGNORECASE), "aluminum back"),
    (re.compile(r"\balumin(?:i)?um\s+frame\b", re.IGNORECASE), "aluminum frame"),
    (re.compile(r"\bmetal\s+frame\b", re.IGNORECASE), "metal frame"),
    (re.compile(r"\bmetal\s+(?:body|unibody)\b", re.IGNORECASE), "metal body"),
    (re.compile(r"\btitanium\s+(?:frame|body)\b", re.IGNORECASE), "titanium frame"),
    (re.compile(r"\bstainless\s+steel\s+frame\b", re.IGNORECASE), "stainless steel frame"),
    (re.compile(r"\bglass\s+back\b", re.IGNORECASE), "glass back"),
    (re.compile(r"\bgorilla\s+glass(?:\s+\w+)?\b", re.IGNORECASE), "Gorilla Glass"),
    (re.compile(r"\bceramic\s+back\b", re.IGNORECASE), "ceramic back"),
    (re.compile(r"\bsapphire\s+glass\b", re.IGNORECASE), "sapphire glass"),
    (re.compile(r"\bip68\b", re.IGNORECASE), "IP68"),
    (re.compile(r"\bip67\b", re.IGNORECASE), "IP67"),
    (re.compile(r"\b(?:true\s+)?optical\s+zoom\b", re.IGNORECASE), "optical zoom"),
    (re.compile(r"\bwireless\s+charging\b", re.IGNORECASE), "wireless charging"),
    (re.compile(r"\bltpo\s+amoled\b", re.IGNORECASE), "LTPO AMOLED"),
)


def extract_explicit_spec_claims(
    title: str, bullets: list[str] | None = None
) -> list[str]:
    segments = [title or ""] + list(bullets or [])
    claims: list[str] = []
    seen: set[str] = set()
    for segment in segments:
        if not segment:
            continue
        sanitized = _VAGUE_MATERIAL_RE.sub(" ", segment)
        for pattern, canonical_label in _EXPLICIT_SPEC_CLAIM_PATTERNS:
            if pattern.search(sanitized):
                key = canonical_label.lower()
                if key not in seen:
                    seen.add(key)
                    claims.append(canonical_label)
    return claims


_ACTIVE_INGREDIENT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bsalicylic\s+acid\b", re.IGNORECASE), "salicylic acid"),
    (re.compile(r"\bretinol\b", re.IGNORECASE), "retinol"),
    (re.compile(r"\bniacinamide\b", re.IGNORECASE), "niacinamide"),
    (re.compile(r"\bsulfates?\b|\bsls\b", re.IGNORECASE), "sulfate"),
    (re.compile(r"\bparabens?\b", re.IGNORECASE), "paraben"),
    (re.compile(r"\bhyaluronic\s+acid\b", re.IGNORECASE), "hyaluronic acid"),
    (re.compile(r"\bglycolic\s+acid\b", re.IGNORECASE), "glycolic acid"),
    (re.compile(r"\bbenzoyl\s+peroxide\b", re.IGNORECASE), "benzoyl peroxide"),
    (re.compile(r"\bvitamin\s+c\b|\bascorbic\s+acid\b", re.IGNORECASE), "vitamin c"),
    (re.compile(r"\bazelaic\s+acid\b", re.IGNORECASE), "azelaic acid"),
    (re.compile(r"\bminoxidil\b", re.IGNORECASE), "minoxidil"),
    (re.compile(r"\bcreatine\b", re.IGNORECASE), "creatine"),
    (re.compile(r"\bwhey\s+protein\b", re.IGNORECASE), "whey protein"),
)


def extract_active_ingredients(
    title: str, bullets: list[str] | None = None
) -> list[str]:
    combined = f"{title or ''} {' '.join(bullets or [])}"
    found: list[str] = []
    seen: set[str] = set()
    for pattern, label in _ACTIVE_INGREDIENT_PATTERNS:
        if pattern.search(combined) and label not in seen:
            seen.add(label)
            found.append(label)
    return found


def _normalize_exa_results(
    results: list[Any],
    *,
    is_official_spec: bool = False,
    is_alternative_thread: bool = False,
) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    default_ts = time.time()

    for item in results:
        if isinstance(item, dict):
            url = str(item.get("url") or "").strip()
            title = str(item.get("title") or "").strip()
            highlights = item.get("highlights") or []
            raw_text = str(item.get("text") or "").strip()
            published = item.get("publishedDate") or item.get("published_date")
        else:
            url = str(getattr(item, "url", "") or "").strip()
            title = str(getattr(item, "title", "") or "").strip()
            highlights = getattr(item, "highlights", None) or []
            raw_text = str(getattr(item, "text", "") or "").strip()
            published = getattr(item, "published_date", None) or getattr(
                item, "publishedDate", None
            )

        if not url.startswith("http"):
            continue
        if "reddit.com" in url.lower() and not is_valid_reddit_url(url):
            continue

        if isinstance(highlights, list) and highlights:
            snippet = " ".join(str(h).strip() for h in highlights if str(h).strip())
        else:
            snippet = raw_text

        text = f"{title}: {snippet}".strip(": ").strip() if title and snippet else (title or snippet)
        if not text:
            continue

        domain = _extract_host(url) or "web"
        created_utc = _parse_iso_timestamp(published) or default_ts
        normalized.append(
            {
                "source": "reddit" if "reddit.com" in domain else "exa",
                "community": domain,
                "title": title or domain,
                "text": text,
                "score": 12 if is_official_spec else 8,
                "created_utc": created_utc,
                "permalink": url,
                "reply_agreement": "none",
                "is_alternative_thread": is_alternative_thread or _is_alternative_text(text),
                "is_official_spec": is_official_spec,
            }
        )
    return normalized


async def _exa_lite_search(
    client: httpx.AsyncClient,
    query: str,
    num_results: int = 6,
    max_characters: int = 550,
    *,
    is_official_spec: bool = False,
    is_alternative_thread: bool = False,
) -> list[dict[str, Any]]:
    api_key = os.getenv("EXA_API_KEY", "").strip()
    if not api_key or not query.strip():
        return []

    if AsyncExa is not None:
        try:
            exa = AsyncExa(api_key=api_key)
            if hasattr(exa, "search_and_contents"):
                coro = exa.search_and_contents(
                    query,
                    type="auto",
                    highlights={"max_characters": max_characters},
                    num_results=num_results,
                )
            else:
                coro = exa.search(
                    query,
                    type="auto",
                    num_results=num_results,
                    contents={"highlights": {"max_characters": max_characters}},
                )
            resp = await asyncio.wait_for(coro, timeout=REQUEST_TIMEOUT_SECONDS)
            raw_results = getattr(resp, "results", None) or []
            return _normalize_exa_results(
                list(raw_results),
                is_official_spec=is_official_spec,
                is_alternative_thread=is_alternative_thread,
            )
        except Exception as exc:
            logger.warning("AsyncExa search failed for '%s': %s", query, exc)
            return []

    try:
        resp = await client.post(
            EXA_SEARCH_URL,
            headers={"x-api-key": api_key, "Content-Type": "application/json"},
            json={
                "query": query,
                "type": "auto",
                "numResults": num_results,
                "contents": {"highlights": {"maxCharacters": max_characters}},
            },
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        if resp.status_code != 200:
            return []
        payload = resp.json()
        raw_results = payload.get("results", []) if isinstance(payload, dict) else []
        return _normalize_exa_results(
            raw_results,
            is_official_spec=is_official_spec,
            is_alternative_thread=is_alternative_thread,
        )
    except (httpx.HTTPError, ValueError, asyncio.TimeoutError):
        return []


async def _serper_search(
    client: httpx.AsyncClient,
    query: str,
    num_results: int = 8,
) -> list[dict[str, Any]]:
    """Optional Google Search rich-snippet lookup via Serper when SERPER_API_KEY is set."""
    api_key = os.getenv("SERPER_API_KEY", "").strip()
    if not api_key or not query.strip():
        return []
    try:
        resp = await client.post(
            SERPER_SEARCH_URL,
            headers={"X-API-KEY": api_key, "Content-Type": "application/json"},
            json={"q": query.strip(), "num": num_results, "gl": "in"},
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        if resp.status_code != 200:
            return []
        payload = resp.json()
        organic = payload.get("organic", []) if isinstance(payload, dict) else []
        rows: list[dict[str, Any]] = []
        for item in organic:
            if not isinstance(item, dict):
                continue
            rows.append(
                {
                    "href": str(item.get("link") or "").strip(),
                    "title": str(item.get("title") or "").strip(),
                    "body": str(item.get("snippet") or "").strip(),
                    "rating": item.get("rating"),
                    "ratingCount": item.get("ratingCount"),
                    "price": item.get("priceRange") or item.get("price"),
                }
            )
        return rows
    except (httpx.HTTPError, ValueError, asyncio.TimeoutError):
        return []


_SEARCH_LOCK: asyncio.Lock | None = None
_LAST_YAHOO_TS: float = 0.0
_YAHOO_MIN_GAP_SECONDS = 0.65


def _get_search_lock() -> asyncio.Lock:
    global _SEARCH_LOCK
    if _SEARCH_LOCK is None:
        _SEARCH_LOCK = asyncio.Lock()
    return _SEARCH_LOCK


async def _ddgs_search_safe(
    query: str,
    max_results: int = 6,
    backends: tuple[str, ...] = ("yahoo",),
) -> list[dict[str, Any]]:
    """Run a reliable, rate-limit-safe Yahoo search with 6s timeout (avoids 3s false timeouts & dead auto backends)."""
    global _LAST_YAHOO_TS
    if not query.strip():
        return []

    def _run_one(backend_name: str, timeout_s: int) -> list[dict[str, Any]]:
        try:
            from ddgs import DDGS  # type: ignore[import-not-found]
        except ImportError:
            try:
                from duckduckgo_search import DDGS  # type: ignore[import-not-found]
            except ImportError:
                return []

        out: list[dict[str, Any]] = []
        with DDGS(timeout=timeout_s) as ddgs:
            for row in ddgs.text(query, max_results=max_results, backend=backend_name):
                if isinstance(row, dict):
                    out.append(row)
        return out

    for backend_name in backends:
        if backend_name == "yahoo":
            for attempt in range(2):
                async with _get_search_lock():
                    gap = time.time() - _LAST_YAHOO_TS
                    if gap < _YAHOO_MIN_GAP_SECONDS:
                        await asyncio.sleep(_YAHOO_MIN_GAP_SECONDS - gap)
                    _LAST_YAHOO_TS = time.time()
                    try:
                        rows = await asyncio.wait_for(
                            asyncio.to_thread(_run_one, "yahoo", 6),
                            timeout=DDGS_TIMEOUT_SECONDS,
                        )
                        if rows:
                            return rows
                    except Exception as exc:
                        logger.debug(
                            "yahoo search attempt %d failed for '%s': %s",
                            attempt + 1,
                            query[:50],
                            exc,
                        )
                if attempt == 0:
                    await asyncio.sleep(0.65)
        else:
            try:
                rows = await asyncio.wait_for(
                    asyncio.to_thread(_run_one, backend_name, 5),
                    timeout=DDGS_TIMEOUT_SECONDS,
                )
                if rows:
                    return rows
            except Exception as exc:
                logger.debug(
                    "ddgs backend=%s failed for '%s': %s",
                    backend_name,
                    query[:50],
                    exc,
                )
    return []


async def _fetch_web_forums_ddgs(
    client: httpx.AsyncClient,
    clean_product: str,
) -> list[dict[str, Any]]:
    """Fetch independent review/forum discussions (Head-Fi, RTINGS, Notebookcheck, GSMArena, TechEnclave, OwnersReview, etc.)."""
    short_q = " ".join(clean_product.split()[:4])
    forum_query = f"{short_q} long term review pros cons problems forum"
    rows = await _serper_search(client, forum_query, num_results=6)
    if not rows:
        rows = await _ddgs_search_safe(
            forum_query, max_results=6, backends=("yandex", "yahoo")
        )

    skip_domains = {
        "amazon.in", "amazon.com", "flipkart.com", "croma.com", "myntra.com",
        "nykaa.com", "reliancedigital.in", "tatacliq.com", "vijaysales.com",
        "bestbuy.com", "walmart.com", "target.com", "youtube.com",
    }
    normalized: list[dict[str, Any]] = []
    now_ts = time.time()
    for row in rows:
        url = str(row.get("href") or row.get("url") or "").strip()
        if not url.startswith("http"):
            continue
        url = re.sub(
            r"^https?://(?:www\.|old\.|np\.|m\.)?reddit(?:media)?\.com",
            "https://www.reddit.com",
            url,
            flags=re.IGNORECASE,
        )
        domain = _extract_host(url)
        if any(domain == d or domain.endswith(f".{d}") for d in skip_domains):
            continue
        if "reddit.com" in domain:
            if not is_valid_reddit_url(url):
                continue
            src = "reddit"
            sub_match = re.search(r"/r/([A-Za-z0-9_]+)/", url)
            community = sub_match.group(1) if sub_match else "reddit"
        else:
            src = "exa"
            community = domain or "forum"

        row_title = re.sub(r"\s+", " ", str(row.get("title") or "").strip())
        row_body = re.sub(r"\s+", " ", str(row.get("body") or "").strip())
        text = (
            f"{row_title}: {row_body}".strip(": ")
            if row_title and row_body
            else (row_title or row_body)
        )
        if len(text) < 35:
            continue
        normalized.append(
            {
                "source": src,
                "community": community,
                "title": row_title or community,
                "text": text,
                "display_text": text,
                "score": 8,
                "created_utc": now_ts,
                "permalink": url,
                "reply_agreement": "none",
                "is_alternative_thread": _is_alternative_text(text),
            }
        )
    return normalized


_CONFLICTING_SPEC_SIGNALS: dict[str, tuple[str, ...]] = {
    "metal": ("plastic", "polycarbonate", "not metal", "actually plastic", "fake metal"),
    "aluminum": ("plastic", "polycarbonate", "not aluminum", "not aluminium", "plastic frame"),
    "titanium": ("plastic", "aluminum", "not titanium", "coating only"),
    "glass": ("plastic", "polycarbonate", "glasstic", "not glass"),
    "optical zoom": ("digital zoom", "digital crop", "no optical zoom", "not optical", "fake zoom"),
    "ip68": ("not waterproof", "no ip68", "only ip64", "only ip54", "splash only"),
    "ip67": ("not waterproof", "no ip67", "only ip54", "splash only"),
    "wireless charging": ("no wireless charging", "lacks wireless charging", "doesn't support wireless"),
}


def _has_conflicting_spec_evidence(
    claim_phrase: str,
    evidence_items: list[dict[str, Any]],
) -> bool:
    if not evidence_items:
        return False
    claim_lower = claim_phrase.lower()
    contradiction_terms: list[str] = []
    for key, terms in _CONFLICTING_SPEC_SIGNALS.items():
        if key in claim_lower:
            contradiction_terms.extend(terms)
    if not contradiction_terms:
        contradiction_terms = ["false", "misleading", "not true", "actually"]
    for item in evidence_items:
        text_lower = str(item.get("text") or "").lower()
        if any(term in text_lower for term in contradiction_terms):
            return True
    return False


async def fetch_multi_forum_evidence(
    title: str,
    bullets: list[str] | None = None,
    user_priority: str = "Best Value",
    user_priorities: list[str] | None = None,
    product_category: str = "general_goods",
    specific_query: str = "",
) -> tuple[list[dict[str, Any]], list[str], list[str], list[str]]:
    """Fetch normalized evidence from Arctic Shift Reddit, HN, StackExchange, & Web Forums."""
    clean_product, core_tokens, variant_tokens = extract_product_tokens(title)
    explicit_claims = extract_explicit_spec_claims(title, bullets)
    if not clean_product:
        return [], core_tokens, variant_tokens, explicit_claims

    priorities = [p.strip() for p in (user_priorities or []) if p and p.strip()]
    if not priorities and user_priority and user_priority.strip():
        priorities = [user_priority.strip()]

    headers = {"User-Agent": USER_AGENT}
    timeout = httpx.Timeout(REQUEST_TIMEOUT_SECONDS)

    async with httpx.AsyncClient(headers=headers, timeout=timeout) as client:
        tasks: list[Any] = [
            _fetch_reddit_source(
                client,
                title,
                bullets,
                clean_product,
                core_tokens,
                variant_tokens,
                product_category=product_category,
            ),
            _fetch_hackernews_source(client, clean_product),
        ]

        if product_category in {
            "laptop_pc",
            "smartphone_tablet",
            "audio_wearable",
            "camera_tv",
            "home_appliance",
            "cooling_appliance",
            "complex_tech",
        }:
            tasks.append(
                _fetch_stackexchange_source(client, title, bullets, clean_product)
            )

        # Auto-activate Exa when EXA_API_KEY is configured (no extra ddgs overhead)
        if os.getenv("EXA_API_KEY", "").strip():
            prio_terms = " ".join(priorities[:2]).strip()
            if product_category in {"beauty_personal_care", "sensitive_beauty"}:
                detected_ing = extract_active_ingredients(title, bullets)
                focus = (specific_query or "").strip() or (
                    detected_ing[0] if detected_ing else "side effects"
                )
                exa_query = f"{clean_product} {focus} genuine owner review"
            else:
                exa_query = (
                    f"{clean_product} owner review problems {prio_terms} OR alternative"
                    if prio_terms
                    else f"{clean_product} owner review problems OR alternative"
                )
            tasks.append(
                _exa_lite_search(
                    client,
                    exa_query,
                    num_results=5,
                    max_characters=380,
                    is_alternative_thread=True,
                )
            )

        results = await asyncio.gather(*tasks, return_exceptions=True)

        unified: list[dict[str, Any]] = []
        for idx, res in enumerate(results):
            if isinstance(res, Exception):
                logger.warning("Multi-forum retriever branch %d failed: %s", idx, res)
                continue
            if isinstance(res, list):
                unified.extend(res)

    return unified, core_tokens, variant_tokens, explicit_claims


# =========================================================================
# Hybrid Cross-Store Ratings, Prices & Reviews (Diverse Parallel Queries)
# =========================================================================
_TRUSTED_STORES_GENERAL: dict[str, str] = {
    "amazon.in": "Amazon.in",
    "amazon.com": "Amazon.com",
    "flipkart.com": "Flipkart",
    "croma.com": "Croma",
    "reliancedigital.in": "Reliance Digital",
    "vijaysales.com": "Vijay Sales",
    "tatacliq.com": "Tata CLiQ",
    "bestbuy.com": "Best Buy",
    "pepperfry.com": "Pepperfry",
    "urbanladder.com": "Urban Ladder",
    "wakefit.co": "Wakefit",
    "mysleepyhead.com": "Sleepyhead",
    "ikea.com": "IKEA",
    "jiomart.com": "JioMart",
    "headphonezone.in": "Headphone Zone",
    "meckeys.com": "Meckeys",
    "mdcomputers.in": "MDComputers",
    "vedantcomputers.com": "Vedant Computers",
    "decathlon.in": "Decathlon",
    "shoppersstop.com": "Shoppers Stop",
}

_TRUSTED_STORES_BEAUTY: dict[str, str] = {
    "nykaa.com": "Nykaa",
    "tirabeauty.com": "Tira Beauty",
    "amazon.in": "Amazon.in",
    "flipkart.com": "Flipkart",
    "tatacliq.com": "Tata CLiQ",
    "purplle.com": "Purplle",
}

_TRUSTED_STORES_FASHION: dict[str, str] = {
    "myntra.com": "Myntra",
    "ajio.com": "AJIO",
    "tatacliq.com": "Tata CLiQ",
    "amazon.in": "Amazon.in",
    "flipkart.com": "Flipkart",
}

_INR_PRICE_RE = re.compile(
    r"(?:₹|Rs\.?|INR)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)", re.IGNORECASE
)
_USD_PRICE_RE = re.compile(
    r"\$\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)", re.IGNORECASE
)
_STAR_RATING_EXTRACT_RE = re.compile(
    r"(?:rated\s+|rating[:\s]+)?(?<![0-9.])([1-5](?:\.[0-9])?)\s*(?:out\s+of\s+5|/\s*5|★|stars?\b)",
    re.IGNORECASE,
)
_REVIEW_COUNT_EXTRACT_RE = re.compile(
    r"(?<![A-Za-z0-9-])([0-9][0-9,]*(?:\.[0-9]+)?)\s*([kKmM])?\s*(?:ratings?|reviews?|customer\s+reviews?|verified\s+buyers?)",
    re.IGNORECASE,
)
_PAREN_COUNT_AFTER_STARS_RE = re.compile(
    r"(?:out\s+of\s+5(?:\s+stars?)?|/\s*5|★)\s*\(\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*([kKmM])?\s*\)",
    re.IGNORECASE,
)
_STAR_RATING_VARIANT_RE = re.compile(r"\b([1-5])[- ]?star\b", re.IGNORECASE)
_NON_PRODUCT_STORE_PATH_RE = re.compile(
    r"(?:/s\?|/search\b|/collection/|/unboxed/|/b/|/store/|/category/|/brand/)",
    re.IGNORECASE,
)
_JSONLD_AGG_FALLBACK_RE = re.compile(
    r'"aggregateRating"\s*:\s*\{[^{}]{0,400}?"ratingValue"\s*:\s*"?([1-5](?:\.[0-9]{1,2})?)"?',
    re.IGNORECASE | re.DOTALL,
)
_JSONLD_COUNT_FALLBACK_RE = re.compile(
    r'"(?:ratingCount|reviewCount)"\s*:\s*"?([0-9]{1,7})"?',
    re.IGNORECASE,
)
_MICRODATA_RATING_RE = re.compile(
    r'itemprop=["\']ratingValue["\'][^>]*content=["\']([1-5](?:\.[0-9]{1,2})?)["\']',
    re.IGNORECASE,
)
_MICRODATA_COUNT_RE = re.compile(
    r'itemprop=["\'](?:ratingCount|reviewCount)["\'][^>]*content=["\']([0-9,]{1,9})["\']',
    re.IGNORECASE,
)


def _match_trusted_store(host: str, allowed_map: dict[str, str]) -> str | None:
    clean = (host or "").lower().strip()
    if clean.startswith("www."):
        clean = clean[4:]
    for domain, label in allowed_map.items():
        if clean == domain or clean.endswith(f".{domain}"):
            return label
    return None


def _is_non_product_store_url(url: str) -> bool:
    return bool(_NON_PRODUCT_STORE_PATH_RE.search(url or ""))


def _has_model_prefix_conflict(
    candidate_text: str,
    variant_tokens: list[str],
) -> bool:
    """Reject sibling prefix variants such as WF-1000XM5 when searching WH-1000XM5."""
    lower = (candidate_text or "").lower()
    for v in variant_tokens or []:
        vl = v.strip().lower()
        if "-" not in vl:
            continue
        parts = vl.split("-", 1)
        prefix, rest = parts[0], parts[1]
        if len(prefix) < 2 or len(rest) < 3 or not any(ch.isdigit() for ch in rest):
            continue
        # If candidate explicitly mentions the exact variant, no conflict
        if vl in lower or vl.replace("-", "") in lower:
            continue
        # If candidate mentions a DIFFERENT prefix + same model suffix (e.g., wf-1000xm5 vs wh-1000xm5)
        alt_pat = re.compile(rf"\b([a-z]{{2,4}})[-\s]?{re.escape(rest)}\b", re.IGNORECASE)
        for m in alt_pat.finditer(lower):
            if m.group(1).lower() != prefix:
                return True
    return False


def _extract_price(text: str) -> tuple[float | None, str]:
    match = _INR_PRICE_RE.search(text or "")
    if match:
        try:
            val = float(match.group(1).replace(",", ""))
            if val > 0:
                return val, f"₹{int(round(val)):,}"
        except ValueError:
            pass
    usd = _USD_PRICE_RE.search(text or "")
    if usd:
        try:
            val = float(usd.group(1).replace(",", ""))
            if val > 0:
                return None, f"${val:,.2f}"
        except ValueError:
            pass
    return None, ""


def _parse_compact_count(num_str: str, suffix: str | None = None) -> int | None:
    raw = (num_str or "").replace(",", "").strip()
    if not raw:
        return None
    try:
        val = float(raw)
    except ValueError:
        return None
    if suffix:
        s = suffix.lower()
        if s == "k":
            val *= 1000.0
        elif s == "m":
            val *= 1_000_000.0
    c = int(round(val))
    return c if c > 0 else None


def _extract_rating_and_count(
    text: str,
    raw_rating: Any = None,
    raw_count: Any = None,
) -> tuple[float | None, int | None]:
    rating: float | None = None
    count: int | None = None

    if raw_rating is not None:
        val = _safe_float(raw_rating, 0.0)
        if 1.0 <= val <= 5.0:
            rating = round(val, 1)
    if rating is None:
        m = _STAR_RATING_EXTRACT_RE.search(text or "")
        if m:
            val = _safe_float(m.group(1), 0.0)
            if 1.0 <= val <= 5.0:
                rating = round(val, 1)

    if raw_count is not None:
        c = _safe_int(raw_count, 0)
        if c > 0:
            count = c
    if count is None:
        pm = _PAREN_COUNT_AFTER_STARS_RE.search(text or "")
        if pm:
            count = _parse_compact_count(pm.group(1), pm.group(2))
    if count is None:
        cm = _REVIEW_COUNT_EXTRACT_RE.search(text or "")
        if cm:
            count = _parse_compact_count(cm.group(1), cm.group(2))

    return rating, count


async def _try_fetch_jsonld_rating(
    client: httpx.AsyncClient,
    url: str,
    core_tokens: list[str] | None = None,
    variant_tokens: list[str] | None = None,
) -> dict[str, Any]:
    """Read standard HTTP 200 Product JSON-LD ratings, price & customer reviews from public store pages."""
    host = _extract_host(url)
    # Amazon returns a minimal stub without JSON-LD; skip search/category URLs too
    if "amazon." in host or _is_non_product_store_url(url):
        return {}
    try:
        resp = await client.get(url, timeout=3.0, follow_redirects=True)
        if resp.status_code != 200 or "text/html" not in resp.headers.get("content-type", "").lower():
            return {}
        body = resp.text[:2_200_000]
        blocks = re.findall(
            r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
            body,
            re.DOTALL | re.IGNORECASE,
        )
        result: dict[str, Any] = {}
        extracted_reviews: list[dict[str, Any]] = []
        matched_name = ""
        for raw_block in blocks[:12]:
            try:
                data = json.loads(raw_block.strip())
            except Exception:
                continue
            nodes: list[Any] = list(data) if isinstance(data, list) else [data]
            idx = 0
            while idx < len(nodes):
                node = nodes[idx]
                idx += 1
                if not isinstance(node, dict):
                    continue
                if "@graph" in node and isinstance(node["@graph"], list):
                    nodes.extend(n for n in node["@graph"] if isinstance(n, dict))
                if isinstance(node.get("mainEntity"), dict):
                    nodes.append(node["mainEntity"])
                ntype = str(node.get("@type") or "").lower()
                if "product" not in ntype:
                    continue

                node_name = str(node.get("name") or "").strip()
                if node_name and (core_tokens or variant_tokens):
                    if _has_model_prefix_conflict(node_name, variant_tokens or []):
                        continue
                    if compute_product_match(node_name, core_tokens or [], variant_tokens or []) < 0.35:
                        continue
                if node_name and not matched_name:
                    matched_name = node_name
                if isinstance(node.get("description"), str) and node["description"].strip() and "description" not in result:
                    result["description"] = re.sub(r"\s+", " ", node["description"].strip())[:600]

                agg = node.get("aggregateRating")
                offers = node.get("offers")
                if isinstance(agg, dict):
                    rv = _safe_float(agg.get("ratingValue"), 0.0)
                    rc = _safe_int(agg.get("ratingCount") or agg.get("reviewCount"), 0)
                    if 1.0 <= rv <= 5.0 and "rating" not in result:
                        result["rating"] = round(rv, 1)
                    if rc > 0 and "review_count" not in result:
                        result["review_count"] = rc
                if isinstance(offers, list) and offers:
                    offers = offers[0]
                if isinstance(offers, dict):
                    pv = _safe_float(offers.get("price") or offers.get("lowPrice"), 0.0)
                    if pv > 0 and "price_display" not in result:
                        curr = str(offers.get("priceCurrency") or "INR").upper()
                        if curr == "INR":
                            result["price_inr"] = pv
                            result["price_display"] = f"₹{int(round(pv)):,}"
                        else:
                            result["price_display"] = f"{curr} {pv:,.0f}"
                    ret_pol = offers.get("hasMerchantReturnPolicy")
                    if isinstance(ret_pol, dict) and "return_policy" not in result:
                        ret_desc = re.sub(r"\s+", " ", str(ret_pol.get("description") or "").strip())
                        if ret_desc:
                            result["return_policy"] = ret_desc[:220]
                    seller_obj = offers.get("seller")
                    if isinstance(seller_obj, dict) and seller_obj.get("name") and "seller_name" not in result:
                        result["seller_name"] = str(seller_obj["name"]).strip()[:80]

                # Also extract real customer reviews embedded in public Product JSON-LD!
                raw_revs = node.get("review")
                rev_list = (
                    raw_revs
                    if isinstance(raw_revs, list)
                    else ([raw_revs] if isinstance(raw_revs, dict) else [])
                )
                for rev in rev_list[:6]:
                    if not isinstance(rev, dict) or len(extracted_reviews) >= 3:
                        continue
                    r_body = re.sub(
                        r"\s+",
                        " ",
                        html.unescape(str(rev.get("reviewBody") or rev.get("description") or "")).strip(),
                    )
                    r_title = re.sub(r"\s+", " ", html.unescape(str(rev.get("name") or "")).strip())
                    if len(r_body) < 25:
                        continue
                    r_rating_obj = rev.get("reviewRating")
                    r_val = (
                        _safe_float(r_rating_obj.get("ratingValue"), 0.0)
                        if isinstance(r_rating_obj, dict)
                        else 0.0
                    )
                    extracted_reviews.append(
                        {
                            "title": r_title[:80],
                            "body": r_body[:240],
                            "rating": round(r_val, 1) if 1.0 <= r_val <= 5.0 else None,
                        }
                    )

                if "rating" in result and "price_display" in result and extracted_reviews:
                    result["reviews"] = extracted_reviews
                    return result

        if extracted_reviews:
            result["reviews"] = extracted_reviews

        # Fallback: inline JSON aggregateRating or microdata on SSR pages (e.g., Croma)
        if "rating" not in result:
            m_agg = _JSONLD_AGG_FALLBACK_RE.search(body)
            if m_agg:
                rv = _safe_float(m_agg.group(1), 0.0)
                if 1.0 <= rv <= 5.0:
                    result["rating"] = round(rv, 1)
                    window = body[m_agg.start() : m_agg.end() + 260]
                    m_cnt = _JSONLD_COUNT_FALLBACK_RE.search(window)
                    if m_cnt:
                        rc = _safe_int(m_cnt.group(1), 0)
                        if rc > 0:
                            result["review_count"] = rc
        if "rating" not in result:
            m_micro = _MICRODATA_RATING_RE.search(body)
            if m_micro:
                rv = _safe_float(m_micro.group(1), 0.0)
                if 1.0 <= rv <= 5.0:
                    result["rating"] = round(rv, 1)
                    m_mc = _MICRODATA_COUNT_RE.search(body)
                    if m_mc:
                        rc = _safe_int(m_mc.group(1).replace(",", ""), 0)
                        if rc > 0:
                            result["review_count"] = rc

        return result
    except Exception:
        return {}


async def fetch_page_jsonld_backfill(url: str) -> dict[str, Any]:
    """Backfill missing on-page price/rating/return policy/reviews from public SSR JSON-LD (for SPAs like Flipkart)."""
    clean_url = (url or "").strip()
    if not clean_url.startswith("http"):
        return {}
    host = _extract_host(clean_url)
    if "amazon." in host:
        return {}
    try:
        async with httpx.AsyncClient(
            headers={"User-Agent": USER_AGENT}, timeout=4.0
        ) as client:
            return await _try_fetch_jsonld_rating(client, clean_url)
    except Exception:
        return {}


async def fetch_cross_store_bundle(
    clean_product: str,
    product_category: str = "general_goods",
    current_url: str = "",
    core_tokens: list[str] | None = None,
    variant_tokens: list[str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Multi-layer cross-store fetcher (search snippets + parallel public JSON-LD ratings & reviews)."""
    product = (clean_product or "").strip()
    if not product:
        return [], []

    norm_current = _extract_host(current_url)
    if product_category in {"beauty_personal_care", "sensitive_beauty"}:
        allowed_map = _TRUSTED_STORES_BEAUTY
        price_q = f"{product} nykaa flipkart tatacliq price rating"
        review_q = (
            f"{product} nykaa flipkart customer reviews rating"
            if "amazon" in norm_current
            else f"{product} amazon out of 5 stars nykaa reviews"
        )
    elif product_category == "footwear_apparel":
        allowed_map = _TRUSTED_STORES_FASHION
        price_q = f"{product} myntra ajio flipkart tatacliq price"
        review_q = (
            f"{product} myntra flipkart customer reviews rating"
            if "amazon" in norm_current
            else f"{product} amazon out of 5 stars myntra reviews"
        )
    elif product_category == "general_goods":
        allowed_map = _TRUSTED_STORES_GENERAL
        price_q = (
            f"{product} flipkart pepperfry amazon price"
            if "amazon" in norm_current
            else f"{product} amazon pepperfry price rating"
        )
        review_q = (
            f"{product} flipkart customer reviews rating"
            if "amazon" in norm_current
            else f"{product} amazon out of 5 stars reviews"
        )
    else:
        allowed_map = _TRUSTED_STORES_GENERAL
        price_q = f"{product} flipkart croma reliance digital price"
        review_q = (
            f"{product} flipkart vijaysales tatacliq price"
            if "amazon" in norm_current
            else f"{product} amazon out of 5 stars croma reliance digital"
        )

    eff_core = [t.lower() for t in (core_tokens or []) if t]
    eff_variants = [t.lower() for t in (variant_tokens or []) if t]

    async with httpx.AsyncClient(
        headers={"User-Agent": USER_AGENT}, timeout=REQUEST_TIMEOUT_SECONDS
    ) as client:
        use_serper = bool(os.getenv("SERPER_API_KEY", "").strip())
        if use_serper:
            batches = await asyncio.gather(
                _serper_search(client, price_q, num_results=8),
                _serper_search(client, review_q, num_results=6),
                return_exceptions=True,
            )
            rows = [
                r
                for b in batches
                if isinstance(b, list)
                for r in b
                if isinstance(r, dict)
            ]
        else:
            # Reliable Yahoo search (6s timeout, avoids dead auto backends)
            rows = await _ddgs_search_safe(price_q, max_results=10, backends=("yahoo",))
            matched_hosts = {_extract_host(str(r.get("href") or r.get("url") or "")) for r in rows}
            other_matched = sum(
                1
                for h in matched_hosts
                if _match_trusted_store(h, allowed_map)
                and not (norm_current and (h == norm_current or h.endswith(f".{norm_current}")))
            )
            if other_matched < 2:
                extra_rows = await _ddgs_search_safe(
                    review_q, max_results=8, backends=("yahoo",)
                )
                rows = list(rows) + list(extra_rows)

        # Group & merge best product candidates per store (preferring real product URLs)
        offers_by_store: dict[str, dict[str, Any]] = {}
        alt_urls_by_store: dict[str, list[str]] = {}
        reviews: list[dict[str, Any]] = []
        seen_snippets: set[str] = set()

        for row in rows:
            url = str(row.get("href") or row.get("url") or "").strip()
            if not url.startswith("http"):
                continue
            host = _extract_host(url)
            store_name = _match_trusted_store(host, allowed_map)
            if not store_name:
                continue
            if norm_current and (host == norm_current or host.endswith(f".{norm_current}")):
                continue

            row_title = re.sub(r"\s+", " ", str(row.get("title") or "").strip())
            row_body = re.sub(r"\s+", " ", str(row.get("body") or "").strip())
            combined = f"{row_title} {row_body} {row.get('price') or ''}".strip()

            if _has_star_variant_conflict(product, combined):
                continue
            if _has_model_prefix_conflict(f"{combined} {url}", eff_variants):
                continue
            p_match = compute_product_match(f"{combined} {url}", eff_core, eff_variants)
            if p_match < 0.42:
                continue

            is_non_product = _is_non_product_store_url(url)
            price_val, price_display = _extract_price(combined)
            rating_val, review_cnt = _extract_rating_and_count(
                combined, row.get("rating"), row.get("ratingCount")
            )
            if is_non_product and rating_val is not None:
                if compute_product_match(row_body, eff_core, eff_variants) < 0.65:
                    rating_val, review_cnt = None, None

            snippet = row_body[:200].rstrip() if row_body else row_title[:200].rstrip()

            existing = offers_by_store.get(store_name)
            if existing is None:
                if len(offers_by_store) < 6:
                    offers_by_store[store_name] = {
                        "store_name": store_name,
                        "title": row_title[:100],
                        "snippet": snippet,
                        "price_inr": price_val,
                        "price_display": price_display,
                        "rating": rating_val,
                        "review_count": review_cnt,
                        "url": url,
                        "_is_product_url": not is_non_product,
                    }
                    alt_urls_by_store[store_name] = [url] if not is_non_product else []
            else:
                if not is_non_product and not existing.get("_is_product_url"):
                    existing["url"] = url
                    existing["title"] = row_title[:100]
                    existing["_is_product_url"] = True
                if not is_non_product and url not in alt_urls_by_store.get(store_name, []):
                    alt_urls_by_store.setdefault(store_name, []).append(url)
                if existing.get("rating") is None and rating_val is not None:
                    existing["rating"] = rating_val
                if existing.get("review_count") is None and review_cnt is not None:
                    existing["review_count"] = review_cnt
                if not existing.get("price_display") and price_display:
                    existing["price_inr"] = price_val
                    existing["price_display"] = price_display

            if len(snippet) >= 25 and len(reviews) < 4 and not is_non_product:
                key = snippet[:70].lower()
                if key not in seen_snippets:
                    seen_snippets.add(key)
                    reviews.append(
                        {
                            "store_source": f"{store_name} Store Review",
                            "platform": store_name,
                            "title": row_title[:90] or f"{store_name} Customer Review",
                            "text": snippet,
                            "rating": rating_val,
                            "url": url,
                            "p_match": p_match,
                        }
                    )

        # Layer 2: Parallel public JSON-LD / microdata ratings, prices AND real customer reviews!
        enrich_targets: list[tuple[str, str]] = []
        for s_name, offer in offers_by_store.items():
            cand_urls = alt_urls_by_store.get(s_name) or (
                [offer["url"]] if offer.get("_is_product_url") else []
            )
            for u in cand_urls[:2]:
                if "amazon." not in _extract_host(u):
                    enrich_targets.append((s_name, u))
            if len(enrich_targets) >= 5:
                break

        if enrich_targets:
            jld_results = await asyncio.gather(
                *[
                    _try_fetch_jsonld_rating(client, u, eff_core, eff_variants)
                    for _, u in enrich_targets
                ],
                return_exceptions=True,
            )
            jld_reviews: list[dict[str, Any]] = []
            for (s_name, u), jld in zip(enrich_targets, jld_results):
                if not isinstance(jld, dict) or not jld:
                    continue
                offer = offers_by_store.get(s_name)
                if not offer:
                    continue
                if offer.get("rating") is None and jld.get("rating") is not None:
                    offer["rating"] = jld["rating"]
                    offer["url"] = u
                if offer.get("review_count") is None and jld.get("review_count") is not None:
                    offer["review_count"] = jld["review_count"]
                if not offer.get("price_display") and jld.get("price_display"):
                    offer["price_inr"] = jld.get("price_inr")
                    offer["price_display"] = jld["price_display"]
                # Prioritize real buyer reviews extracted from JSON-LD over generic search snippets
                for rv in jld.get("reviews") or []:
                    body_txt = str(rv.get("body") or "").strip()
                    if not body_txt:
                        continue
                    r_score = rv.get("rating")
                    r_title = str(rv.get("title") or "").strip()
                    prefix = f"{r_score}/5: " if r_score else ""
                    composed = f"{prefix}{r_title} — {body_txt}" if r_title else f"{prefix}{body_txt}"
                    key = composed[:70].lower()
                    if key not in seen_snippets:
                        seen_snippets.add(key)
                        jld_reviews.append(
                            {
                                "store_source": f"{s_name} Customer Review",
                                "platform": s_name,
                                "title": r_title or f"{s_name} Buyer Review",
                                "text": composed[:260],
                                "rating": r_score,
                                "url": u,
                                "p_match": 0.9,
                            }
                        )
            if jld_reviews:
                reviews = (jld_reviews + reviews)[:6]

        offers: list[dict[str, Any]] = []
        for offer in offers_by_store.values():
            offer.pop("_is_product_url", None)
            offers.append(offer)

    return offers, reviews


async def fetch_trusted_store_prices(
    clean_product: str,
    product_category: str = "general_goods",
    current_host: str = "",
) -> list[dict[str, Any]]:
    offers, _ = await fetch_cross_store_bundle(
        clean_product,
        product_category=product_category,
        current_url=f"https://{current_host}" if current_host else "",
    )
    return offers


def _has_star_variant_conflict(product_text: str, candidate_text: str) -> bool:
    target_stars = set(_STAR_RATING_VARIANT_RE.findall(product_text or ""))
    if not target_stars:
        return False
    cand_stars = set(_STAR_RATING_VARIANT_RE.findall(candidate_text or ""))
    if not cand_stars:
        return False
    return not bool(target_stars & cand_stars)


async def fetch_counterpart_store_reviews(
    clean_product: str,
    model_tokens: list[str],
    current_url: str = "",
    core_tokens: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Fetch exact-model buyer reviews from counterpart stores (Amazon <-> Flipkart + Croma/Myntra/Nykaa)."""
    product = (clean_product or "").strip()
    if not product:
        return []

    url_lower = (current_url or "").lower()
    if "amazon.in" in url_lower or "amazon.com" in url_lower:
        queries = [
            f'site:flipkart.com "{product}" review OR rating OR "certified buyer"',
            f'(site:croma.com OR site:reliancedigital.in OR site:nykaa.com OR site:myntra.com) "{product}" review OR rating',
        ]
        allowed_hosts = {
            "flipkart.com",
            "croma.com",
            "reliancedigital.in",
            "nykaa.com",
            "myntra.com",
        }
    elif "flipkart.com" in url_lower:
        queries = [
            f'site:amazon.in "{product}" "verified purchase" OR "customer review" OR rating',
            f'(site:croma.com OR site:reliancedigital.in OR site:nykaa.com OR site:myntra.com) "{product}" review OR rating',
        ]
        allowed_hosts = {
            "amazon.in",
            "amazon.com",
            "croma.com",
            "reliancedigital.in",
            "nykaa.com",
            "myntra.com",
        }
    else:
        queries = [
            f'site:amazon.in "{product}" review OR rating OR "verified purchase"',
            f'site:flipkart.com "{product}" review OR rating OR "certified buyer"',
        ]
        allowed_hosts = {"amazon.in", "amazon.com", "flipkart.com"}

    if core_tokens is None:
        _, derived_core, derived_variants = extract_product_tokens(product)
        eff_core = derived_core
        eff_variants = [t.lower() for t in (model_tokens or []) if t] or derived_variants
    else:
        eff_core = [t.lower() for t in core_tokens if t]
        eff_variants = [t.lower() for t in (model_tokens or []) if t]

    async with httpx.AsyncClient(
        headers={"User-Agent": USER_AGENT}, timeout=REQUEST_TIMEOUT_SECONDS
    ) as client:
        use_serper = bool(os.getenv("SERPER_API_KEY", "").strip())
        if use_serper:
            batches = await asyncio.gather(
                *[_serper_search(client, q, num_results=6) for q in queries],
                return_exceptions=True,
            )
        else:
            batches = await asyncio.gather(
                *[_ddgs_search_safe(q, max_results=6) for q in queries],
                return_exceptions=True,
            )

        # Also pull Exa store review pages when EXA_API_KEY is available
        exa_rows: list[dict[str, Any]] = []
        if os.getenv("EXA_API_KEY", "").strip():
            exa_items = await _exa_lite_search(
                client,
                f"{product} amazon flipkart customer review pros cons",
                num_results=4,
                max_characters=400,
            )
            for item in exa_items:
                exa_rows.append(
                    {
                        "href": item.get("permalink", ""),
                        "title": item.get("title", ""),
                        "body": item.get("text", ""),
                    }
                )

    rows: list[dict[str, Any]] = list(exa_rows)
    for batch in batches:
        if isinstance(batch, list):
            rows.extend(batch)

    reviews: list[dict[str, Any]] = []
    seen_texts: set[str] = set()

    for row in rows:
        url = str(row.get("href") or row.get("url") or "").strip()
        if not url.startswith("http"):
            continue
        host = _extract_host(url)
        matched_platform: str | None = None
        for allowed in allowed_hosts:
            if host == allowed or host.endswith(f".{allowed}"):
                if "flipkart" in allowed:
                    matched_platform = "Flipkart"
                elif "amazon" in allowed:
                    matched_platform = "Amazon"
                elif "croma" in allowed:
                    matched_platform = "Croma"
                elif "reliancedigital" in allowed:
                    matched_platform = "Reliance Digital"
                elif "nykaa" in allowed:
                    matched_platform = "Nykaa"
                elif "myntra" in allowed:
                    matched_platform = "Myntra"
                break
        if not matched_platform:
            continue

        row_title = re.sub(r"\s+", " ", str(row.get("title") or "").strip())
        row_body = re.sub(r"\s+", " ", str(row.get("body") or "").strip())
        combined_match_text = f"{row_title} {row_body} {url}"

        if _has_star_variant_conflict(product, combined_match_text):
            continue

        p_match = compute_product_match(combined_match_text, eff_core, eff_variants)
        if p_match < 0.55:
            continue

        raw_snippet = (
            row_body if len(row_body) >= 25 else f"{row_title}: {row_body}".strip(": ")
        )
        if len(raw_snippet) < 25:
            continue

        snippet = (
            raw_snippet[:317].rsplit(" ", 1)[0].rstrip(" ,;:-") + "..."
            if len(raw_snippet) > 320
            else raw_snippet
        )
        key = snippet[:80].lower()
        if key in seen_texts:
            continue
        seen_texts.add(key)

        rating_val, _ = _extract_rating_and_count(combined_match_text, row.get("rating"))
        reviews.append(
            {
                "store_source": f"{matched_platform} Store Review",
                "platform": matched_platform,
                "title": row_title[:100] or f"{matched_platform} Customer Review",
                "text": snippet,
                "rating": rating_val,
                "url": url,
                "p_match": p_match,
            }
        )
        if len(reviews) >= 6:
            break

    return reviews
