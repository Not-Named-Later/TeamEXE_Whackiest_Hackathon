import asyncio
import html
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

PULLPUSH_TOPIC_URL = "https://api.pullpush.io/topic"
ARCTIC_SHIFT_TREE_URL = "https://arctic-shift.photon-reddit.com/api/comments/tree"
ARCTIC_SHIFT_COMMENTS_URL = "https://arctic-shift.photon-reddit.com/api/comments/search"
HN_ALGOLIA_URL = "https://hn.algolia.com/api/v1/search"
STACKEXCHANGE_SEARCH_URL = "https://api.stackexchange.com/2.3/search/advanced"
EXA_SEARCH_URL = "https://api.exa.ai/search"

COMMENT_FIELDS = "id,body,score,created_utc,permalink,subreddit"
USER_AGENT = "GroundTruth-Hackathon/1.0"
REQUEST_TIMEOUT_SECONDS = 8.0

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

    stripped = _TRAILING_FILLER_RE.sub("", text).strip(" -–—,;/")
    if len(stripped.split()) >= 2:
        text = stripped

    tokens = re.sub(r"\s+", " ", text).strip(" -–—,;/").split()
    if not tokens:
        tokens = re.sub(r"\s+", " ", raw).split()

    return " ".join(tokens[:5])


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


def _fallback_subreddits(
    title: str,
    bullets: list[str] | None = None,
    product_category: str = "complex_tech",
) -> list[str]:
    """Fallback subreddit pairs if PullPush returns no discoverable subreddits."""
    if product_category == "sensitive_beauty":
        return ["IndianSkincareAddicts", "SkincareAddiction"]
    if product_category == "simple_goods":
        return ["BuyItForLife", "IndianFashionAddicts"]

    combined = f"{title or ''} {' '.join(bullets or [])}".lower()
    if any(
        kw in combined
        for kw in ("earbud", "headphone", "airpods", "buds", "iem", "speaker", "audio")
    ):
        return ["headphones", "GadgetsIndia"]
    if any(
        kw in combined
        for kw in ("laptop", "macbook", "thinkpad", "rog", "legion", "notebook", "rtx")
    ):
        return ["laptops", "LaptopDealsIndia"]
    if any(
        kw in combined
        for kw in (
            "phone",
            "smartphone",
            "iphone",
            "galaxy",
            "pixel",
            "oneplus",
            "redmi",
            "nothing",
            "5g",
        )
    ):
        return ["GadgetsIndia", "Smartphones"]
    return ["BuyItForLife", "GadgetsIndia"]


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


def _build_reddit_permalink(permalink: str, subreddit: str, item_id: str) -> str:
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


def _is_alternative_text(text: str) -> bool:
    return bool(_ALT_INTENT_RE.search(text or ""))


async def _fetch_pullpush_topics(
    client: httpx.AsyncClient,
    query: str,
) -> list[dict[str, Any]]:
    try:
        resp = await client.get(
            PULLPUSH_TOPIC_URL,
            params={"q": query, "size": 20, "sort": "desc"},
        )
        if resp.status_code != 200:
            logger.warning(
                "PullPush returned HTTP %s for query '%s'", resp.status_code, query
            )
            return []
        payload = resp.json()
        if isinstance(payload, dict):
            data = payload.get("data", [])
            return data if isinstance(data, list) else []
        if isinstance(payload, list):
            return payload
        return []
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("PullPush request failed for query '%s': %s", query, exc)
        return []


