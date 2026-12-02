import asyncio
import json
import logging
import os
import re
import traceback
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from elevenlabs import VoiceSettings
from elevenlabs.client import AsyncElevenLabs
from google import genai
from google.genai import types

try:
    from backend.filter import clean_listing_inputs
    from backend.retriever import detect_product_category, is_valid_reddit_url
    from backend.schemas import (
        AlternativeRecommendation,
        AuditRequest,
        AuditResponse,
        ChatRequest,
        CitedPoint,
        ClaimMarker,
        PriceOffer,
        SellerSafety,
        SourceBreakdown,
        SourceCitation,
        Telemetry,
        VerifiedSource,
    )
except ImportError:
    from filter import clean_listing_inputs
    from retriever import detect_product_category, is_valid_reddit_url
    from schemas import (
        AlternativeRecommendation,
        AuditRequest,
        AuditResponse,
        ChatRequest,
        CitedPoint,
        ClaimMarker,
        PriceOffer,
        SellerSafety,
        SourceBreakdown,
        SourceCitation,
        Telemetry,
        VerifiedSource,
    )

logger = logging.getLogger(__name__)

# Load backend/.env reliably regardless of current working directory.
load_dotenv(Path(__file__).resolve().parent / ".env")
load_dotenv()

GEMINI_MODEL_CANDIDATES: tuple[str, ...] = tuple(
    dict.fromkeys(
        m
        for m in (
            os.getenv("GEMINI_MODEL", "").strip(),
            "gemini-3.5-flash-lite",
            "gemini-3.8-flash",
            "gemini-2.5-flash-lite",
            "gemini-2.5-flash",
            "gemini-2.0-flash",
        )
        if m
    )
)
_WORKING_GEMINI_MODEL: str | None = None

ELEVENLABS_MODEL_ID = "eleven_flash_v2_5"
ELEVENLABS_OUTPUT_FORMAT = "mp3_44100_128"
DEFAULT_ELEVENLABS_VOICE_ID = "JBFqnCBsd6RMkjVDRZzb"

_MAX_OUTPUT_TOKENS = 3600
_GEMINI_AUDIT_TIMEOUT_SEC = 20.0

_SYSTEM_INSTRUCTION = (
    "You are GroundTruth, a rigorous consumer advocate auditing e-commerce product listings "
    "using authentic community discussions (Reddit, HN, StackExchange, forums) and cross-store "
    "buyer reviews. Always cite ONLY the provided [S#] source IDs (never invent URLs), stay "
    "strictly within the product's real category, write concise context-specific feature titles "
    "for Pros and Cons (naming the actual component/attribute and outcome, never generic labels "
    "or raw sentence fragments), audit listing claims honestly, and ALWAYS suggest 2-3 real "
    "named Brand + Model similar/reliable alternatives in the exact same category."
)

_CATEGORY_PROFILES: dict[str, dict[str, Any]] = {
    "cooling_appliance": {
        "focus": "cooling effectiveness, room coverage (sq ft/CFM/tonnage), honeycomb pad durability, water pump/blower reliability, noise (dB), leakage, power draw, and brand service",
        "forbid": "NEVER mention battery life, charging port, camera, display screen, GPU, RAM, or skin irritation.",
        "fallback_radar": [
            "Cooling & room fit: small coolers struggle in humid or large rooms without cross-ventilation.",
            "Pump & motor wear: water pump jamming, blower bearing noise, and louver motor wear are common after 1-2 summers.",
            "Maintenance & leaks: hard-water scaling clogs honeycomb pads and loose drain plugs can leak.",
        ],
        "fallback_checklist": [
            "Inspect cabinet, castor wheels, and water tank base for transit cracks before discarding packaging.",
            "Fill the tank and test both blower and pump for 10 minutes to rule out leaks or abnormal motor noise.",
            "Verify warranty card, serial sticker, and authorized service coverage in your pin code.",
        ],
    },
    "home_appliance": {
        "focus": "real-world cleaning/heating/cooling output, motor/compressor durability, energy rating, noise/vibration, water/steam leaks, spare parts, and brand service",
        "forbid": "NEVER mention battery drain, charging port, camera, GPU, or smartphone display.",
        "fallback_radar": [
            "Motor & PCB wear: compressor, heating element, or PCB failures are the main post-warranty repair costs.",
            "Noise & seals: check vibration under full load and door/gasket seals early within the return window.",
            "Service turnaround: installation and spare part availability vary significantly by city.",
        ],
        "fallback_checklist": [
            "Record an unboxing video inspecting body panels, door seals, and power cord for transit dents.",
            "Run a test cycle at normal load to check unusual vibration, burning smell, or leaks.",
            "Confirm exact model number, star rating, and brand warranty registration before return window ends.",
        ],
    },
    "footwear_apparel": {
        "focus": "sole durability & glue separation, midsole cushioning & arch support, true-to-size fit/width, wet grip, stitching/fabric quality after washes, and counterfeit risk",
        "forbid": "NEVER mention battery, charging port, thermal throttling, camera, display, or firmware.",
        "fallback_radar": [
            "Sole & adhesive wear: outsole peeling and midsole flattening are the top durability complaints.",
            "Sizing & comfort: narrow toe boxes or heel slip cause blisters if sizing runs small.",
            "Seller authenticity: third-party marketplace listings carry higher counterfeit or poor-stitching risk.",
        ],
        "fallback_checklist": [
            "Inspect stitching, glue seams along the sole, and insole branding immediately on arrival.",
            "Try both left and right units indoors on a clean floor to verify true-to-size fit.",
            "Keep original tags and box intact until fit and comfort are confirmed.",
        ],
    },
    "beauty_personal_care": {
        "focus": "active ingredient efficacy, skin/scalp irritation, breakouts, fragrance/alcohol sensitivity, texture/white cast, and seal/expiry authenticity",
        "forbid": "NEVER mention battery, charging port, camera, GPU, or display.",
        "fallback_radar": [
            "Irritation & breakouts: active acids, retinoids, or added fragrance can trigger redness or purging.",
            "Oxidation & stability: active serums lose potency if shipped hot or stored poorly.",
            "Batch authenticity: verify factory tamper seals and expiry dates from third-party sellers.",
        ],
        "fallback_checklist": [
            "Check tamper seal, batch code, manufacturing date, and expiry date before opening.",
            "Inspect color and odor immediately to rule out oxidized or tampered stock.",
            "Patch-test on the inner forearm or jawline for 24-48 hours before full application.",
        ],
    },
    "laptop_pc": {
        "focus": "sustained CPU/GPU performance & GPU TGP wattage, thermal throttling & fan noise, battery Wh & iGPU presence, display brightness/sRGB/refresh, RAM/SSD upgradeability, and hinge/chassis durability",
        "forbid": "Stay focused strictly on PC/laptop hardware, thermals, display, and value.",
        "fallback_radar": [
            "Thermal throttling: compact chassis often hit high CPU temps and throttle sustained clocks under load.",
            "Battery & GPU TGP: confirm whether the CPU includes an iGPU and verify actual GPU wattage.",
            "Hinge & panel QC: inspect hinge flex, backlight bleed, and dead pixels within the return window.",
        ],
        "fallback_checklist": [
            "Record an uncut unboxing video showing intact factory seals and matching serial number.",
            "Verify exact CPU, GPU, RAM speed, and SSD capacity in Task Manager / Device Manager.",
            "Test screen uniformity, keyboard, trackpad, ports, and charging immediately.",
        ],
    },
    "smartphone_tablet": {
        "focus": "battery life & charging thermals, real-world camera quality, display reliability (green line/burn-in/brightness), chipset throttling, software updates/bloatware, and 5G reception",
        "forbid": "Stay focused strictly on smartphone/tablet hardware, software, and reliability.",
        "fallback_radar": [
            "Battery & thermals: monitor standby drain and heating during fast charging or gaming.",
            "Display & port durability: watch for AMOLED tint/green-line reports and USB-C port looseness.",
            "Software updates: verify bloatware, ad prompts, and brand OS update reliability.",
        ],
        "fallback_checklist": [
            "Record an uncut unboxing video showing factory seals and matching IMEI on box and device.",
            "Test display uniformity, touch response, speakers, cameras, SIM/5G, and fast charging immediately.",
            "Verify warranty activation date on the official brand portal before sharing an open-box OTP.",
        ],
    },
    "audio_wearable": {
        "focus": "sound quality & call mic clarity, ANC effectiveness, hinge/headband build durability, fit & long-session comfort, battery degradation, and Bluetooth/multipoint stability",
        "forbid": "NEVER mention GPU, RAM, camera, or cooling capacity.",
        "fallback_radar": [
            "Hinge & headband stress: check reports of hinge cracking or earpad peeling over 6-12 months.",
            "Battery imbalance: uneven left/right drain or battery degradation after 1 year.",
            "Mic & ANC reality: outdoor call noise cancellation and wind handling often trail marketing claims.",
        ],
        "fallback_checklist": [
            "Verify serial number authenticity in the official companion app right out of the box.",
            "Test both channels at low/high volume, ANC/transparency modes, and an outdoor voice call.",
            "Inspect hinge joints, charging contacts, and case lid tightness within the return window.",
        ],
    },
    "camera_tv": {
        "focus": "real-world picture/video quality, HDR brightness & panel uniformity (TVs) or autofocus/low-light/overheating (cameras), smart OS speed/ads, ports, and warranty",
        "forbid": "Stay focused strictly on camera/TV image quality, hardware, and reliability.",
        "fallback_radar": [
            "Panel uniformity: check for dead pixels, clouding, or backlight bleed on dark screens.",
            "OS & thermal limits: budget smart TVs lag over time; compact cameras can overheat in 4K video.",
            "Warranty & installation: confirm panel warranty duration and authorized installation terms.",
        ],
        "fallback_checklist": [
            "Wait for authorized technician open-box inspection (for TVs) or record an uncut unboxing video.",
            "Run solid-color screen tests for dead pixels/bleed and verify all HDMI/USB ports work.",
            "Verify serial number and official brand warranty registration immediately.",
        ],
    },
    "general_goods": {
        "focus": "build quality, material honesty, real-world durability, value for money, and seller authenticity/return coverage",
        "forbid": "NEVER mention irrelevant electronics parts like battery, charging port, camera, GPU, or display unless actually present in the listing.",
        "fallback_radar": [
            "Material & durability: verify listed materials hold up under daily wear without cracking or loosening.",
            "Listing accuracy: confirm actual dimensions, capacity, and included accessories match photos.",
            "Seller & returns: confirm return/replacement eligibility before opening sealed consumables.",
        ],
        "fallback_checklist": [
            "Inspect the item immediately on delivery for transit damage, missing parts, or mismatched model.",
            "Verify dimensions, capacity, and build finish against the listing description.",
            "Keep packaging intact until you test core functionality within the return window.",
        ],
    },
}

