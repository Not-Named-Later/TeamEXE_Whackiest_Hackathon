import asyncio
import logging
import re
from typing import Any

import httpx

logger = logging.getLogger(__name__)

ARCTIC_SHIFT_POSTS_URL = "https://arctic-shift.photon-reddit.com/api/posts/search"
ARCTIC_SHIFT_COMMENTS_URL = "https://arctic-shift.photon-reddit.com/api/comments/search"

POST_FIELDS = "id,title,selftext,score,created_utc,permalink,subreddit"
COMMENT_FIELDS = "id,body,score,created_utc,permalink,subreddit"

USER_AGENT = "GroundTruth-Hackathon/1.0"
REQUEST_TIMEOUT_SECONDS = 10.0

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

_AUDIO_KEYWORDS = (
    "earbud",
    "earphone",
    "headphone",
    "headset",
    "airpods",
    "buds",
    "tws",
    "iem",
    "neckband",
    "soundbar",
    "speaker",
    "audiophile",
    "wh-1000",
    "wf-1000",
    "sennheiser",
    "bose quietcomfort",
    "jbl",
    "anc",
)

_LAPTOP_KEYWORDS = (
    "laptop",
    "macbook",
    "notebook",
    "chromebook",
    "ultrabook",
    "thinkpad",
    "ideapad",
    "vivobook",
    "zenbook",
    "legion",
    "pavilion",
    "victus",
    "omen",
    "inspiron",
    "xps",
    "nitro",
    "predator",
    "loq",
    "galaxy book",
    "rog strix",
    "rog zephyrus",
    "tuf gaming",
    "rtx",
    "ryzen",
    "core i3",
    "core i5",
    "core i7",
    "core i9",
    "core ultra",
)

_SMARTPHONE_KEYWORDS = (
    "smartphone",
    "mobile phone",
    "iphone",
    "galaxy s",
    "galaxy a",
    "galaxy m",
    "galaxy f",
    "galaxy z",
    "pixel",
    "oneplus",
    "redmi",
    "xiaomi",
    "poco",
    "realme",
    "iqoo",
    "vivo",
    "oppo",
    "nothing phone",
    "motorola",
    "moto g",
    "moto edge",
    "razr",
    "rog phone",
    "snapdragon",
    "dimensity",
    "phone",
    "5g",
)


def extract_search_query(title: str) -> str:
    """Extract a clean, concise product search phrase from a noisy listing title."""
    raw = (title or "").strip()
    if not raw:
        return ""

    # Take primary segment before pipe separators.
    text = raw.split("|", 1)[0].strip()

    # Strip promotional suffixes such as "with No Cost EMI ...".
    text = _PROMO_TAIL_RE.sub("", text).strip()

    # Remove parenthetical/bracketed specs or color variants while keeping short model tokens like "(2a)".
    def _strip_paren(match: re.Match[str]) -> str:
        inner = match.group(1).strip()
        if not inner:
            return " "
        if "," in inner or len(inner) > 6 or _SPEC_PAREN_RE.search(inner):
            return " "
        return f" {inner} "

    text = re.sub(r"\(([^)]*)\)", _strip_paren, text)
    text = re.sub(r"\[([^\]]*)\]", _strip_paren, text)

    # Trim trailing dash/comma specification clauses when a meaningful prefix exists.
    for sep in (" - ", " – ", " — ", ",", ";"):
        if sep in text:
            head = text.split(sep, 1)[0].strip()
            if len(head.split()) >= 2:
                text = head

    # Remove trailing generic marketing keywords if enough model tokens remain.
    stripped = _TRAILING_FILLER_RE.sub("", text).strip(" -–—,;/")
    if len(stripped.split()) >= 2:
        text = stripped

    # Collapse whitespace and cap length to keep Arctic Shift searches focused.
    tokens = re.sub(r"\s+", " ", text).strip(" -–—,;/").split()
    if not tokens:
        tokens = re.sub(r"\s+", " ", raw).split()

    return " ".join(tokens[:5])


def select_subreddits(title: str, bullets: list[str] | None = None) -> list[str]:
    """Map product keywords to 2-3 relevant subreddits."""
    title_lower = (title or "").lower()
    bullets_lower = " ".join(bullets or []).lower()
    combined = f"{title_lower} {bullets_lower}"

    # Check audio before smartphones so products like "Galaxy Buds" route to audio.
    if any(kw in title_lower for kw in _AUDIO_KEYWORDS):
        return ["headphones", "audiophile", "GadgetsIndia"]

    if any(kw in title_lower for kw in _LAPTOP_KEYWORDS):
        return ["LaptopDealsIndia", "IndianGaming", "laptops"]

    if any(kw in title_lower for kw in _SMARTPHONE_KEYWORDS):
        return ["GadgetsIndia", "Smartphones", "Android"]

    # Fall back to inspecting bullets as well if the title was sparse.
    if any(kw in combined for kw in _AUDIO_KEYWORDS):
        return ["headphones", "audiophile", "GadgetsIndia"]

    if any(kw in combined for kw in _LAPTOP_KEYWORDS):
        return ["LaptopDealsIndia", "IndianGaming", "laptops"]

    if any(kw in combined for kw in _SMARTPHONE_KEYWORDS):
        return ["GadgetsIndia", "Smartphones", "Android"]

    return ["BuyItForLife", "india", "GadgetsIndia"]