def _flatten_comment_tree(node: Any, out: list[dict[str, Any]]) -> None:
    """Recursively flatten nested Arctic Shift / Reddit comment tree payloads."""
    if isinstance(node, list):
        for child in node:
            _flatten_comment_tree(child, out)
        return
    if not isinstance(node, dict):
        return

    # Handle {"kind": "t1", "data": {...}} wrapper shape
    if "data" in node and isinstance(node["data"], dict) and "body" in node["data"]:
        node = node["data"]
    elif "data" in node and isinstance(node["data"], list):
        _flatten_comment_tree(node["data"], out)
        return

    if isinstance(node.get("body"), str):
        out.append(node)

    replies = node.get("replies")
    if isinstance(replies, list):
        _flatten_comment_tree(replies, out)
    elif isinstance(replies, dict):
        if isinstance(replies.get("data"), dict):
            _flatten_comment_tree(replies["data"].get("children", []), out)
        elif isinstance(replies.get("data"), list):
            _flatten_comment_tree(replies["data"], out)
        elif isinstance(replies.get("children"), list):
            _flatten_comment_tree(replies["children"], out)

    if isinstance(node.get("children"), list):
        _flatten_comment_tree(node["children"], out)


async def _fetch_arctic_comment_tree(
    client: httpx.AsyncClient,
    link_id: str,
    fallback_subreddit: str,
    is_alt_thread: bool,
) -> list[dict[str, Any]]:
    clean_id = str(link_id or "").strip()
    if clean_id.startswith("t3_"):
        clean_id = clean_id[3:]
    if not clean_id:
        return []

    try:
        resp = await client.get(
            ARCTIC_SHIFT_TREE_URL,
            params={"link_id": clean_id, "limit": 30},
        )
        if resp.status_code != 200:
            logger.warning(
                "Arctic Shift comment tree returned HTTP %s for link_id=%s",
                resp.status_code,
                clean_id,
            )
            return []
        payload = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning(
            "Arctic Shift comment tree error for link_id=%s: %s", clean_id, exc
        )
        return []

    flat_comments: list[dict[str, Any]] = []
    _flatten_comment_tree(payload, flat_comments)

    normalized: list[dict[str, Any]] = []
    for item in flat_comments:
        body = (item.get("body") or "").strip()
        subreddit = str(item.get("subreddit") or fallback_subreddit)
        item_id = str(item.get("id") or "")
        normalized.append(
            {
                "source": "reddit",
                "community": subreddit,
                "text": body,
                "score": _safe_int(item.get("score"), 0),
                "created_utc": _safe_float(item.get("created_utc"), 0.0),
                "permalink": _build_reddit_permalink(
                    str(item.get("permalink") or ""), subreddit, item_id
                ),
                "is_alternative_thread": is_alt_thread or _is_alternative_text(body),
            }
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

    for attempt in range(2):
        try:
            resp = await client.get(
                ARCTIC_SHIFT_COMMENTS_URL,
                params={
                    "subreddit": clean_sub,
                    "body": query,
                    "limit": 25,
                    "sort": "desc",
                    "fields": COMMENT_FIELDS,
                },
            )
            if resp.status_code == 422 and attempt == 0:
                await asyncio.sleep(0.4)
                continue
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
                sub = str(item.get("subreddit") or clean_sub)
                item_id = str(item.get("id") or "")
                normalized.append(
                    {
                        "source": "reddit",
                        "community": sub,
                        "text": body,
                        "score": _safe_int(item.get("score"), 0),
                        "created_utc": _safe_float(item.get("created_utc"), 0.0),
                        "permalink": _build_reddit_permalink(
                            str(item.get("permalink") or ""), sub, item_id
                        ),
                        "is_alternative_thread": _is_alternative_text(body),
                    }
                )
            return normalized
        except httpx.TimeoutException:
            if attempt == 0:
                await asyncio.sleep(0.4)
                continue
            return []
        except (httpx.HTTPError, ValueError):
            return []
    return []


async def _fetch_reddit_source(
    client: httpx.AsyncClient,
    title: str,
    bullets: list[str] | None,
    clean_product: str,
    core_tokens: list[str],
    variant_tokens: list[str],
    product_category: str = "complex_tech",
) -> list[dict[str, Any]]:
    """Source 1: PullPush global discovery -> top 2 subreddits -> Arctic Shift trees/search."""
    review_posts, alt_posts = await asyncio.gather(
        _fetch_pullpush_topics(client, f"{clean_product} review"),
        _fetch_pullpush_topics(client, f"{clean_product} alternative"),
    )

    subreddit_scores: dict[str, float] = {}
    discovered_posts: list[tuple[float, str, str, bool]] = []
    unified_items: list[dict[str, Any]] = []
    seen_post_ids: set[str] = set()

    tagged_batches = [(review_posts, False), (alt_posts, True)]
    for posts, from_alt_query in tagged_batches:
        for post in posts:
            if not isinstance(post, dict):
                continue
            post_id = str(post.get("id") or "").strip()
            subreddit = str(post.get("subreddit") or "").strip()
            post_title = (post.get("title") or "").strip()
            selftext = (post.get("selftext") or "").strip()
            full_text = (
                f"{post_title}\n{selftext}".strip()
                if post_title and selftext
                else (post_title or selftext)
            )
            score = _safe_int(post.get("score"), 0)
            created_utc = _safe_float(post.get("created_utc"), 0.0)
            is_alt = from_alt_query or _is_alternative_text(post_title)

            p_match = compute_product_match(full_text, core_tokens, variant_tokens)
            contribution = p_match * math.log1p(max(0, score))

            if subreddit:
                subreddit_scores[subreddit] = (
                    subreddit_scores.get(subreddit, 0.0) + contribution
                )

            if post_id and post_id not in seen_post_ids:
                seen_post_ids.add(post_id)
                if subreddit:
                    discovered_posts.append((contribution, post_id, subreddit, is_alt))
                if full_text:
                    unified_items.append(
                        {
                            "source": "reddit",
                            "community": subreddit or "reddit",
                            "text": full_text,
                            "score": score,
                            "created_utc": created_utc,
                            "permalink": _build_reddit_permalink(
                                str(post.get("permalink") or ""), subreddit, post_id
                            ),
                            "is_alternative_thread": is_alt,
                        }
                    )

    if subreddit_scores:
        top_subreddits = [
            sub
            for sub, _ in sorted(
                subreddit_scores.items(), key=lambda kv: kv[1], reverse=True
            )[:2]
        ]
    else:
        top_subreddits = _fallback_subreddits(title, bullets, product_category)

    top_sub_set = {s.lower() for s in top_subreddits}
    candidate_tree_posts = [
        (contrib, pid, sub, is_alt)
        for contrib, pid, sub, is_alt in sorted(
            discovered_posts, key=lambda x: x[0], reverse=True
        )
        if sub.lower() in top_sub_set
    ][:4]

    tree_comments: list[dict[str, Any]] = []
    if candidate_tree_posts:
        tree_results = await asyncio.gather(
            *[
                _fetch_arctic_comment_tree(client, pid, sub, is_alt)
                for _, pid, sub, is_alt in candidate_tree_posts
            ],
            return_exceptions=True,
        )
        for res in tree_results:
            if isinstance(res, list):
                tree_comments.extend(res)
        unified_items.extend(tree_comments)

    # Fallback to Arctic Shift /api/comments/search scoped to top 2 discovered subreddits
    # whenever deep trees returned sparse coverage or PullPush had no matches.
    if len(tree_comments) < 10:
        fallback_results = await asyncio.gather(
            *[
                _fetch_arctic_comments_by_subreddit(client, sub, clean_product)
                for sub in top_subreddits
            ],
            return_exceptions=True,
        )
        for res in fallback_results:
            if isinstance(res, list):
                unified_items.extend(res)

    return unified_items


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
        )
        if resp.status_code != 200:
            logger.warning("HN Algolia returned HTTP %s", resp.status_code)
            return []
        payload = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("HN Algolia request failed: %s", exc)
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
        # HN Algolia leaves points=null on comments; default to 1 so valid HN matches
        # retain a non-zero log1p weight in cross-forum scoring.
        raw_points = hit.get("points")
        score = _safe_int(raw_points, 1) if raw_points is not None else 1
        created_utc = _safe_float(hit.get("created_at_i"), 0.0)
        permalink = (
            f"https://news.ycombinator.com/item?id={object_id}"
            if object_id
            else "https://news.ycombinator.com"
        )
        text = (
            f"{story_title}: {comment_text}"
            if story_title and clean_product.lower() not in comment_text.lower()
            else comment_text
        )
        normalized.append(
            {
                "source": "hackernews",
                "community": "HackerNews",
                "text": text,
                "score": score,
                "created_utc": created_utc,
                "permalink": permalink,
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
                "pagesize": 10,
                "filter": "withbody",
            },
        )
        if resp.status_code != 200:
            logger.warning(
                "Stack Exchange (%s) returned HTTP %s", site, resp.status_code
            )
            return []
        payload = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("Stack Exchange (%s) request failed: %s", site, exc)
        return []

    items = payload.get("items", []) if isinstance(payload, dict) else []
    normalized: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        q_title = _clean_html_text(str(item.get("title") or ""))
        q_body = _clean_html_text(str(item.get("body") or ""))
        text = f"{q_title}\n{q_body}".strip() if q_title and q_body else (q_title or q_body)
        if not text:
            continue
        score = _safe_int(item.get("score"), 0)
        created_utc = _safe_float(item.get("creation_date"), 0.0)
        permalink = str(item.get("link") or f"https://{site}.stackexchange.com")
        normalized.append(
            {
                "source": "stackexchange",
                "community": site,
                "text": text,
                "score": score,
                "created_utc": created_utc,
                "permalink": permalink,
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
    """Source 3: Domain-mapped Stack Exchange v2.3 search."""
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
    """Detect explicit material/hardware claims while excluding vague look/finish phrasing."""
    segments = [title or ""] + list(bullets or [])
    claims: list[str] = []
    seen: set[str] = set()

    for segment in segments:
        if not segment:
            continue
        # Remove vague imitation phrases before matching explicit material claims.
        sanitized = _VAGUE_MATERIAL_RE.sub(" ", segment)
        for pattern, canonical_label in _EXPLICIT_SPEC_CLAIM_PATTERNS:
            if pattern.search(sanitized):
                key = canonical_label.lower()
                if key not in seen:
                    seen.add(key)
                    claims.append(canonical_label)

    return claims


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


def _extract_host(url: str) -> str:
    try:
        host = urlparse(url or "").netloc.lower().strip()
        return host[4:] if host.startswith("www.") else host
    except ValueError:
        return ""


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

        if isinstance(highlights, list) and highlights:
            snippet = " ".join(str(h).strip() for h in highlights if str(h).strip())
        else:
            snippet = raw_text

        text = f"{title}: {snippet}".strip(": ").strip() if title and snippet else (title or snippet)
        if not text:
            continue

        domain = _extract_host(url) or "exa"
        created_utc = _parse_iso_timestamp(published) or default_ts
        normalized.append(
            {
                "source": "exa",
                "community": domain,
                "text": text,
                "score": 12 if is_official_spec else 6,
                "created_utc": created_utc,
                "permalink": url or "https://exa.ai",
                "is_alternative_thread": is_alternative_thread or _is_alternative_text(text),
                "is_official_spec": is_official_spec,
            }
        )
    return normalized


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
    """Detect active skincare/beauty/supplement ingredients in listing text."""
    combined = f"{title or ''} {' '.join(bullets or [])}"
    found: list[str] = []
    seen: set[str] = set()
    for pattern, label in _ACTIVE_INGREDIENT_PATTERNS:
        if pattern.search(combined) and label not in seen:
            seen.add(label)
            found.append(label)
    return found


async def _exa_lite_search(
    client: httpx.AsyncClient,
    query: str,
    num_results: int = 6,
    max_characters: int = 350,
    *,
    is_official_spec: bool = False,
    is_alternative_thread: bool = False,
) -> list[dict[str, Any]]:
    """Run a compact Exa lite search with highlights via AsyncExa (or REST fallback)."""
    api_key = os.getenv("EXA_API_KEY", "").strip()
    if not api_key or not query.strip():
        return []

    if AsyncExa is not None:
        try:
            exa = AsyncExa(api_key=api_key)
            if hasattr(exa, "search_and_contents"):
                coro = exa.search_and_contents(
                    query,
                    type="lite",
                    highlights={"max_characters": max_characters},
                    num_results=num_results,
                )
            else:
                coro = exa.search(
                    query,
                    type="lite",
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

    # Lightweight REST fallback using the shared httpx.AsyncClient when exa_py is absent.
    try:
        resp = await client.post(
            EXA_SEARCH_URL,
            headers={"x-api-key": api_key, "Content-Type": "application/json"},
            json={
                "query": query,
                "type": "lite",
                "numResults": num_results,
                "contents": {"highlights": {"maxCharacters": max_characters}},
            },
        )
        if resp.status_code != 200:
            logger.warning(
                "Exa REST search returned HTTP %s for '%s'", resp.status_code, query
            )
            return []
        payload = resp.json()
        raw_results = payload.get("results", []) if isinstance(payload, dict) else []
        return _normalize_exa_results(
            raw_results,
            is_official_spec=is_official_spec,
            is_alternative_thread=is_alternative_thread,
        )
    except (httpx.HTTPError, ValueError, asyncio.TimeoutError) as exc:
        logger.warning("Exa REST search failed for '%s': %s", query, exc)
        return []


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
    """Trigger official spec check ONLY when retrieved evidence contradicts an explicit claim."""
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
    product_category: str = "complex_tech",
    specific_query: str = "",
) -> tuple[list[dict[str, Any]], list[str], list[str], list[str]]:
    """Fetch normalized evidence using category-adaptive Exa conservation & free forums."""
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

        if product_category == "complex_tech":
            tasks.append(_fetch_stackexchange_source(client, title, bullets, clean_product))
            # ONLY 1 compact Exa search tailored to top 2 user priorities
            prio_terms = " ".join(priorities[:2]).strip()
            exa_query = (
                f"{clean_product} owner review problems {prio_terms} OR alternative"
                if prio_terms
                else f"{clean_product} owner review problems OR alternative"
            )
            tasks.append(
                _exa_lite_search(
                    client,
                    exa_query,
                    num_results=6,
                    max_characters=350,
                    is_alternative_thread=True,
                )
            )
        elif product_category == "sensitive_beauty":
            # Conditional deep search ONLY when specific_query or active ingredient is present
            detected_ingredients = extract_active_ingredients(title, bullets)
            ingredient_or_query = (specific_query or "").strip() or (
                detected_ingredients[0] if detected_ingredients else ""
            )
            if ingredient_or_query:
                tasks.append(
                    _exa_lite_search(
                        client,
                        f"{clean_product} {ingredient_or_query} side effects review",
                        num_results=5,
                        max_characters=350,
                    )
                )
        # simple_goods: 0 Exa credits (skip Exa and Stack Exchange completely)

        results = await asyncio.gather(*tasks, return_exceptions=True)

        unified: list[dict[str, Any]] = []
        for idx, res in enumerate(results):
            if isinstance(res, Exception):
                logger.warning("Multi-forum retriever branch %d failed: %s", idx, res)
                continue
            if isinstance(res, list):
                unified.extend(res)

        # Official/manufacturer spec check ONLY when an explicit material/spec claim
        # has conflicting evidence (and never burn Exa credits on simple_goods).
        if product_category != "simple_goods" and explicit_claims:
            conflicting_claims = [
                claim
                for claim in explicit_claims[:2]
                if _has_conflicting_spec_evidence(claim, unified)
            ]
            if conflicting_claims:
                spec_results = await asyncio.gather(
                    *[
                        _exa_lite_search(
                            client,
                            f"{clean_product} official specs {claim_phrase}",
                            num_results=3,
                            max_characters=350,
                            is_official_spec=True,
                        )
                        for claim_phrase in conflicting_claims[:1]
                    ],
                    return_exceptions=True,
                )
                for res in spec_results:
                    if isinstance(res, list):
                        unified.extend(res)

    return unified, core_tokens, variant_tokens, explicit_claims


_TRUSTED_STORES_GENERAL: dict[str, str] = {
    "croma.com": "Croma",
    "reliancedigital.in": "Reliance Digital",
    "vijaysales.com": "Vijay Sales",
    "tatacliq.com": "Tata CLiQ",
    "flipkart.com": "Flipkart",
    "amazon.in": "Amazon.in",
}

_TRUSTED_STORES_BEAUTY: dict[str, str] = {
    "nykaa.com": "Nykaa",
    "tirabeauty.com": "Tira Beauty",
    "amazon.in": "Amazon.in",
    "flipkart.com": "Flipkart",
    "tatacliq.com": "Tata CLiQ",
}

_INR_PRICE_RE = re.compile(
    r"(?:₹|Rs\.?|INR)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)", re.IGNORECASE
)


def _match_trusted_store(host: str, allowed_map: dict[str, str]) -> str | None:
    clean = (host or "").lower().strip()
    if clean.startswith("www."):
        clean = clean[4:]
    for domain, label in allowed_map.items():
        if clean == domain or clean.endswith(f".{domain}"):
            return label
    return None


def _extract_inr_price(text: str) -> tuple[float | None, str]:
    match = _INR_PRICE_RE.search(text or "")
    if not match:
        return None, ""
    raw_num = match.group(1)
    try:
        val = float(raw_num.replace(",", ""))
        if val <= 0:
            return None, ""
        return val, f"₹{int(round(val)):,}"
    except ValueError:
        return None, ""


async def fetch_trusted_store_prices(
    clean_product: str,
    product_category: str = "complex_tech",
    current_host: str = "",
) -> list[dict[str, Any]]:
    """Zero-Exa-credit cross-store price check restricted strictly to trusted Indian retailers."""
    product = (clean_product or "").strip()
    if not product:
        return []

    if product_category == "sensitive_beauty":
        allowed_map = _TRUSTED_STORES_BEAUTY
        site_filter = (
            "site:nykaa.com OR site:tirabeauty.com OR site:amazon.in "
            "OR site:flipkart.com OR site:tatacliq.com"
        )
    else:
        allowed_map = _TRUSTED_STORES_GENERAL
        site_filter = (
            "site:croma.com OR site:reliancedigital.in OR site:vijaysales.com "
            "OR site:tatacliq.com OR site:flipkart.com OR site:amazon.in"
        )

    query = f"{product} price {site_filter}"
    norm_current = (current_host or "").lower().strip()
    if norm_current.startswith("www."):
        norm_current = norm_current[4:]

    def _run_ddgs() -> list[dict[str, Any]]:
        try:
            from ddgs import DDGS  # type: ignore[import-not-found]
        except ImportError:
            try:
                from duckduckgo_search import DDGS  # type: ignore[import-not-found]
            except ImportError:
                return []

        raw_rows: list[dict[str, Any]] = []
        with DDGS() as ddgs:
            for row in ddgs.text(query, max_results=5):
                if isinstance(row, dict):
                    raw_rows.append(row)
        return raw_rows

    try:
        rows = await asyncio.wait_for(asyncio.to_thread(_run_ddgs), timeout=4.0)
    except Exception as exc:
        logger.warning("Trusted store price lookup skipped/failed: %s", exc)
        return []

    offers: list[dict[str, Any]] = []
    seen_stores: set[str] = set()

    for row in rows:
        url = str(row.get("href") or row.get("url") or "").strip()
        host = _extract_host(url)
        store_name = _match_trusted_store(host, allowed_map)
        if not store_name:
            continue
        if norm_current and (host == norm_current or host.endswith(f".{norm_current}")):
            continue
        if store_name in seen_stores:
            continue

        row_title = re.sub(r"\s+", " ", str(row.get("title") or "").strip())
        row_body = re.sub(r"\s+", " ", str(row.get("body") or "").strip())
        combined = f"{row_title} {row_body}".strip()
        price_val, price_display = _extract_inr_price(combined)
        snippet = row_body[:160].rstrip() if row_body else row_title[:160].rstrip()

        seen_stores.add(store_name)
        offers.append(
            {
                "store_name": store_name,
                "title": row_title[:100],
                "snippet": snippet,
                "price_inr": price_val,
                "price_display": price_display,
                "url": url,
            }
        )
        if len(offers) >= 3:
            break

    return offers


_STAR_RATING_VARIANT_RE = re.compile(r"\b([1-5])[- ]?star\b", re.IGNORECASE)


def _has_star_variant_conflict(product_text: str, candidate_text: str) -> bool:
    """Reject appliance efficiency-tier mismatches like 5-Star vs 3-Star."""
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
    """Fetch up to 3 exact-model counterpart store reviews (Amazon <-> Flipkart) at 0 Exa credits."""
    product = (clean_product or "").strip()
    if not product:
        return []

    url_lower = (current_url or "").lower()
    if "amazon.in" in url_lower or "amazon.com" in url_lower:
        query = f'site:flipkart.com "{product}" review OR rating OR "certified buyer"'
        allowed_hosts = {"flipkart.com"}
    elif "flipkart.com" in url_lower:
        query = f'site:amazon.in "{product}" "verified purchase" OR "customer review" OR review'
        allowed_hosts = {"amazon.in"}
    else:
        query = (
            f'(site:amazon.in OR site:flipkart.com) "{product}" '
            'review OR rating OR "verified purchase"'
        )
        allowed_hosts = {"amazon.in", "flipkart.com"}

    if core_tokens is None:
        _, derived_core, derived_variants = extract_product_tokens(product)
        eff_core = derived_core
        eff_variants = [t.lower() for t in (model_tokens or []) if t] or derived_variants
    else:
        eff_core = [t.lower() for t in core_tokens if t]
        eff_variants = [t.lower() for t in (model_tokens or []) if t]

    def _run_ddgs() -> list[dict[str, Any]]:
        try:
            from ddgs import DDGS  # type: ignore[import-not-found]
        except ImportError:
            try:
                from duckduckgo_search import DDGS  # type: ignore[import-not-found]
            except ImportError:
                return []

        rows: list[dict[str, Any]] = []
        with DDGS() as ddgs:
            for row in ddgs.text(query, max_results=5):
                if isinstance(row, dict):
                    rows.append(row)
        return rows

    try:
        rows = await asyncio.wait_for(asyncio.to_thread(_run_ddgs), timeout=4.0)
    except Exception as exc:
        logger.warning("Counterpart store review search skipped/failed: %s", exc)
        return []

    reviews: list[dict[str, Any]] = []
    seen_texts: set[str] = set()

    for row in rows:
        url = str(row.get("href") or row.get("url") or "").strip()
        host = _extract_host(url)
        matched_store: str | None = None
        for allowed in allowed_hosts:
            if host == allowed or host.endswith(f".{allowed}"):
                matched_store = (
                    "Flipkart Store Review"
                    if "flipkart" in allowed
                    else "Amazon Store Review"
                )
                break
        if not matched_store:
            continue

        row_title = re.sub(r"\s+", " ", str(row.get("title") or "").strip())
        row_body = re.sub(r"\s+", " ", str(row.get("body") or "").strip())
        combined_match_text = f"{row_title} {row_body} {url}"

        if _has_star_variant_conflict(product, combined_match_text):
            continue

        p_match = compute_product_match(combined_match_text, eff_core, eff_variants)
        if p_match < 0.65:
            continue

        raw_snippet = row_body if len(row_body) >= 25 else f"{row_title}: {row_body}".strip(": ")
        if len(raw_snippet) < 25:
            continue

        if len(raw_snippet) > 180:
            snippet = raw_snippet[:177].rsplit(" ", 1)[0].rstrip(" ,;:-") + "..."
        else:
            snippet = raw_snippet

        key = snippet[:80].lower()
        if key in seen_texts:
            continue
        seen_texts.add(key)

        reviews.append(
            {
                "store_source": matched_store,
                "platform": "Flipkart" if "Flipkart" in matched_store else "Amazon",
                "text": snippet,
                "url": url,
                "p_match": p_match,
            }
        )
        if len(reviews) >= 3:
            break

    return reviews