_BANNED_ALT_PHRASES = (
    "vetted",
    "peer",
    "authorized seller",
    "best value option",
    "similar option",
    "recommended alternative",
    "trusted option",
    "alternative option",
    "comparable model",
    "competitor model",
    "generic ",
)

_GENERIC_FILLER_RE = re.compile(
    r"(?:verify key claims(?:,\s*long-term reliability,?\s*and return policy)?\s*first\.?"
    r"|compare trusted [^.]*options before buying\.?)",
    re.IGNORECASE,
)

_EXAGGERATED_CLAIM_RE = re.compile(
    r"\b(?:dslr[- ]grade|zero\s+thermal|no\s+throttl|10x\s+true\s+optical|"
    r"100%|unbreakable|48[- ]hour|unlimited|lifetime\s+battery|zero\s+lag|best[- ]in[- ]class)\b",
    re.IGNORECASE,
)


def _get_category_profile(category: str) -> dict[str, Any]:
    if category in _CATEGORY_PROFILES:
        return _CATEGORY_PROFILES[category]
    if category == "sensitive_beauty":
        return _CATEGORY_PROFILES["beauty_personal_care"]
    if category == "complex_tech":
        return _CATEGORY_PROFILES["smartphone_tablet"]
    return _CATEGORY_PROFILES["general_goods"]


async def _generate_with_model_fallback(
    client: genai.Client,
    contents: str,
    config: types.GenerateContentConfig,
) -> Any:
    global _WORKING_GEMINI_MODEL

    ordered: list[str] = []
    if _WORKING_GEMINI_MODEL:
        ordered.append(_WORKING_GEMINI_MODEL)
    for m in GEMINI_MODEL_CANDIDATES:
        if m not in ordered:
            ordered.append(m)

    last_exc: Exception | None = None
    for model_id in ordered:
        try:
            response = await client.aio.models.generate_content(
                model=model_id,
                contents=contents,
                config=config,
            )
            _WORKING_GEMINI_MODEL = model_id
            return response
        except Exception as exc:
            last_exc = exc
            logger.warning("Gemini model '%s' failed: %s", model_id, exc)
            if _WORKING_GEMINI_MODEL == model_id:
                _WORKING_GEMINI_MODEL = None

    if last_exc is not None:
        raise last_exc
    raise RuntimeError("No Gemini model candidates configured.")


def _extract_non_thought_text(response: Any) -> str:
    direct = (getattr(response, "text", None) or "").strip()
    if direct:
        return direct
    candidates = getattr(response, "candidates", None) or []
    if not candidates:
        return ""
    content = getattr(candidates[0], "content", None)
    parts = getattr(content, "parts", None) or []
    chunks: list[str] = []
    for part in parts:
        if getattr(part, "thought", False):
            continue
        part_text = getattr(part, "text", None)
        if isinstance(part_text, str) and part_text.strip():
            chunks.append(part_text.strip())
    return " ".join(chunks).strip()


def _strip_json_fences(raw_text: str) -> str:
    cleaned = raw_text.strip()
    match = re.match(r"^```(?:json)?\s*(.*?)\s*```$", cleaned, re.DOTALL | re.IGNORECASE)
    return match.group(1).strip() if match else cleaned


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    cleaned = _strip_json_fences(raw_text)
    candidates = [cleaned]
    match = re.search(r"\{.*\}", cleaned, re.DOTALL)
    if match:
        candidates.append(match.group(0))

    last_err: Exception | None = None
    for cand in candidates:
        variants = (
            cand,
            re.sub(r",\s*([}\]])", r"\1", cand),
        )
        for v in variants:
            try:
                parsed = json.loads(v, strict=False)
                if isinstance(parsed, dict):
                    return parsed
            except Exception as exc:
                last_err = exc

    if last_err is not None:
        raise last_err
    raise ValueError("No JSON object found in Gemini audit response.")


def _clamp_words(text: str, max_words: int) -> str:
    words = re.sub(r"\s+", " ", (text or "").strip()).split()
    if len(words) <= max_words:
        return " ".join(words)
    return " ".join(words[:max_words]).rstrip(" ,;:-")


def _clamp_chars(text: str, max_chars: int = 240) -> str:
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if len(cleaned) <= max_chars:
        return cleaned
    clipped = cleaned[: max_chars - 1].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return f"{clipped}."


def _clean_briefing_text(text: str, max_chars: int = 240) -> str:
    cleaned = _GENERIC_FILLER_RE.sub("", text or "")
    cleaned = re.sub(r"[*_`#]+", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .;-")
    if not cleaned:
        return ""
    if cleaned[-1] not in ".!?":
        cleaned += "."
    return _clamp_chars(cleaned, max_chars)


def _is_usable_url(url: str, platform: str = "") -> bool:
    clean = (url or "").strip()
    if not clean.startswith(("http://", "https://")):
        return False
    if platform.lower() == "reddit" or "reddit.com" in clean.lower():
        return is_valid_reddit_url(clean)
    return True


def _build_source_registry(
    evidence: list[dict[str, Any]],
    store_reviews: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, VerifiedSource], list[VerifiedSource]]:
    """Build deterministic [S#] -> VerifiedSource registry with strictly validated URLs."""
    registry: dict[str, VerifiedSource] = {}
    ordered: list[VerifiedSource] = []

    for item in evidence or []:
        sid = str(item.get("source_id") or "").strip().upper()
        if not sid:
            continue
        platform = str(item.get("source") or "reddit").lower()
        url = str(item.get("permalink") or item.get("url") or "").strip()
        if not _is_usable_url(url, platform):
            continue
        community = str(item.get("community") or platform).strip()
        if platform == "reddit" and community and not community.startswith("r/"):
            community = f"r/{community}"
        vs = VerifiedSource(
            source_id=sid,
            platform=platform,
            community=community,
            title=str(item.get("title") or community)[:120],
            excerpt=str(item.get("text") or "")[:550],
            url=url,
            author=str(item.get("author") or ""),
            upvotes=int(item.get("score") or 0),
            discussion_age_days=item.get("discussion_age_days"),
            account_age_days=item.get("account_age_days"),
            author_karma=item.get("author_karma"),
            author_post_count=item.get("author_post_count"),
            reply_agreement=str(item.get("reply_agreement") or "none"),  # type: ignore[arg-type]
            agreeing_replies=int(item.get("agreeing_replies") or 0),
            disagreeing_replies=int(item.get("disagreeing_replies") or 0),
            authenticity_score=int(item.get("authenticity_score") or 60),
            authenticity_tier=str(item.get("authenticity_tier") or "Genuine"),  # type: ignore[arg-type]
            authenticity_reasons=list(item.get("authenticity_reasons") or [])[:5],
            llm_authenticity_note="",
        )
        registry[sid] = vs
        ordered.append(vs)

    for rev in store_reviews or []:
        sid = str(rev.get("source_id") or "").strip().upper()
        if not sid:
            continue
        url = str(rev.get("url") or "").strip()
        if not _is_usable_url(url, "store"):
            continue
        platform_label = str(rev.get("platform_label") or rev.get("platform") or "Store")
        vs = VerifiedSource(
            source_id=sid,
            platform="store",
            community=platform_label,
            title=str(rev.get("title") or platform_label)[:120],
            excerpt=str(rev.get("text") or "")[:320],
            url=url,
            author="Verified Buyer" if "Verified Purchase" in (rev.get("authenticity_reasons") or []) else "Store Reviewer",
            upvotes=int(rev.get("upvotes") or 0),
            authenticity_score=int(rev.get("authenticity_score") or 65),
            authenticity_tier=str(rev.get("authenticity_tier") or "Genuine"),  # type: ignore[arg-type]
            authenticity_reasons=list(rev.get("authenticity_reasons") or [])[:4],
            llm_authenticity_note="",
        )
        registry[sid] = vs
        ordered.append(vs)

    return registry, ordered