def _build_reddit_url(permalink: str, subreddit: str, item_id: str) -> str:
    clean_link = (permalink or "").strip()
    if clean_link.startswith(("http://", "https://")):
        return clean_link
    if clean_link.startswith("/"):
        return f"https://www.reddit.com{clean_link}"
    if clean_link:
        return f"https://www.reddit.com/{clean_link}"
    if subreddit and item_id:
        return f"https://www.reddit.com/r/{subreddit}/comments/{item_id}"
    return "https://www.reddit.com"


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _normalize_post(item: dict[str, Any], fallback_subreddit: str) -> dict[str, Any]:
    title = (item.get("title") or "").strip()
    selftext = (item.get("selftext") or "").strip()
    if title and selftext:
        text = f"{title}\n{selftext}"
    else:
        text = title or selftext

    subreddit = str(item.get("subreddit") or fallback_subreddit)
    item_id = str(item.get("id") or "")
    return {
        "text": text,
        "score": _safe_int(item.get("score"), 0),
        "created_utc": _safe_int(item.get("created_utc"), 0),
        "url": _build_reddit_url(str(item.get("permalink") or ""), subreddit, item_id),
        "subreddit": subreddit,
    }


def _normalize_comment(item: dict[str, Any], fallback_subreddit: str) -> dict[str, Any]:
    text = (item.get("body") or "").strip()
    subreddit = str(item.get("subreddit") or fallback_subreddit)
    item_id = str(item.get("id") or "")
    return {
        "text": text,
        "score": _safe_int(item.get("score"), 0),
        "created_utc": _safe_int(item.get("created_utc"), 0),
        "url": _build_reddit_url(str(item.get("permalink") or ""), subreddit, item_id),
        "subreddit": subreddit,
    }


async def _query_arctic_shift(
    client: httpx.AsyncClient,
    url: str,
    params: dict[str, Any],
) -> list[dict[str, Any]]:
    """Execute a subreddit-scoped Arctic Shift search with 1 retry on 422 or timeout."""
    subreddit = str(params.get("subreddit") or "").strip()
    if not subreddit:
        logger.warning("Refusing unscoped Arctic Shift request without subreddit")
        return []

    max_attempts = 2
    for attempt in range(1, max_attempts + 1):
        try:
            response = await client.get(url, params=params)
            if response.status_code == 422 and attempt < max_attempts:
                logger.info(
                    "Arctic Shift returned 422 for r/%s; retrying once", subreddit
                )
                await asyncio.sleep(0.5)
                continue

            if response.status_code != 200:
                logger.warning(
                    "Arctic Shift request failed (%s) for r/%s at %s",
                    response.status_code,
                    subreddit,
                    url,
                )
                return []

            payload = response.json()
            if isinstance(payload, dict):
                data = payload.get("data", [])
                return data if isinstance(data, list) else []
            if isinstance(payload, list):
                return payload
            return []
        except httpx.TimeoutException:
            if attempt < max_attempts:
                logger.info(
                    "Arctic Shift timed out for r/%s; retrying once", subreddit
                )
                await asyncio.sleep(0.5)
                continue
            logger.warning("Arctic Shift timed out for r/%s at %s", subreddit, url)
            return []
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning(
                "Arctic Shift request error for r/%s at %s: %s", subreddit, url, exc
            )
            return []

    return []


async def fetch_reddit_evidence(
    title: str,
    bullets: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Fetch and normalize recent Reddit posts and comments for a product via Arctic Shift."""
    query = extract_search_query(title)
    if not query:
        return []

    subreddits = select_subreddits(title, bullets)
    if not subreddits:
        return []

    headers = {"User-Agent": USER_AGENT}
    timeout = httpx.Timeout(REQUEST_TIMEOUT_SECONDS)

    async with httpx.AsyncClient(headers=headers, timeout=timeout) as client:
        tasks = []
        task_meta: list[tuple[str, str]] = []

        for subreddit in subreddits:
            clean_sub = subreddit.strip()
            if not clean_sub:
                continue

            post_params = {
                "subreddit": clean_sub,
                "query": query,
                "limit": 15,
                "sort": "desc",
                "fields": POST_FIELDS,
            }
            tasks.append(_query_arctic_shift(client, ARCTIC_SHIFT_POSTS_URL, post_params))
            task_meta.append(("post", clean_sub))

            comment_params = {
                "subreddit": clean_sub,
                "body": query,
                "limit": 25,
                "sort": "desc",
                "fields": COMMENT_FIELDS,
            }
            tasks.append(
                _query_arctic_shift(client, ARCTIC_SHIFT_COMMENTS_URL, comment_params)
            )
            task_meta.append(("comment", clean_sub))

        results = await asyncio.gather(*tasks, return_exceptions=True)

    normalized: list[dict[str, Any]] = []
    for (kind, sub), result in zip(task_meta, results):
        if isinstance(result, Exception):
            logger.warning("Arctic Shift %s task failed for r/%s: %s", kind, sub, result)
            continue
        for item in result:
            if not isinstance(item, dict):
                continue
            if kind == "post":
                normalized.append(_normalize_post(item, sub))
            else:
                normalized.append(_normalize_comment(item, sub))

    return normalized