def _resolve_citations(
    raw_ids: Any,
    registry: dict[str, VerifiedSource],
    fallback_text: str = "",
) -> tuple[list[str], list[SourceCitation], str]:
    """Deterministically resolve [S#] IDs to real clickable SourceCitations."""
    ids: list[str] = []
    if isinstance(raw_ids, str):
        ids = re.findall(r"S\d+", raw_ids.upper())
    elif isinstance(raw_ids, list):
        for entry in raw_ids:
            found = re.findall(r"S\d+", str(entry or "").upper())
            for sid in found:
                if sid not in ids:
                    ids.append(sid)

    citations: list[SourceCitation] = []
    valid_ids: list[str] = []
    for sid in ids:
        src = registry.get(sid)
        if not src or not src.url:
            continue
        valid_ids.append(sid)
        citations.append(
            SourceCitation(
                source_id=sid,
                label=src.community or src.platform,
                url=src.url,
                platform=src.platform,
            )
        )
        if len(citations) >= 3:
            break

    # If Gemini omitted source_ids, match the most topically overlapping verified source
    # (preferring external Reddit/forum/cross-store threads over current-page reviews)
    if not citations and registry and fallback_text:
        q_tokens = set(re.findall(r"[a-z0-9]{3,}", fallback_text.lower()))
        best_src: VerifiedSource | None = None
        best_score = 0.0
        for src in registry.values():
            s_tokens = set(re.findall(r"[a-z0-9]{3,}", f"{src.title} {src.excerpt}".lower()))
            overlap = len(q_tokens & s_tokens)
            if overlap == 0:
                continue
            ext_bonus = 0.5 if "(on-page)" not in (src.community or "").lower() else 0.0
            sc = overlap + ext_bonus
            if sc > best_score:
                best_score = sc
                best_src = src
        if best_src and best_score >= 1.0:
            valid_ids = [best_src.source_id]
            citations = [
                SourceCitation(
                    source_id=best_src.source_id,
                    label=best_src.community or best_src.platform,
                    url=best_src.url,
                    platform=best_src.platform,
                )
            ]

    primary_url = citations[0].url if citations else ""
    return valid_ids, citations, primary_url


def _format_verified_sources_for_prompt(sources: list[VerifiedSource]) -> str:
    if not sources:
        return "None."
    lines: list[str] = []
    for src in sources[:14]:
        bits = [src.community or src.platform, f"t={src.authenticity_score}"]
        if src.account_age_days is not None:
            bits.append(f"acct={src.account_age_days}d")
        if src.author_karma is not None:
            bits.append(f"k={src.author_karma}")
        if src.upvotes:
            bits.append(f"up={src.upvotes}")
        if src.reply_agreement != "none":
            bits.append(f"rep={src.reply_agreement}")
        text = re.sub(r"\s+", " ", src.excerpt).strip()[:320]
        lines.append(f"[{src.source_id}|{'|'.join(bits)}] {text}")
    return "\n".join(lines)


def _build_store_comparisons(
    req: AuditRequest,
    trusted_store_prices: list[dict[str, Any]] | None,
) -> tuple[list[PriceOffer], str]:
    offers: list[PriceOffer] = []
    cheaper_note = ""
    best_savings = 0.0

    # Include current page store ONLY if it has a verified star rating (1.0..5.0)
    if (
        req.url
        and req.page_rating is not None
        and 1.0 <= float(req.page_rating) <= 5.0
    ):
        url_low = req.url.lower()
        if "amazon.in" in url_low:
            cur_store = "Amazon.in (Current)"
        elif "amazon.com" in url_low:
            cur_store = "Amazon.com (Current)"
        elif "flipkart.com" in url_low:
            cur_store = "Flipkart (Current)"
        elif "croma.com" in url_low:
            cur_store = "Croma (Current)"
        elif "nykaa.com" in url_low:
            cur_store = "Nykaa (Current)"
        elif "myntra.com" in url_low:
            cur_store = "Myntra (Current)"
        else:
            cur_store = "Current Store"
        offers.append(
            PriceOffer(
                store_name=cur_store,
                price_inr=req.price_inr,
                price_display=f"₹{int(round(req.price_inr)):,}" if req.price_inr else "",
                rating=round(float(req.page_rating), 1),
                review_count=req.page_review_count,
                trust_tier="Check Seller" if "amazon" in url_low or "flipkart" in url_low else "Verified Retailer",
                review_snippet="",
                safety_note="Currently viewing",
                url=req.url,
            )
        )

    for item in (trusted_store_prices or [])[:6]:
        store = str(item.get("store_name") or "").strip()
        url = str(item.get("url") or "").strip()
        if not store or not url.startswith("http"):
            continue
        rating_val = item.get("rating")
        # Hide competing stores that do not have a verified star rating
        if not isinstance(rating_val, (int, float)) or not (1.0 <= float(rating_val) <= 5.0):
            continue
        p_val = item.get("price_inr")
        p_disp = str(item.get("price_display") or "").strip()
        rev_cnt = item.get("review_count")
        snippet = str(item.get("snippet") or "").strip()[:160]
        is_marketplace = store.lower() in {"amazon.in", "amazon.com", "flipkart"}
        trust_tier = "Check Seller" if is_marketplace else "Verified Retailer"
        safety_note = (
            "Verify authorized seller badge & return window"
            if is_marketplace
            else "Authorized retailer with brand warranty"
        )
        offers.append(
            PriceOffer(
                store_name=store,
                price_inr=float(p_val) if isinstance(p_val, (int, float)) else None,
                price_display=p_disp or "",
                rating=round(float(rating_val), 1),
                review_count=int(rev_cnt) if isinstance(rev_cnt, int) and rev_cnt > 0 else None,
                trust_tier=trust_tier,
                review_snippet=snippet,
                safety_note=safety_note,
                url=url,
            )
        )
        if (
            req.price_inr is not None
            and isinstance(p_val, (int, float))
            and req.price_inr - float(p_val) > best_savings
        ):
            best_savings = req.price_inr - float(p_val)
            cheaper_note = (
                f"₹{int(round(best_savings)):,} cheaper on {store} "
                f"(★ {round(float(rating_val), 1)}/5)"
            )

    if cheaper_note:
        return offers, cheaper_note
    if len(offers) > 1:
        summary_bits = [f"{o.store_name.replace(' (Current)', '')} {o.rating:.1f}★" for o in offers[:3] if o.rating]
        return offers, f"Verified ratings across {len(offers)} sellers: {' · '.join(summary_bits)}."
    if len(offers) == 1:
        return offers, "Only this store exposed a verified star rating for the exact model."
    return offers, "No competing stores exposed verified star ratings for this exact model."


def _effective_priorities(req: AuditRequest) -> list[str]:
    prios = [p.strip() for p in (req.user_priorities or []) if p and p.strip()]
    if not prios and req.product_category != "simple_goods" and req.user_priority.strip():
        prios = [req.user_priority.strip()]
    return prios


def _build_audit_prompt(
    req: AuditRequest,
    sources: list[VerifiedSource],
    telemetry: Telemetry,
    seller_safety: SellerSafety,
    explicit_claims: list[str] | None = None,
    store_offers: list[PriceOffer] | None = None,
) -> str:
    clean_title, clean_bullets = clean_listing_inputs(req.title, req.bullets)
    bullets_block = (
        "\n".join(f"- {b}" for b in clean_bullets[:6])
        if clean_bullets
        else f"- {clean_title}"
    )
    specs_lines = [
        f"- {str(s).strip()[:110]}" for s in (req.specs or [])[:8] if str(s).strip()
    ]
    specs_block = ("\nSPECS & ADDITIONAL DETAILS:\n" + "\n".join(specs_lines)) if specs_lines else ""
    desc_clean = re.sub(r"\s+", " ", (req.description or "").strip())[:240]
    desc_block = f"\nDESC: {desc_clean}" if desc_clean else ""

    priorities = _effective_priorities(req)
    prio_str = ", ".join(priorities[:3]) if priorities else "Best Value"
    price_str = f"₹{req.price_inr:,.0f}" if req.price_inr is not None else "?"
    rating_str = f"{req.page_rating}/5" if req.page_rating else "?"
    concern_line = (
        f" | Focus: {req.specific_query.strip()}"
        if req.specific_query and req.specific_query.strip()
        else ""
    )

    stores_lines = [
        f"- {o.store_name}: {o.price_display or '?'}, {o.rating or '?'}/5"
        for o in (store_offers or [])[:4]
    ]
    stores_block = ("\nSTORES:\n" + "\n".join(stores_lines)) if stores_lines else ""

    resolved_category = detect_product_category(req.title, req.bullets, req.url)
    profile = _get_category_profile(resolved_category)

    return (
        f"PRODUCT ({resolved_category}): {clean_title}\n"
        f"Price: {price_str} | Rating: {rating_str} | Priorities: {prio_str}{concern_line}\n"
        f"Seller: {seller_safety.seller_name} (trust={seller_safety.trust_score}/100, risk={seller_safety.risk_level})\n"
        f"CLAIMS:\n{bullets_block}{specs_block}{desc_block}{stores_block}\n"
        f"SOURCES ({len(sources)} verified of {telemetry.scanned}):\n"
        f"{_format_verified_sources_for_prompt(sources)}\n\n"
        "Return ONLY valid JSON (no fences):\n"
        '{"verdict":"BUY|CAUTION|SKIP","truth_score":0-100,"verdict_headline":"<=10 words",'
        '"live_briefing":"2 crisp spoken sentences (<=210 chars)","claims_summary":"<=14 words",'
        '"pros":[{"title":"2-4 word specific feature title (e.g. Two-Day Battery Life, Strong ANC Isolation)","detail":"<=18 words","source_ids":["S1"]}],'
        '"cons":[{"title":"2-4 word specific issue title (e.g. Fragile Swivel Hinge, Pre-Installed Bloatware)","detail":"<=18 words","severity":"high|medium|low","source_ids":["S2"]}],'
        '"claim_markers":[{"exact_page_text":"VERBATIM from CLAIMS","status":"false|caveated|verified","reality_note":"<=18 words","source_ids":["S3"]}],'
        '"alternatives":[{"product_name":"Real Brand + Model","why_community_prefers_it":"<=18 words","reliability_note":"<=14 words durability/reliability advantage","reliability_score":0-100,"price_tier":"Cheaper|Similar|Higher","source_ids":["S4"]}],'
        '"flagged_sources":{"S#":"ONLY include if a source looks promotional, astroturfed, or strongly disputed (<=12 words)"}}\n\n'
        f"RULES: 1) Category focus: {profile['focus']}. {profile['forbid']} "
        "2) Cite ONLY real [S#] IDs from SOURCES above (never invent IDs/URLs). "
        "3) Pro & Con titles MUST accurately name the specific product feature or complaint in context (2-5 words, Title Case). NEVER use vague/meta titles like 'Good Quality', 'High Product Quality', 'Missing Pricing Details', 'Medium Risk Seller', 'Sparse Data', or raw sentence fragments. Keep Pros/Cons strictly about the product itself. "
        "4) ALWAYS return 2-3 real Brand+Model alternatives in the exact same category (NEVER the audited product itself): prioritize any good similar product mentioned across SOURCES (with its [S#] IDs), and if fewer than 2 are named in SOURCES, ALWAYS fill up to 2-3 with well-known reliable category peers using \"source_ids\":[]. "
        "5) Leave flagged_sources as {} if all sources look genuine."
    )


def _matches_current_product(alt_name: str, current_title: str) -> bool:
    if not alt_name or not current_title:
        return False
    alt_toks = set(re.findall(r"[a-z0-9]{2,}", alt_name.lower()))
    cur_toks = set(re.findall(r"[a-z0-9]{2,}", current_title.lower()))
    if not alt_toks or not cur_toks:
        return False
    # If every meaningful token of the suggested name is already inside the current product title, it's the same item
    return alt_toks.issubset(cur_toks)


def _match_alt_in_sources(
    alt_name: str,
    registry: dict[str, VerifiedSource],
) -> tuple[list[str], list[SourceCitation], str]:
    """Strictly match an alternative model ONLY to sources whose text actually names it."""
    tokens = [t for t in re.findall(r"[a-z0-9]{2,}", alt_name.lower()) if t not in {"the", "pro", "max", "plus", "ultra", "mini", "gen", "edition", "series", "wireless", "bluetooth", "headphones", "earbuds", "phone", "laptop"}]
    if not tokens:
        return [], [], ""
    # Require either exact phrase match or >=2 model/brand tokens (including any alphanumeric token)
    alnum_tokens = [t for t in tokens if any(c.isdigit() for c in t)]
    alt_low = alt_name.lower().strip()

    sids: list[str] = []
    citations: list[SourceCitation] = []
    for src in registry.values():
        if not src.url:
            continue
        hay = f"{src.title} {src.excerpt}".lower()
        hit = alt_low in hay
        if not hit:
            tok_hits = sum(1 for t in tokens if re.search(rf"\b{re.escape(t)}\b", hay))
            alnum_hit = not alnum_tokens or any(re.search(rf"\b{re.escape(t)}\b", hay) for t in alnum_tokens)
            if alnum_hit and tok_hits >= min(2, len(tokens)):
                hit = True
        if hit:
            sids.append(src.source_id)
            citations.append(
                SourceCitation(
                    source_id=src.source_id,
                    label=src.community or src.platform,
                    url=src.url,
                    platform=src.platform,
                )
            )
            if len(citations) >= 2:
                break
    return sids, citations, (citations[0].url if citations else "")


def _filter_and_resolve_alternatives(
    raw_alts: Any,
    registry: dict[str, VerifiedSource],
    current_title: str = "",
) -> list[AlternativeRecommendation]:
    if not isinstance(raw_alts, list):
        return []
    clean_alts: list[AlternativeRecommendation] = []
    seen_names: set[str] = set()
    tier_map = {"cheaper": "Cheaper", "similar": "Similar", "higher": "Higher"}

    for item in raw_alts:
        if not isinstance(item, dict):
            continue
        name = re.sub(r"\s+", " ", str(item.get("product_name") or "").strip())
        reason = re.sub(
            r"\s+", " ", str(item.get("why_community_prefers_it") or "").strip()
        )
        rel_note = re.sub(
            r"\s+", " ", str(item.get("reliability_note") or "").strip()
        )
        raw_rel_score = item.get("reliability_score")
        rel_score: int | None = None
        if raw_rel_score is not None:
            try:
                rel_score = max(0, min(100, int(round(float(raw_rel_score)))))
            except (TypeError, ValueError):
                rel_score = None

        raw_tier = str(item.get("price_tier") or "Similar").strip().lower()
        tier = tier_map.get(raw_tier, "Similar")
        mentions = max(1, int(item.get("mention_count") or 1))

        if len(name) < 3:
            continue
        name_lower = name.lower()
        if any(phrase in name_lower for phrase in _BANNED_ALT_PHRASES):
            continue
        if _matches_current_product(name, current_title):
            continue
        if name_lower in seen_names:
            continue
        seen_names.add(name_lower)

        # Resolve explicit [S#] citations strictly; fall back ONLY if source text actually names this model
        sids, citations, primary_url = _resolve_citations(
            item.get("source_ids"), registry, fallback_text=""
        )
        if not citations:
            sids, citations, primary_url = _match_alt_in_sources(name, registry)

        source_kind = "User Mentioned" if citations else "Reliable Peer"
        clean_alts.append(
            AlternativeRecommendation(
                product_name=name[:80],
                why_community_prefers_it=reason[:200]
                or "Frequently recommended as a dependable alternative in this segment.",
                reliability_note=rel_note[:160]
                or "Strong long-term owner satisfaction and consistent build quality.",
                reliability_score=rel_score,
                price_tier=tier,  # type: ignore[arg-type]
                source_kind=source_kind,  # type: ignore[arg-type]
                mention_count=max(mentions, len(citations)) if citations else 1,
                source_url=primary_url,
                source_ids=sids,
                citations=citations,
            )
        )
        if len(clean_alts) >= 4:
            break
    # Sort User Mentioned alternatives before Reliable Peer picks
    clean_alts.sort(key=lambda a: (0 if a.source_kind == "User Mentioned" else 1, -(a.reliability_score or 0)))
    return clean_alts


_PRO_SIGNAL_RE = re.compile(
    r"\b(?:great|good|love|loved|comfortable|solid|excellent|impressive|smooth|fast|"
    r"worth|value|amazing|best|sturdy|quiet|crisp|reliable|recommend|happy|nice|superb|clear)\b",
    re.IGNORECASE,
)
_CON_SIGNAL_RE = re.compile(
    r"\b(?:issue|issues|problem|problems|broke|broken|crack|cracking|creak|drain|heat|"
    r"heating|hot|noise|noisy|loud|poor|weak|bad|worst|disappoint|lag|slow|short|"
    r"height|small|tight|uncomfortable|return|refund|defect|faulty|fail|failed|complaint|flimsy|cheap)\b",
    re.IGNORECASE,
)


_FEATURE_TOPIC_TITLES: tuple[tuple[re.Pattern[str], str, str], ...] = (
    (re.compile(r"\b(?:battery|mah|backup|screen[- ]on|sot|charg(?:e|ing)|watt|supervooc|drain)\b", re.I), "Strong Battery & Charging", "Battery Drain & Charging"),
    (re.compile(r"\b(?:camera|photo|selfie|macro|telephoto|ultrawide|zoom|portrait|night\s*mode|lens|video)\b", re.I), "Capable Camera Output", "Camera Quality Limitations"),
    (re.compile(r"\b(?:anc|noise\s*cancell|isolation|ambient|transparency)\b", re.I), "Effective Noise Cancellation", "ANC Performance Caveats"),
    (re.compile(r"\b(?:sound|audio|bass|treble|clarity|speaker|ldac|codec|driver|tuning)\b", re.I), "Rich Audio Quality", "Audio Tuning Complaints"),
    (re.compile(r"\b(?:mic|microphone|call\s*quality|voice\s*pickup|calling)\b", re.I), "Clear Call Microphone", "Call Mic Clarity Issues"),
    (re.compile(r"\b(?:hinge|swivel|headband|crack|snap|foldable|chassis|frame|build|sturdy|durable|plastic|metal)\b", re.I), "Sturdy Build Quality", "Build & Durability Risk"),
    (re.compile(r"\b(?:display|screen|amoled|oled|lcd|brightness|nits|refresh|hz|bleed|green\s*line|panel)\b", re.I), "Crisp Display Quality", "Display & Panel Concerns"),
    (re.compile(r"\b(?:heat|heating|thermal|throttl|overheat|warm|fan\s*noise|cooling|iceloop)\b", re.I), "Effective Thermal Control", "Heating & Thermal Issues"),
    (re.compile(r"\b(?:software|ui|os|bloat|bloatware|ads|update|bug|lag|stutter|firmware|qmk|via)\b", re.I), "Smooth Software Experience", "Software & Bloatware Issues"),
    (re.compile(r"\b(?:performance|fast|smooth|gaming|snapdragon|dimensity|chip|processor|polling|latency|fps)\b", re.I), "Fast Everyday Performance", "Performance & Lag Issues"),
    (re.compile(r"\b(?:keycap|pbt|switch|typing|tactile|hot[- ]swap|stabilizer|knob|keyboard)\b", re.I), "Quality Typing Experience", "Keyboard & Switch Caveats"),
    (re.compile(r"\b(?:comfort|comfortable|ergonomic|cushion|foam|lumbar|back\s*support|reclin|earpad|fit|sizing|sole|grip)\b", re.I), "Comfortable Ergonomic Fit", "Comfort & Fit Drawbacks"),
    (re.compile(r"\b(?:pump|leak|airflow|air\s*throw|honeycomb|blower|motor|compressor|vibration)\b", re.I), "Strong Cooling & Airflow", "Motor & Maintenance Issues"),
    (re.compile(r"\b(?:skin|serum|niacinamide|retinol|salicylic|spf|white\s*cast|texture|breakout|irritat|fragrance)\b", re.I), "Effective Formula & Texture", "Skin Irritation & Sensitivity"),
    (re.compile(r"\b(?:price|value|budget|affordable|worth|cheap|expensive|overpriced)\b", re.I), "Strong Value for Money", "Pricing & Value Concerns"),
    (re.compile(r"\b(?:warranty|service|support|replacement|return|delivery)\b", re.I), "Dependable After-Sales Support", "Service & Warranty Concerns"),
)

_BAD_FEATURE_TITLE_RE = re.compile(
    r"^(?:"
    r"(?:good|great|high|nice|best|poor|bad)\s+(?:product|quality|product\s+quality|item|option|choice)"
    r"|(?:neutral|mixed|positive|negative)\s+.*sentiment"
    r"|(?:missing|sparse|limited|unverified)\s+(?:pricing|data|rating|cross[- ]store|reviews)"
    r"|(?:i|we|they|it|this|that|my|in\s+fact|no\s+one|first\s+thing|just|so|lol|tbh|honestly)\b"
    r")",
    re.IGNORECASE,
)

_CATEGORY_FALLBACK_PEERS: dict[str, list[dict[str, Any]]] = {
    "smartphone_tablet": [
        {"product_name": "OnePlus 12R", "why": "Strong battery endurance, reliable thermal stability, and clean OxygenOS performance.", "rel": "Consistent long-term hardware reliability and fast charging longevity.", "score": 86, "tier": "Similar"},
        {"product_name": "Samsung Galaxy S23", "why": "Trusted flagship camera consistency, IP68 build, and predictable long-term OS updates.", "rel": "Proven chassis durability and reliable multi-year software support.", "score": 89, "tier": "Higher"},
        {"product_name": "Nothing Phone (2a)", "why": "Clean bloatware-free UI with balanced everyday battery life and smooth software.", "rel": "Lightweight OS with fewer software stability complaints.", "score": 82, "tier": "Cheaper"},
    ],
    "audio_wearable": [
        {"product_name": "Sony WH-1000XM4", "why": "Proven foldable hinge design, strong ANC, and consistently high owner satisfaction.", "rel": "More durable folding hinge track record than newer slim hinges.", "score": 87, "tier": "Cheaper"},
        {"product_name": "Sennheiser Momentum 4", "why": "60-hour battery life and rich balanced audio tuning praised by audiophiles.", "rel": "Solid fabric-wrapped headband and dependable battery longevity.", "score": 85, "tier": "Similar"},
        {"product_name": "Bose QuietComfort Ultra", "why": "Top-tier all-day comfort and class-leading travel noise cancellation.", "rel": "Comfortable plush clamping force with sturdy folding joints.", "score": 86, "tier": "Higher"},
    ],
    "laptop_pc": [
        {"product_name": "Keychron V1 Max", "why": "Gasket-mounted typing feel, wireless flexibility, and full QMK/VIA customization.", "rel": "Sturdy CNC/ABS enclosure with reliable hot-swap sockets.", "score": 87, "tier": "Similar"},
        {"product_name": "Lenovo ThinkPad E14", "why": "Dependable keyboard, serviceable RAM/SSD slots, and consistent business-grade durability.", "rel": "Reinforced hinge and proven multi-year chassis reliability.", "score": 88, "tier": "Similar"},
        {"product_name": "Apple MacBook Air M2", "why": "Silent fanless efficiency, all-day battery backup, and strong long-term build quality.", "rel": "Aluminum unibody chassis with minimal thermal wear.", "score": 91, "tier": "Higher"},
    ],
    "cooling_appliance": [
        {"product_name": "LG 1.5 Ton 5 Star Dual Inverter AC", "why": "Quiet inverter compressor operation with wide authorized service coverage.", "rel": "Reliable copper condenser build and accessible spare parts.", "score": 86, "tier": "Similar"},
        {"product_name": "Daikin 1.5 Ton 5 Star Inverter AC", "why": "Consistent summer cooling output and strong compressor longevity.", "rel": "Proven heat-exchanger durability in high ambient temperatures.", "score": 88, "tier": "Higher"},
        {"product_name": "Symphony Diet 3D Air Cooler", "why": "Compact footprint with 3-side honeycomb pads and low power draw.", "rel": "Widely available replacement pumps and pads across India.", "score": 81, "tier": "Cheaper"},
    ],
    "home_appliance": [
        {"product_name": "LG Direct Drive Washing Machine", "why": "Low-vibration inverter motor and dependable nationwide service network.", "rel": "10-year motor track record with fewer drum bearing issues.", "score": 87, "tier": "Similar"},
        {"product_name": "Bosch Series 6 Appliance", "why": "Consistent build precision and strong long-term mechanical reliability.", "rel": "Heavy-duty internal components built for daily family loads.", "score": 88, "tier": "Higher"},
    ],
    "footwear_apparel": [
        {"product_name": "ASICS Gel-Nimbus 26", "why": "Plush daily cushioning and dependable outsole wear resistance.", "rel": "Consistent midsole rebound and strong heel-collar durability.", "score": 88, "tier": "Higher"},
        {"product_name": "Nike Pegasus 41", "why": "Versatile all-day comfort, true-to-size fit, and durable rubber traction.", "rel": "Proven daily trainer outsole longevity over hundreds of kilometers.", "score": 86, "tier": "Similar"},
    ],
    "beauty_personal_care": [
        {"product_name": "CeraVe Foaming Facial Cleanser", "why": "Dermatologist-backed ceramide formula suited for daily barrier-safe use.", "rel": "Fragrance-free formulation with minimal irritation reports.", "score": 89, "tier": "Similar"},
        {"product_name": "Cetaphil Gentle Skin Cleanser", "why": "Mild non-stripping cleanser consistently recommended for sensitive skin.", "rel": "Decades-long gentle tolerance track record across skin types.", "score": 88, "tier": "Similar"},
    ],
    "camera_tv": [
        {"product_name": "Sony Bravia X74L 4K TV", "why": "Accurate color processing, reliable Google TV speed, and dependable panel QC.", "rel": "Strong brand panel warranty and consistent backlight uniformity.", "score": 87, "tier": "Similar"},
        {"product_name": "LG C3 OLED 4K TV", "why": "Class-leading contrast, responsive webOS, and reliable HDMI 2.1 gaming support.", "rel": "Mature OLED panel reliability with built-in burn-in protection.", "score": 90, "tier": "Higher"},
    ],
    "general_goods": [
        {"product_name": "Wakefit Napper Single Recliner", "why": "Consistent foam density, solid frame build, and dependable doorstep service.", "rel": "Reliable reclining mechanism with widely praised build finish.", "score": 85, "tier": "Similar"},
        {"product_name": "Green Soul Boston Recliner", "why": "Ergonomic lumbar cushioning and sturdy steel reclining frame.", "rel": "Durable upholstery stitching and responsive brand warranty.", "score": 84, "tier": "Similar"},
    ],
}


def _derive_contextual_feature_title(
    text: str,
    *,
    is_pro: bool,
    category: str = "general_goods",
) -> str:
    """Derive a clean, context-accurate 2-4 word feature title from review text."""
    combined = re.sub(r"\s+", " ", (text or "").strip())
    for pat, pro_title, con_title in _FEATURE_TOPIC_TITLES:
        if pat.search(combined):
            return pro_title if is_pro else con_title

    cat_defaults: dict[str, tuple[str, str]] = {
        "smartphone_tablet": ("Solid Daily Experience", "Everyday Usability Caveat"),
        "audio_wearable": ("Praised Listening Experience", "Everyday Audio Caveat"),
        "laptop_pc": ("Dependable Hardware Setup", "Hardware Design Tradeoff"),
        "cooling_appliance": ("Effective Room Cooling", "Cooling Performance Caveat"),
        "home_appliance": ("Reliable Daily Operation", "Long-Term Usage Caveat"),
        "footwear_apparel": ("Comfortable Everyday Wear", "Fit & Wear Drawback"),
        "beauty_personal_care": ("Well-Tolerated Formula", "Formula & Skin Caveat"),
        "camera_tv": ("Sharp Viewing Quality", "Display & Feature Caveat"),
    }
    pro_def, con_def = cat_defaults.get(
        category, ("Praised Owner Experience", "Reported Owner Drawback")
    )
    return pro_def if is_pro else con_def


def _sanitize_feature_title(
    title: str,
    detail: str,
    *,
    is_pro: bool,
    category: str = "general_goods",
) -> str:
    """Ensure every Pro/Con title accurately reflects the feature context (never raw sentence fragments)."""
    clean = re.sub(r"\s+", " ", (title or "").strip()).strip(" .:-–—")
    # Strip trailing unfinished connector words ("review: Still", "No one has got any")
    if (
        not clean
        or len(clean) < 4
        or ":" in clean
        or "!" in clean
        or _BAD_FEATURE_TITLE_RE.search(clean)
        or re.search(r"\b(?:still|very|the|a|an|of|to|for|with|and|or|any|is|are|was|were)$", clean, re.I)
    ):
        return _derive_contextual_feature_title(f"{clean} {detail}", is_pro=is_pro, category=category)
    return clean[:64]


def _fallback_similar_products(
    category: str,
    current_title: str,
    max_items: int = 2,
) -> list[AlternativeRecommendation]:
    """Return reliable, same-category Brand+Model peers if LLM returned none (never the audited item)."""
    # Refine general_goods peers for keyboards/mice if title indicates peripherals
    eff_cat = category
    title_low = (current_title or "").lower()
    if eff_cat == "laptop_pc" and not re.search(r"\b(?:keyboard|keychron|mouse|switch)\b", title_low):
        pool = [p for p in _CATEGORY_FALLBACK_PEERS["laptop_pc"] if "keychron" not in p["product_name"].lower()]
    elif eff_cat == "laptop_pc" and re.search(r"\b(?:keyboard|keychron)\b", title_low):
        pool = [
            {"product_name": "Keychron V1 Max", "why": "Gasket-mounted typing feel, tri-mode wireless, and full QMK/VIA support.", "rel": "Sturdy housing with reliable hot-swap PCB.", "score": 87, "tier": "Similar"},
            {"product_name": "Royal Kludge RK84", "why": "Compact wireless mechanical layout with solid battery and hot-swap switches.", "rel": "Widely adopted budget mechanical keyboard with dependable keycaps.", "score": 81, "tier": "Cheaper"},
        ]
    else:
        pool = _CATEGORY_FALLBACK_PEERS.get(eff_cat) or _CATEGORY_FALLBACK_PEERS["general_goods"]

    out: list[AlternativeRecommendation] = []
    for entry in pool:
        if _matches_current_product(entry["product_name"], current_title):
            continue
        out.append(
            AlternativeRecommendation(
                product_name=entry["product_name"],
                why_community_prefers_it=entry["why"],
                reliability_note=entry["rel"],
                reliability_score=entry["score"],
                price_tier=entry["tier"],  # type: ignore[arg-type]
                source_kind="Reliable Peer",
                mention_count=1,
                source_url="",
                source_ids=[],
                citations=[],
            )
        )
        if len(out) >= max_items:
            break
    return out


def _synthesize_fallback_pros_cons(
    ordered_sources: list[VerifiedSource],
    seller_safety: SellerSafety | None = None,
    category: str = "general_goods",
) -> tuple[list[CitedPoint], list[CitedPoint]]:
    """Deterministically extract context-titled cited Pros and Cons when LLM returns none."""
    pros: list[CitedPoint] = []
    cons: list[CitedPoint] = []
    used_pro_ids: set[str] = set()
    used_con_ids: set[str] = set()
    used_pro_titles: set[str] = set()
    used_con_titles: set[str] = set()

    for src in ordered_sources:
        text = re.sub(r"\s+", " ", (src.excerpt or src.title or "").strip())
        if len(text) < 20 or not src.url:
            continue
        cit = SourceCitation(
            source_id=src.source_id,
            label=src.community or src.platform,
            url=src.url,
            platform=src.platform,
        )
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if len(s.strip()) >= 18]
        if not sentences:
            sentences = [text]

        if len(cons) < 3 and src.source_id not in used_con_ids:
            con_sent = next((s for s in sentences if _CON_SIGNAL_RE.search(s)), "")
            if con_sent:
                title = _derive_contextual_feature_title(con_sent, is_pro=False, category=category)
                if title.lower() not in used_con_titles:
                    used_con_ids.add(src.source_id)
                    used_con_titles.add(title.lower())
                    cons.append(
                        CitedPoint(
                            title=title,
                            detail=_clamp_chars(con_sent, 150),
                            severity="medium",
                            source_ids=[src.source_id],
                            citations=[cit],
                        )
                    )

        if len(pros) < 3 and src.source_id not in used_pro_ids:
            pro_sent = next(
                (s for s in sentences if _PRO_SIGNAL_RE.search(s) and not _CON_SIGNAL_RE.search(s)),
                "",
            )
            if not pro_sent and _PRO_SIGNAL_RE.search(text):
                pro_sent = sentences[0]
            if pro_sent:
                title = _derive_contextual_feature_title(pro_sent, is_pro=True, category=category)
                if title.lower() not in used_pro_titles:
                    used_pro_ids.add(src.source_id)
                    used_pro_titles.add(title.lower())
                    pros.append(
                        CitedPoint(
                            title=title,
                            detail=_clamp_chars(pro_sent, 150),
                            severity="low",
                            source_ids=[src.source_id],
                            citations=[cit],
                        )
                    )

    if not pros and ordered_sources:
        top_src = ordered_sources[0]
        if top_src.url and (top_src.excerpt or top_src.title):
            txt = re.sub(r"\s+", " ", (top_src.excerpt or top_src.title).strip())
            pros.append(
                CitedPoint(
                    title=_derive_contextual_feature_title(txt, is_pro=True, category=category),
                    detail=_clamp_chars(txt, 150),
                    severity="low",
                    source_ids=[top_src.source_id],
                    citations=[
                        SourceCitation(
                            source_id=top_src.source_id,
                            label=top_src.community or top_src.platform,
                            url=top_src.url,
                            platform=top_src.platform,
                        )
                    ],
                )
            )
    if not cons and seller_safety and seller_safety.warnings:
        for w in seller_safety.warnings[:2]:
            cons.append(
                CitedPoint(
                    title="Seller & Policy Caution",
                    detail=_clamp_chars(w, 150),
                    severity="medium",
                    source_ids=[],
                    citations=[],
                )
            )

    return pros, cons


def _parse_cited_points(
    raw_items: Any,
    registry: dict[str, VerifiedSource],
    *,
    default_sev: str = "medium",
    is_pro: bool = True,
    category: str = "general_goods",
) -> list[CitedPoint]:
    if not isinstance(raw_items, list):
        return []
    out: list[CitedPoint] = []
    for item in raw_items[:5]:
        if isinstance(item, str) and item.strip():
            detail = item.strip()[:220]
            title = _derive_contextual_feature_title(detail, is_pro=is_pro, category=category)
            raw_ids: Any = []
            sev = default_sev
        elif isinstance(item, dict):
            raw_title = (
                item.get("title")
                or item.get("feature")
                or item.get("issue")
                or item.get("complaint")
                or item.get("point")
                or ""
            )
            raw_detail = (
                item.get("detail")
                or item.get("summary")
                or item.get("description")
                or item.get("text")
                or ""
            )
            detail = re.sub(r"\s+", " ", str(raw_detail).strip())[:240]
            title = _sanitize_feature_title(
                str(raw_title), detail, is_pro=is_pro, category=category
            )
            raw_ids = item.get("source_ids") or item.get("sources")
            raw_sev = str(item.get("severity") or default_sev).strip().lower()
            sev = raw_sev if raw_sev in {"high", "medium", "low"} else default_sev
        else:
            continue

        if not title and not detail:
            continue
        sids, citations, _ = _resolve_citations(
            raw_ids, registry, fallback_text=f"{title} {detail}"
        )
        out.append(
            CitedPoint(
                title=title or _derive_contextual_feature_title(detail, is_pro=is_pro, category=category),
                detail=detail or title,
                severity=sev,  # type: ignore[arg-type]
                source_ids=sids,
                citations=citations,
            )
        )
    return out


def _normalize_audit_dict(
    raw: dict[str, Any],
    registry: dict[str, VerifiedSource],
    ordered_sources: list[VerifiedSource],
    current_title: str = "",
    seller_safety: SellerSafety | None = None,
    category: str = "general_goods",
) -> AuditResponse:
    raw_score = raw.get("truth_score", 65)
    try:
        score = max(0, min(100, int(round(float(raw_score)))))
    except Exception:
        score = 65

    raw_verdict = str(raw.get("verdict") or "").strip().upper()
    if raw_verdict not in {"BUY", "CAUTION", "SKIP"}:
        verdict = "BUY" if score >= 75 else ("CAUTION" if score >= 50 else "SKIP")
    else:
        verdict = raw_verdict

    pros = _parse_cited_points(
        raw.get("pros") or raw.get("main_features_appreciated"),
        registry,
        default_sev="low",
        is_pro=True,
        category=category,
    )
    cons = _parse_cited_points(
        raw.get("cons") or raw.get("main_complaints"),
        registry,
        default_sev="medium",
        is_pro=False,
        category=category,
    )
    if not pros or not cons:
        fb_pros, fb_cons = _synthesize_fallback_pros_cons(
            ordered_sources, seller_safety, category=category
        )
        if not pros:
            pros = fb_pros
        if not cons:
            cons = fb_cons

    markers: list[ClaimMarker] = []
    for m in (raw.get("claim_markers") or [])[:5]:
        if not isinstance(m, dict):
            continue
        status = str(m.get("status") or "caveated").strip().lower()
        if status not in {"false", "caveated", "verified"}:
            status = "caveated"
        exact = re.sub(r"\s+", " ", str(m.get("exact_page_text") or "").strip())
        note = re.sub(r"\s+", " ", str(m.get("reality_note") or "").strip())
        excerpt = re.sub(r"\s+", " ", str(m.get("evidence_excerpt") or "").strip())
        if not exact:
            continue
        sids, citations, primary_url = _resolve_citations(
            m.get("source_ids"), registry, fallback_text=f"{exact} {note}"
        )
        if not excerpt and sids and sids[0] in registry:
            excerpt = registry[sids[0]].excerpt[:180]
        markers.append(
            ClaimMarker(
                exact_page_text=exact[:240],
                status=status,  # type: ignore[arg-type]
                reality_note=note[:240] or "Check verified owner reports for real-world behavior.",
                evidence_excerpt=excerpt[:220],
                source_url=primary_url,
                source_ids=sids,
                citations=citations,
            )
        )

    # Merge LLM flagged_sources (or legacy source_authenticity_notes) onto VerifiedSource items
    llm_notes = raw.get("flagged_sources") or raw.get("source_authenticity_notes")
    updated_sources: list[VerifiedSource] = []
    for src in ordered_sources:
        note_str = ""
        if isinstance(llm_notes, dict):
            note_str = str(
                llm_notes.get(src.source_id) or llm_notes.get(src.source_id.lower()) or ""
            ).strip()[:160]
        updated_sources.append(src.model_copy(update={"llm_authenticity_note": note_str}))

    briefing = _clean_briefing_text(
        str(raw.get("live_briefing") or raw.get("audio_summary") or ""),
        220,
    )
    headline = _clamp_words(
        _GENERIC_FILLER_RE.sub("", str(raw.get("verdict_headline") or "")).strip()
        or briefing,
        14,
    )
    claims_summary = _clamp_words(str(raw.get("claims_summary") or ""), 18)

    alternatives = _filter_and_resolve_alternatives(
        raw.get("alternatives"), registry, current_title=current_title
    )
    if not alternatives:
        alternatives = _fallback_similar_products(category, current_title, max_items=2)

    return AuditResponse.model_validate(
        {
            "verdict": verdict,
            "verdict_headline": headline,
            "claims_summary": claims_summary,
            "live_briefing": briefing,
            "truth_score": score,
            "pros": pros,
            "cons": cons,
            "claim_markers": markers,
            "alternatives": alternatives,
            "verified_sources": updated_sources,
            "failure_radar": [],
            "unboxing_checklist": [],
            "audio_summary": briefing,
            "cached": False,
        }
    )


def _build_fallback_audit(
    req: AuditRequest,
    registry: dict[str, VerifiedSource],
    ordered_sources: list[VerifiedSource],
    telemetry: Telemetry,
    seller_safety: SellerSafety,
    source_breakdown: SourceBreakdown,
    store_offers: list[PriceOffer],
    price_verdict: str,
) -> AuditResponse:
    """Return a clean, populated deterministic AuditResponse if Gemini is unavailable."""
    clean_title, clean_bullets = clean_listing_inputs(req.title, req.bullets)
    raw_claims = clean_bullets if clean_bullets else [clean_title or "Primary listing claim"]

    claim_markers: list[ClaimMarker] = []
    for idx, claim_text in enumerate(raw_claims[:4]):
        sids, citations, primary_url = _resolve_citations([], registry, fallback_text=claim_text)
        if _EXAGGERATED_CLAIM_RE.search(claim_text):
            status = "false"
            reality_note = "Marketing superlative requires verification against real owner reports."
        elif idx == 0:
            status = "verified"
            reality_note = "Core listed specification appears consistent with product class."
        else:
            status = "caveated"
            reality_note = "Real-world performance varies by usage; inspect verified discussions."
        claim_markers.append(
            ClaimMarker(
                exact_page_text=claim_text,
                status=status,  # type: ignore[arg-type]
                reality_note=reality_note,
                evidence_excerpt=registry[sids[0]].excerpt[:160] if sids and sids[0] in registry else "",
                source_url=primary_url,
                source_ids=sids,
                citations=citations,
            )
        )

    short_title = (clean_title or "this product").split("(")[0].strip()[:44]
    live_briefing = _clamp_chars(
        f"Caution on {short_title}: collected {len(ordered_sources)} verified sources, but live AI synthesis was temporarily unavailable.",
        220,
    )
    resolved_category = detect_product_category(req.title, req.bullets, req.url)
    profile = _get_category_profile(resolved_category)
    fb_pros, fb_cons = _synthesize_fallback_pros_cons(
        ordered_sources, seller_safety, category=resolved_category
    )
    fb_alts = _fallback_similar_products(resolved_category, clean_title, max_items=2)

    fallback = AuditResponse(
        verdict="CAUTION",
        verdict_headline=_clamp_words(
            f"Caution on {short_title}: live AI synthesis temporarily unavailable", 12
        ),
        claims_summary="Live AI synthesis was unavailable; showing deterministic highlights from verified reviews.",
        live_briefing=live_briefing,
        truth_score=60,
        telemetry=telemetry,
        pros=fb_pros,
        cons=fb_cons,
        claim_markers=claim_markers,
        seller_safety=seller_safety,
        alternatives=fb_alts,
        price_comparison=store_offers,
        store_comparisons=store_offers,
        price_safety_verdict=price_verdict,
        verified_sources=ordered_sources,
        source_breakdown=source_breakdown,
        failure_radar=list(profile["fallback_radar"]),
        unboxing_checklist=list(profile["fallback_checklist"]),
        audio_summary=live_briefing,
        cached=False,
    )
    fallback._is_fallback = True
    return fallback


async def _generate_audit_json_with_fallback(
    client: genai.Client,
    contents: str,
    config: types.GenerateContentConfig,
) -> dict[str, Any]:
    """Call Gemini models in priority order and retry next model if HTTP fails OR JSON is malformed."""
    global _WORKING_GEMINI_MODEL

    ordered: list[str] = []
    if _WORKING_GEMINI_MODEL:
        ordered.append(_WORKING_GEMINI_MODEL)
    for m in GEMINI_MODEL_CANDIDATES:
        if m not in ordered:
            ordered.append(m)

    last_exc: Exception | None = None
    for model_id in ordered:
        try:
            response = await asyncio.wait_for(
                client.aio.models.generate_content(
                    model=model_id,
                    contents=contents,
                    config=config,
                ),
                timeout=_GEMINI_AUDIT_TIMEOUT_SEC,
            )
            raw_text = _extract_non_thought_text(response)
            if not raw_text.strip():
                raise RuntimeError(f"Empty response from {model_id}")
            parsed = _extract_json_object(raw_text)
            _WORKING_GEMINI_MODEL = model_id
            return parsed
        except Exception as exc:
            last_exc = exc
            logger.warning("Gemini JSON audit failed on '%s': %s", model_id, exc)
            if _WORKING_GEMINI_MODEL == model_id:
                _WORKING_GEMINI_MODEL = None

    if last_exc is not None:
        raise last_exc
    raise RuntimeError("No Gemini model candidates configured.")


async def synthesize_audit(
    req: AuditRequest,
    evidence: list[dict[str, Any]],
    telemetry: Telemetry,
    seller_safety: SellerSafety,
    source_breakdown: SourceBreakdown | None = None,
    explicit_claims: list[str] | None = None,
    trusted_store_prices: list[dict[str, Any]] | None = None,
    store_reviews: list[dict[str, Any]] | None = None,
) -> AuditResponse:
    """Synthesize a rich, strictly source-cited AuditResponse via Gemini."""
    breakdown = source_breakdown or SourceBreakdown()
    if store_reviews:
        breakdown = breakdown.model_copy(update={"stores": len(store_reviews)})
    resolved_category = detect_product_category(req.title, req.bullets, req.url)
    effective_req = req.model_copy(update={"product_category": resolved_category})

    registry, ordered_sources = _build_source_registry(evidence, store_reviews)
    store_offers, price_verdict = _build_store_comparisons(effective_req, trusted_store_prices)

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        logger.warning("GEMINI_API_KEY is not set; returning fallback audit.")
        return _build_fallback_audit(
            effective_req,
            registry,
            ordered_sources,
            telemetry,
            seller_safety,
            breakdown,
            store_offers,
            price_verdict,
        )

    prompt = _build_audit_prompt(
        req=effective_req,
        sources=ordered_sources,
        telemetry=telemetry,
        seller_safety=seller_safety,
        explicit_claims=explicit_claims,
        store_offers=store_offers,
    )

    config = types.GenerateContentConfig(
        system_instruction=_SYSTEM_INSTRUCTION,
        response_mime_type="application/json",
        temperature=0.2,
        max_output_tokens=_MAX_OUTPUT_TOKENS,
    )

    try:
        client = genai.Client(api_key=api_key)
        raw_dict = await _generate_audit_json_with_fallback(
            client=client,
            contents=prompt,
            config=config,
        )
        audit = _normalize_audit_dict(
            raw_dict,
            registry,
            ordered_sources,
            current_title=effective_req.title,
            seller_safety=seller_safety,
            category=resolved_category,
        )
    except Exception as exc:
        traceback.print_exc()
        logger.warning("Gemini audit synthesis failed (%s); returning fallback.", exc)
        return _build_fallback_audit(
            effective_req,
            registry,
            ordered_sources,
            telemetry,
            seller_safety,
            breakdown,
            store_offers,
            price_verdict,
        )

    unified_briefing = _clean_briefing_text(
        (audit.live_briefing or "").strip()
        or (audit.audio_summary or "").strip()
        or (audit.verdict_headline or "").strip(),
        240,
    )

    result = audit.model_copy(
        update={
            "verdict_headline": _clamp_words(
                audit.verdict_headline or unified_briefing, 14
            ),
            "claims_summary": _clamp_words(audit.claims_summary, 18),
            "live_briefing": unified_briefing,
            "price_comparison": store_offers,
            "store_comparisons": store_offers,
            "price_safety_verdict": price_verdict,
            "telemetry": telemetry,
            "seller_safety": seller_safety,
            "source_breakdown": breakdown,
            "audio_summary": unified_briefing,
            "cached": False,
        }
    )
    result._is_fallback = False
    return result


analyze_product = synthesize_audit


# =========================================================================
# Grounded Follow-up Chat (Uses ALL scraped discussions, reviews & comparisons)
# =========================================================================
_CHAT_SYSTEM_INSTRUCTION = (
    "You are GroundTruth Copilot, a sharp consumer advocate answering a shopper's question "
    "strictly using the scraped Reddit/forum discussions, cross-store reviews, ratings, "
    "seller safety checks, and listing specs provided. Reply in clear, conversational plain "
    "text (no markdown, no raw URLs, no bullet lists) in 2-3 direct sentences (<=320 chars). "
    "If you reference a finding from a source, mention the community naturally (e.g., 'Reddit owners report...')."
)


def _select_relevant_sources_for_chat(
    user_query: str,
    keywords: list[str],
    sources: list[VerifiedSource],
    max_items: int = 8,
) -> list[VerifiedSource]:
    if not sources:
        return []
    q_tokens = set(re.findall(r"[a-z0-9]{2,}", f"{user_query} {' '.join(keywords)}".lower()))
    scored: list[tuple[float, VerifiedSource]] = []
    for src in sources:
        haystack = f"{src.title} {src.excerpt} {src.community}".lower()
        hits = sum(1 for tok in q_tokens if tok in haystack)
        rank = hits * 10.0 + (src.authenticity_score / 20.0)
        scored.append((rank, src))
    scored.sort(key=lambda p: p[0], reverse=True)
    return [src for _, src in scored[:max_items]]


def _build_followup_chat_prompt(
    req: ChatRequest,
    cached_audit: AuditResponse | None,
    extra_snippets: list[str],
    relevant_sources: list[VerifiedSource],
) -> str:
    full_title = re.sub(r"\s+", " ", (req.product_title or "").strip())[:180]
    _, clean_bullets = clean_listing_inputs(req.product_title, req.bullets)
    clean_query = re.sub(r"\s+", " ", (req.user_query or "").strip())[:180]
    price_str = f"₹{req.price_inr:,.0f}" if req.price_inr is not None else "Unknown"

    sections: list[str] = []
    if clean_bullets:
        sections.append("LISTING SPECS:\n" + "\n".join(f"- {b}" for b in clean_bullets[:6]))

    if cached_audit is not None:
        pros_str = "; ".join(f"{p.title}: {p.detail}" for p in cached_audit.pros[:4]) or "None"
        cons_str = "; ".join(f"{c.title}: {c.detail}" for c in cached_audit.cons[:4]) or "None"
        alts_str = ", ".join(
            f"{a.product_name} ({a.price_tier}: {a.why_community_prefers_it})"
            for a in cached_audit.alternatives[:3]
        ) or "None"
        stores_str = "; ".join(
            f"{s.store_name}: {s.price_display or 'N/A'}, {s.rating or 'N/A'}/5"
            for s in (cached_audit.store_comparisons or cached_audit.price_comparison)[:4]
        ) or "None"
        seller = cached_audit.seller_safety
        sections.append(
            f"AUDIT SUMMARY: {cached_audit.verdict} ({cached_audit.truth_score}/100)\n"
            f"Briefing: {cached_audit.live_briefing}\n"
            f"Pros: {pros_str}\n"
            f"Cons: {cons_str}\n"
            f"Seller: {seller.seller_name} ({seller.trust_score}/100, {seller.risk_level} risk; warnings={seller.warnings})\n"
            f"Stores: {stores_str}\n"
            f"Alternatives: {alts_str}"
        )

    if relevant_sources:
        src_lines = [
            f"[{s.source_id} | {s.community} | trust={s.authenticity_score}/100]: {s.excerpt[:280]}"
            for s in relevant_sources
        ]
        sections.append("SCRAPED VERIFIED DISCUSSIONS & REVIEWS:\n" + "\n".join(src_lines))

    if extra_snippets:
        trimmed_extras = "\n".join(
            f"- {re.sub(r'\\s+', ' ', s.strip())[:240]}"
            for s in extra_snippets[:3]
            if s and s.strip()
        )
        if trimmed_extras:
            sections.append(f"LIVE EXTRA SEARCH:\n{trimmed_extras}")

    resolved_cat = detect_product_category(req.product_title, req.bullets, req.url)
    profile = _get_category_profile(resolved_cat)

    return (
        f"PRODUCT (category={resolved_cat}): {full_title}\n"
        f"PRICE: {price_str}\n\n"
        f"{chr(10).join(sections)}\n\n"
        f"USER QUESTION: {clean_query}\n\n"
        f"Answer directly in 2-3 clear plain-text sentences (under 320 characters). {profile['forbid']} "
        "Ground your answer strictly in the scraped discussions, reviews, cross-store comparison, and specs above."
    )


def _build_fallback_chat_reply(
    req: ChatRequest,
    cached_audit: AuditResponse | None,
    extra_snippets: list[str],
    relevant_sources: list[VerifiedSource],
) -> str:
    kws = [k.lower() for k in (req.distilled_keywords or []) if k]
    if relevant_sources and kws:
        for src in relevant_sources:
            if any(k in src.excerpt.lower() for k in kws):
                return _clamp_chars(f"From {src.community}: {src.excerpt}", 280)
    if extra_snippets:
        return _clamp_chars(extra_snippets[0], 280)
    if cached_audit is not None:
        if cached_audit.live_briefing:
            return _clamp_chars(cached_audit.live_briefing, 280)
        return _clamp_chars(
            f"Verdict is {cached_audit.verdict} ({cached_audit.truth_score}/100): {cached_audit.verdict_headline}",
            280,
        )
    if req.bullets:
        return _clamp_chars(f"Listed spec: {req.bullets[0]}", 260)
    return "Run an audit on this product first so I can answer using scraped Reddit and store reviews."


async def answer_followup_chat(
    req: ChatRequest,
    cached_audit: AuditResponse | None,
    extra_snippets: list[str] | None = None,
) -> tuple[str, list[SourceCitation]]:
    """Answer a follow-up question grounded in all scraped audit data, returning (reply, citations)."""
    snippets = [s for s in (extra_snippets or []) if s and s.strip()][:3]
    all_sources = list(cached_audit.verified_sources) if cached_audit else []
    relevant_sources = _select_relevant_sources_for_chat(
        req.user_query, req.distilled_keywords, all_sources, max_items=8
    )
    citations = [
        SourceCitation(
            source_id=s.source_id,
            label=s.community or s.platform,
            url=s.url,
            platform=s.platform,
        )
        for s in relevant_sources[:3]
        if s.url
    ]

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return (
            _build_fallback_chat_reply(req, cached_audit, snippets, relevant_sources),
            citations,
        )

    prompt = _build_followup_chat_prompt(req, cached_audit, snippets, relevant_sources)
    base_config = types.GenerateContentConfig(
        system_instruction=_CHAT_SYSTEM_INSTRUCTION,
        temperature=0.2,
        max_output_tokens=1024,
    )

    try:
        client = genai.Client(api_key=api_key)
        response = await _generate_with_model_fallback(
            client=client,
            contents=prompt,
            config=base_config,
        )
        raw_reply = _extract_non_thought_text(response)
        if not raw_reply:
            return (
                _build_fallback_chat_reply(req, cached_audit, snippets, relevant_sources),
                citations,
            )
        plain_reply = re.sub(r"[*_`#>-]+", " ", raw_reply)
        final_reply = _clamp_chars(plain_reply, 320)
        return (
            final_reply or _build_fallback_chat_reply(req, cached_audit, snippets, relevant_sources),
            citations,
        )
    except Exception as exc:
        traceback.print_exc()
        logger.warning("Gemini follow-up chat failed (%s); using fallback.", exc)
        return (
            _build_fallback_chat_reply(req, cached_audit, snippets, relevant_sources),
            citations,
        )


# =========================================================================
# ElevenLabs TTS with Automatic Default Voice Fallback (JBFqnCBsd6RMkjVDRZzb)
# =========================================================================
async def _stream_elevenlabs_bytes(
    client: AsyncElevenLabs,
    *,
    voice_id: str,
    text: str,
    language_code: str = "",
) -> bytes:
    voice_settings = VoiceSettings(
        stability=0.45,
        similarity_boost=0.80,
        style=0.20,
        use_speaker_boost=True,
    )
    convert_kwargs: dict[str, Any] = {
        "voice_id": voice_id,
        "text": text,
        "model_id": ELEVENLABS_MODEL_ID,
        "output_format": ELEVENLABS_OUTPUT_FORMAT,
        "voice_settings": voice_settings,
    }
    if language_code:
        convert_kwargs["language_code"] = language_code

    audio_stream = client.text_to_speech.convert(**convert_kwargs)
    if isinstance(audio_stream, (bytes, bytearray)):
        audio_bytes = bytes(audio_stream)
    elif hasattr(audio_stream, "__aiter__"):
        buf = bytearray()
        async for chunk in audio_stream:
            if chunk:
                buf.extend(chunk)
        audio_bytes = bytes(buf)
    else:
        audio_bytes = b"".join(chunk for chunk in audio_stream if chunk)

    if not audio_bytes:
        raise RuntimeError("ElevenLabs returned an empty audio stream.")
    return audio_bytes


async def generate_voice_audio(text: str, language: str = "en") -> bytes:
    """Convert text to MP3 bytes via ElevenLabs Flash v2.5 with default voice fallback."""
    api_key = os.getenv("ELEVENLABS_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("ELEVENLABS_API_KEY is not set in backend/.env.")

    clean_text = (text or "").strip()
    if not clean_text:
        raise ValueError("Cannot generate audio from empty text.")

    # Normalize currency and acronyms for natural pronunciation
    spoken_text = re.sub(r"₹\s*([0-9][0-9,]*(?:\.[0-9]+)?)", r"\1 rupees", clean_text)
    spoken_text = spoken_text.replace("₹", "rupees ")
    spoken_text = re.sub(
        r"\bRs\.?\s*([0-9][0-9,]*(?:\.[0-9]+)?)",
        r"\1 rupees",
        spoken_text,
        flags=re.IGNORECASE,
    )
    spoken_text = re.sub(r"\bEMI\b", "E M I", spoken_text)
    spoken_text = re.sub(r"\bOTP\b", "O T P", spoken_text)
    spoken_text = re.sub(r"\bIMEI\b", "I M E I", spoken_text)
    spoken_text = re.sub(r"\s+", " ", spoken_text).strip()[:600]

    configured_voice = os.getenv("ELEVENLABS_VOICE_ID", "").strip()
    voice_candidates = list(
        dict.fromkeys(
            v for v in (configured_voice, DEFAULT_ELEVENLABS_VOICE_ID) if v
        )
    )
    clean_lang = (language or "").strip().lower()
    client = AsyncElevenLabs(api_key=api_key)

    last_exc: Exception | None = None
    for idx, voice_id in enumerate(voice_candidates):
        try:
            return await _stream_elevenlabs_bytes(
                client,
                voice_id=voice_id,
                text=spoken_text,
                language_code=clean_lang if idx == 0 else "",
            )
        except Exception as exc:
            last_exc = exc
            logger.warning(
                "ElevenLabs TTS attempt failed with voice_id=%s: %s", voice_id, exc
            )
            # If the error is clearly an auth/quota error (401/402), don't mask it
            err_lower = str(exc).lower()
            if "401" in err_lower or "invalid_api_key" in err_lower or "quota_exceeded" in err_lower:
                break

    raise RuntimeError(f"ElevenLabs synthesis failed: {last_exc}")
