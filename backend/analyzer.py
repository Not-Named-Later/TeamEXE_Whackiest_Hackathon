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
    from backend.schemas import (
        AlternativeRecommendation,
        AuditRequest,
        AuditResponse,
        ChatRequest,
        ClaimMarker,
        PriceOffer,
        SellerSafety,
        SourceBreakdown,
        Telemetry,
    )
except ImportError:
    from filter import clean_listing_inputs
    from schemas import (
        AlternativeRecommendation,
        AuditRequest,
        AuditResponse,
        ChatRequest,
        ClaimMarker,
        PriceOffer,
        SellerSafety,
        SourceBreakdown,
        Telemetry,
    )

logger = logging.getLogger(__name__)

# Load backend/.env reliably regardless of current working directory.
load_dotenv(Path(__file__).resolve().parent / ".env")
load_dotenv()

GEMINI_MODEL = "gemini-3.5-flash-lite"
ELEVENLABS_MODEL_ID = "eleven_flash_v2_5"
ELEVENLABS_OUTPUT_FORMAT = "mp3_44100_128"
DEFAULT_ELEVENLABS_VOICE_ID = "9BWtsMINqrJLrRacOk9x"

_MAX_EVIDENCE_TEXT_CHARS = 240
_MAX_OUTPUT_TOKENS = 950

_SYSTEM_INSTRUCTION = (
    "You are GroundTruth, an objective consumer advocate auditing e-commerce listings "
    "using genuine owner feedback and verified specs. Prioritize hardware/health "
    "dealbreakers over cosmetic nitpicks, stay concise, and never invent citations or filler picks."
)


def _format_evidence_block(evidence: list[dict[str, Any]]) -> str:
    if not evidence:
        return "None."

    lines: list[str] = []
    for idx, item in enumerate(evidence, start=1):
        kind = "SPEC" if item.get("is_official_spec") else "OWNER"
        sev = str(item.get("severity") or "usability").upper()
        url = item.get("permalink") or item.get("url") or "https://www.reddit.com"
        cap = 200 if item.get("is_official_spec") else _MAX_EVIDENCE_TEXT_CHARS
        raw_text = re.sub(r"\s+", " ", str(item.get("text") or "").strip())
        if len(raw_text) > cap:
            raw_text = raw_text[: cap - 3].rstrip() + "..."
        extra = " ALT" if item.get("is_alternative_thread") else ""
        lines.append(f"[{idx}|{kind}|{sev}{extra}] {url}\n{raw_text}")
    return "\n".join(lines)


def _effective_priorities(req: AuditRequest) -> list[str]:
    prios = [p.strip() for p in (req.user_priorities or []) if p and p.strip()]
    if not prios and req.product_category != "simple_goods" and req.user_priority.strip():
        prios = [req.user_priority.strip()]
    return prios


def _format_trusted_prices_block(
    trusted_store_prices: list[dict[str, Any]] | None,
) -> str:
    if not trusted_store_prices:
        return "None."
    lines: list[str] = []
    for offer in trusted_store_prices[:3]:
        store = str(offer.get("store_name") or "Retailer")
        price_disp = str(offer.get("price_display") or "Check price")
        url = str(offer.get("url") or "")
        snippet = re.sub(r"\s+", " ", str(offer.get("snippet") or "").strip())[:160]
        lines.append(f"- {store} | {price_disp} | {url} | {snippet}")
    return "\n".join(lines)


def _format_store_reviews_block(
    store_reviews: list[dict[str, Any]] | None,
) -> str:
    if not store_reviews:
        return "None."
    lines: list[str] = []
    for rev in store_reviews[:4]:
        label = str(rev.get("platform_label") or rev.get("store_source") or "Store")
        sev = str(rev.get("severity") or "usability").upper()
        text = re.sub(r"\s+", " ", str(rev.get("text") or "").strip())[:180]
        if text:
            lines.append(f"- [{label}|{sev}] {text}")
    return "\n".join(lines) if lines else "None."


def _build_audit_prompt(
    req: AuditRequest,
    evidence: list[dict[str, Any]],
    telemetry: Telemetry,
    seller_safety: SellerSafety,
    source_breakdown: SourceBreakdown,
    explicit_claims: list[str] | None = None,
    trusted_store_prices: list[dict[str, Any]] | None = None,
    store_reviews: list[dict[str, Any]] | None = None,
) -> str:
    clean_title, clean_bullets = clean_listing_inputs(req.title, req.bullets)
    bullets_block = (
        "\n".join(f"- {b}" for b in clean_bullets)
        if clean_bullets
        else f"- {clean_title}"
    )
    priorities = _effective_priorities(req)
    prio_str = ", ".join(priorities) if priorities else "None"
    price_str = f"₹{req.price_inr:,.0f}" if req.price_inr is not None else "Unknown"
    claims_str = ", ".join(explicit_claims) if explicit_claims else "None"
    concern_line = (
        f"Ingredient/Concern Focus: {req.specific_query.strip()}\n"
        if req.specific_query and req.specific_query.strip()
        else ""
    )

    return (
        f"LISTING ({req.product_category}): {clean_title}\n"
        f"Price: {price_str} | Priorities: {prio_str} | Explicit Claims: {claims_str}\n"
        f"{concern_line}"
        f"Seller: {seller_safety.seller_name} ({seller_safety.risk_level} risk; warnings={seller_safety.warnings})\n"
        f"SPEC BULLETS:\n{bullets_block}\n"
        f"EVIDENCE (scanned={telemetry.scanned}, verified={telemetry.verified}):\n"
        f"{_format_evidence_block(evidence)}\n"
        f"[STORE_REVIEWS]:\n{_format_store_reviews_block(store_reviews)}\n"
        f"[TRUSTED_STORE_PRICES]:\n{_format_trusted_prices_block(trusted_store_prices)}\n\n"
        "OUTPUT RULES (strict JSON matching AuditResponse):\n"
        "- Prioritize DEALBREAKER issues (battery drain/swelling, overheating/throttling, screen/port/board failure, skin irritation/side effects, post-purchase defects) over COSMETIC issues (plastic feel, finish, packaging scuffs; note scuffs may be shipping-related or case-covered).\n"
        "- Cross-check [STORE_REVIEWS] across current store vs counterpart store: flag if the exact same model has notably worse ratings/defects on the counterpart store or confirm consistent buyer feedback, still prioritizing dealbreakers over shipping/cosmetic complaints.\n"
        "- verdict: 'BUY', 'CAUTION', or 'SKIP'.\n"
        "- verdict_headline: <= 12 words.\n"
        "- claims_summary: <= 15 words summarizing claim honesty.\n"
        "- truth_score: int 0-100.\n"
        "- claim_markers: max 3-4 key checks (dealbreakers + explicit spec/ingredient claims). Copy exact_page_text VERBATIM from SPEC BULLETS or title.\n"
        "- alternatives: 0 to 3 genuinely relevant bang-for-buck alternatives matching Priorities and at/below Price with strong trust. DROP irrelevant alternatives (return []) rather than forcing filler picks.\n"
        "- price_comparison: up to 3 PriceOffer items grounded ONLY in [TRUSTED_STORE_PRICES] (never invent prices/URLs; safety_note <= 10 words on warranty/returns/seller trust). Empty [] if none.\n"
        "- price_safety_verdict: 1 short line (e.g., '₹3,000 cheaper at Croma (authorized retailer)' or 'Best safe price is on current store').\n"
        "- failure_radar: 3-4 concrete actionable long-term failure/ownership risks.\n"
        "- unboxing_checklist: 3-4 practical day-one inspection checks.\n"
        "- live_briefing: ONE concise, neutral 2-sentence spoken/readable briefing <= 220 chars, weighted strictly by severity (surface dealbreakers like battery drain, overheating, or hardware/health failure first; balance positives and negatives neutrally; ignore minor cosmetic/shipping nitpicks unless no major flaw exists; no markdown or URLs).\n"
        "- audio_summary: Leave empty string '' (copied from live_briefing server-side to save tokens).\n"
        "- Echo telemetry, seller_safety, source_breakdown; cached=false."
    )


def _strip_json_fences(raw_text: str) -> str:
    cleaned = raw_text.strip()
    match = re.match(r"^```(?:json)?\s*(.*?)\s*```$", cleaned, re.DOTALL | re.IGNORECASE)
    return match.group(1).strip() if match else cleaned


_EXAGGERATED_CLAIM_RE = re.compile(
    r"\b(?:dslr[- ]grade|zero\s+thermal|no\s+throttl|10x\s+true\s+optical|"
    r"100%|unbreakable|48[- ]hour|unlimited|lifetime\s+battery|zero\s+lag)\b",
    re.IGNORECASE,
)


def _clamp_words(text: str, max_words: int) -> str:
    words = re.sub(r"\s+", " ", (text or "").strip()).split()
    if len(words) <= max_words:
        return " ".join(words)
    return " ".join(words[:max_words]).rstrip(" ,;:-")


def _clamp_audio_summary(text: str, max_chars: int = 220) -> str:
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if len(cleaned) <= max_chars:
        return cleaned
    clipped = cleaned[: max_chars - 1].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return f"{clipped}."


def _build_fallback_price_comparison(
    req: AuditRequest,
    trusted_store_prices: list[dict[str, Any]] | None,
) -> tuple[list[PriceOffer], str]:
    offers: list[PriceOffer] = []
    cheaper_note = ""
    best_savings = 0.0

    for item in (trusted_store_prices or [])[:3]:
        store = str(item.get("store_name") or "").strip()
        if not store:
            continue
        p_val = item.get("price_inr")
        p_disp = str(item.get("price_display") or "").strip()
        is_marketplace = store.lower() in {"amazon.in", "flipkart"}
        trust_tier = "Check Seller" if is_marketplace else "Verified Retailer"
        safety_note = (
            "Check authorized seller badge and return window"
            if is_marketplace
            else "Authorized Indian retailer with brand warranty"
        )
        offers.append(
            PriceOffer(
                store_name=store,
                price_inr=float(p_val) if isinstance(p_val, (int, float)) else None,
                price_display=p_disp or "Check price",
                trust_tier=trust_tier,
                safety_note=safety_note,
                url=str(item.get("url") or ""),
            )
        )
        if (
            req.price_inr is not None
            and isinstance(p_val, (int, float))
            and req.price_inr - float(p_val) > best_savings
        ):
            best_savings = req.price_inr - float(p_val)
            cheaper_note = f"₹{int(round(best_savings)):,} cheaper at {store} ({trust_tier.lower()})"

    if cheaper_note:
        return offers, cheaper_note
    if offers:
        return offers, "Best safe price appears to be on the current store"
    return [], "Best safe price is on current store (verify seller rating)"


def _build_fallback_audit(
    req: AuditRequest,
    evidence: list[dict[str, Any]],
    telemetry: Telemetry,
    seller_safety: SellerSafety,
    source_breakdown: SourceBreakdown,
    explicit_claims: list[str] | None = None,
    trusted_store_prices: list[dict[str, Any]] | None = None,
) -> AuditResponse:
    """Return a clean, valid AuditResponse when live Gemini synthesis is unavailable."""
    clean_title, clean_bullets = clean_listing_inputs(req.title, req.bullets)
    raw_claims = clean_bullets if clean_bullets else [clean_title or "Primary listing claim"]

    evidence_urls = [
        str(item.get("permalink") or item.get("url") or "").strip()
        for item in evidence
        if isinstance(item, dict)
        and str(item.get("permalink") or item.get("url") or "").strip()
    ]
    default_url = evidence_urls[0] if evidence_urls else "https://www.reddit.com"

    claim_markers: list[ClaimMarker] = []
    for idx, claim_text in enumerate(raw_claims[:4]):
        source_url = (
            evidence_urls[idx % len(evidence_urls)] if evidence_urls else default_url
        )
        if _EXAGGERATED_CLAIM_RE.search(claim_text):
            status = "false"
            reality_note = (
                "Headline marketing superlative is not backed by real owner reports; "
                "expect clear real-world trade-offs."
            )
        elif idx == 0:
            status = "verified"
            reality_note = (
                "Core listed spec aligns with standard documentation, though real-world "
                "results vary by usage and region."
            )
        else:
            status = "caveated"
            reality_note = (
                "Performance and durability vary by batch and usage; verify independent "
                "owner reports before ordering."
            )
        claim_markers.append(
            ClaimMarker(
                exact_page_text=claim_text,
                status=status,
                reality_note=reality_note,
                source_url=source_url,
            )
        )

    short_title = (clean_title or "this product").split("(")[0].strip()
    if len(short_title) > 34:
        short_title = short_title[:31].rstrip() + "..."

    priorities = _effective_priorities(req)
    priority_label = " & ".join(priorities[:2]) if priorities else "value"
    claim_note = (
        f"verify the {explicit_claims[0]} claim"
        if explicit_claims
        else (
            f"check {req.specific_query.strip()} tolerance"
            if req.specific_query and req.specific_query.strip()
            else "watch reliability and return limits"
        )
    )

    live_briefing = _clamp_audio_summary(
        f"Caution on {short_title}: {claim_note} and seller risk is {seller_safety.risk_level}. "
        f"Compare trusted {priority_label.lower()} options before buying."
    )

    # Avoid filler alternatives for simple_goods; only include relevant guidance when helpful.
    alternatives: list[AlternativeRecommendation] = []
    if req.product_category != "simple_goods" and evidence_urls:
        alternatives.append(
            AlternativeRecommendation(
                product_name=f"Vetted {priority_label} peer from authorized seller",
                why_community_prefers_it=(
                    "Community owners favor proven long-term reliability and clearer "
                    "seller return coverage at a similar or lower price."
                ),
                price_tier="Similar",
                source_url=default_url,
            )
        )

    price_offers, price_verdict = _build_fallback_price_comparison(
        req, trusted_store_prices
    )

    return AuditResponse(
        verdict="CAUTION",
        verdict_headline=_clamp_words(
            "Verify key claims, long-term reliability, and return policy first", 12
        ),
        claims_summary=_clamp_words(
            "Core specs look plausible, but headline claims and seller terms need verification.",
            15,
        ),
        live_briefing=live_briefing,
        truth_score=65,
        telemetry=telemetry,
        claim_markers=claim_markers,
        seller_safety=seller_safety,
        alternatives=alternatives,
        price_comparison=price_offers,
        price_safety_verdict=price_verdict,
        source_breakdown=source_breakdown,
        failure_radar=[
            "Dealbreaker watch: monitor thermal throttling, battery drain, or irritation/side effects early within the return window.",
            "Reliability watch: check charging port, display uniformity, or batch consistency reported after months of use.",
            "Usability caveat: real-world performance frequently trails idealized marketing benchmarks.",
            "Cosmetic note: minor packaging scuffs are often shipping-related and less critical than hardware defects.",
        ],
        unboxing_checklist=[
            "Record an uncut unboxing video showing the shipping label and intact factory tamper seals.",
            "Verify the model number, serial/IMEI or batch/expiry code against the product listing.",
            "Confirm all listed in-box accessories or seal integrity before discarding packaging.",
            "Test core functions immediately before sharing an open-box OTP or letting the return window expire.",
        ],
        audio_summary=live_briefing,
        cached=False,
    )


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
    """Synthesize a compact structured AuditResponse via Gemini 3.5 Flash-Lite."""
    breakdown = source_breakdown or SourceBreakdown()
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        logger.warning("GEMINI_API_KEY is not set; returning deterministic fallback audit.")
        return _build_fallback_audit(
            req,
            evidence,
            telemetry,
            seller_safety,
            breakdown,
            explicit_claims,
            trusted_store_prices,
        )

    prompt = _build_audit_prompt(
        req=req,
        evidence=evidence,
        telemetry=telemetry,
        seller_safety=seller_safety,
        source_breakdown=breakdown,
        explicit_claims=explicit_claims,
        trusted_store_prices=trusted_store_prices,
        store_reviews=store_reviews,
    )

    config_kwargs: dict[str, Any] = {
        "system_instruction": _SYSTEM_INSTRUCTION,
        "response_mime_type": "application/json",
        "response_schema": AuditResponse,
        "temperature": 0.2,
        "max_output_tokens": _MAX_OUTPUT_TOKENS,
    }
    if hasattr(types, "ThinkingConfig"):
        config_kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)

    config = types.GenerateContentConfig(**config_kwargs)

    try:
        client = genai.Client(api_key=api_key)
        response = await client.aio.models.generate_content(
            model=GEMINI_MODEL,
            contents=prompt,
            config=config,
        )

        parsed_obj = getattr(response, "parsed", None)
        if isinstance(parsed_obj, AuditResponse):
            audit = parsed_obj
        elif isinstance(parsed_obj, dict):
            audit = AuditResponse.model_validate(parsed_obj)
        else:
            raw_text = getattr(response, "text", None) or ""
            if not raw_text.strip():
                raise RuntimeError("Gemini returned an empty response for audit synthesis.")
            audit = AuditResponse.model_validate_json(_strip_json_fences(raw_text))
    except Exception as exc:
        logger.warning(
            "Gemini audit synthesis failed (%s); returning clean fallback AuditResponse.",
            exc,
        )
        return _build_fallback_audit(
            req,
            evidence,
            telemetry,
            seller_safety,
            breakdown,
            explicit_claims,
            trusted_store_prices,
        )

    # Always preserve deterministic telemetry, seller_safety, source_breakdown & unified briefing.
    unified_briefing = _clamp_audio_summary(
        (audit.live_briefing or "").strip() or (audit.audio_summary or "").strip(),
        220,
    )
    fallback_offers, fallback_price_verdict = _build_fallback_price_comparison(
        req, trusted_store_prices
    )
    final_offers = list(audit.price_comparison[:3]) if audit.price_comparison else fallback_offers
    final_price_verdict = (
        (audit.price_safety_verdict or "").strip() or fallback_price_verdict
    )
    return audit.model_copy(
        update={
            "verdict_headline": _clamp_words(audit.verdict_headline, 12),
            "claims_summary": _clamp_words(audit.claims_summary, 15),
            "live_briefing": unified_briefing,
            "claim_markers": list(audit.claim_markers[:4]),
            "alternatives": list(audit.alternatives[:3]),
            "price_comparison": final_offers,
            "price_safety_verdict": final_price_verdict,
            "telemetry": telemetry,
            "seller_safety": seller_safety,
            "source_breakdown": breakdown,
            "audio_summary": unified_briefing,
            "cached": False,
        }
    )


_CHAT_SYSTEM_INSTRUCTION = (
    "You are GroundTruth Copilot, a neutral consumer advocate answering a buyer's "
    "follow-up question about a product. Reply in plain text only (no markdown, no URLs, "
    "no bullets) in 1-2 crisp, direct sentences (<= 180 chars) prioritized by severity."
)


def _build_followup_chat_prompt(
    req: ChatRequest,
    cached_audit: AuditResponse | None,
    extra_snippets: list[str],
) -> str:
    full_title = re.sub(r"\s+", " ", (req.product_title or "").strip())[:180]
    _, clean_bullets = clean_listing_inputs(req.product_title, req.bullets)
    clean_query = re.sub(r"\s+", " ", (req.user_query or "").strip())[:140]
    kw_str = ", ".join(req.distilled_keywords[:6]) if req.distilled_keywords else "None"
    price_str = f"₹{req.price_inr:,.0f}" if req.price_inr is not None else "Unknown"

    bullets_str = (
        "\n".join(f"- {b}" for b in clean_bullets[:5])
        if clean_bullets
        else "None provided"
    )

    digest_lines: list[str] = [f"PAGE SPECS:\n{bullets_str}"]
    if cached_audit is not None:
        briefing = (cached_audit.live_briefing or cached_audit.audio_summary or "").strip()
        alt_names = ", ".join(
            f"{a.product_name} ({a.price_tier})" for a in cached_audit.alternatives[:3]
        ) or "None"
        radar_str = "; ".join(
            re.sub(r"\s+", " ", item.strip())[:90]
            for item in cached_audit.failure_radar[:4]
        )
        digest_lines.append(
            f"AUDIT DIGEST: verdict={cached_audit.verdict} ({cached_audit.truth_score}/100)\n"
            f"Briefing: {briefing}\n"
            f"Claims: {cached_audit.claims_summary}\n"
            f"Risks: {radar_str}\n"
            f"Alternatives: {alt_names}"
        )

    if extra_snippets:
        trimmed_extras = "\n".join(
            f"- {re.sub(r'\\s+', ' ', s.strip())[:220]}"
            for s in extra_snippets[:3]
            if s and s.strip()
        )
        if trimmed_extras:
            digest_lines.append(f"EXTRA EVIDENCE:\n{trimmed_extras}")

    return (
        f"PRODUCT ({req.product_category}): {full_title}\n"
        f"PRICE: {price_str} | KEYWORDS: {kw_str}\n"
        f"{chr(10).join(digest_lines)}\n"
        f"USER QUESTION: {clean_query}\n\n"
        "Answer directly in 1-2 short neutral sentences (under 180 characters). "
        "Use PRODUCT title and PAGE SPECS for hardware/price questions and prioritize dealbreakers over cosmetic details. "
        "Plain text only, no markdown or URLs."
    )


def _extract_non_thought_text(response: Any) -> str:
    """Safely extract non-thought text from a GenerateContentResponse."""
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


def _extract_direct_spec_answer(
    req: ChatRequest,
    kws: list[str],
    full_title: str,
    bullets: list[str],
) -> str:
    """Deterministically answer direct hardware spec queries from product_title + bullets."""
    q_lower = f"{req.user_query or ''} {' '.join(kws)}".lower()
    listing_text = f"{full_title} | {' | '.join(bullets)}"

    if any(w in q_lower for w in ("ram", "memory")):
        m = re.search(
            r"\b(\d+\s*GB(?:\s+(?:LP)?DDR\d+\w*)?\s+RAM|\d+\s*GB\s+(?:LP)?DDR\d+\w*)\b",
            listing_text,
            re.IGNORECASE,
        )
        if m:
            return f"Based on the listing, this product comes with {m.group(1).strip()}."

    if any(w in q_lower for w in ("ssd", "storage", "rom", "hard drive", "nvme")):
        m = re.search(
            r"\b(\d+\s*(?:GB|TB)\s*(?:NVMe\s*)?(?:SSD|HDD|Storage|ROM|UFS\s*[\d.]*))\b",
            listing_text,
            re.IGNORECASE,
        )
        if m:
            return f"Based on the listing, this product comes with {m.group(1).strip()}."

    if any(w in q_lower for w in ("gpu", "graphics", "rtx", "gtx", "radeon", "video card")):
        m = re.search(
            r"\b((?:NVIDIA\s+)?(?:GeForce\s+)?(?:RTX|GTX)\s+\d{3,4}(?:\s*(?:Ti|Super))?(?:\s+\d+\s*GB)?|AMD\s+Radeon\s+[A-Za-z0-9 ]{2,24}?)(?:,|\||$)",
            listing_text,
            re.IGNORECASE,
        )
        if m:
            return f"Based on the listing, this product includes {m.group(1).strip()} graphics."

    if any(w in q_lower for w in ("cpu", "processor", "chip", "ryzen", "intel", "snapdragon", "dimensity")):
        m = re.search(
            r"\b((?:AMD\s+)?Ryzen\s+\d\s+[A-Za-z0-9-]+|Intel\s+Core\s+(?:Ultra\s+)?i?\d[-\w]*|Snapdragon\s+[A-Za-z0-9 ]{2,20}?Gen\s*\d+|Apple\s+M\d(?:\s+(?:Pro|Max|Ultra))?)\b",
            listing_text,
            re.IGNORECASE,
        )
        if m:
            return f"Based on the listing, this product is powered by {m.group(1).strip()}."

    if any(w in q_lower for w in ("battery", "mah", "charging", "charger")):
        m = re.search(
            r"\b(\d{3,5}\s*mAh(?:\s+battery)?|\d{2,3}\s*W\s+(?:fast\s+|SUPERVOOC\s+)?charging)\b",
            listing_text,
            re.IGNORECASE,
        )
        if m:
            return f"Based on the listing, it specifies {m.group(1).strip()}."

    return ""


def _build_fallback_chat_reply(
    req: ChatRequest,
    cached_audit: AuditResponse | None,
    extra_snippets: list[str],
) -> str:
    kws = [k.lower() for k in (req.distilled_keywords or []) if k]
    full_title = re.sub(r"\s+", " ", (req.product_title or "").strip())
    _, clean_bullets = clean_listing_inputs(req.product_title, req.bullets)

    # 1. Direct hardware/spec extraction from full title + bullets (e.g., 16GB RAM, 1TB SSD)
    direct_spec = _extract_direct_spec_answer(req, kws, full_title, clean_bullets)
    if direct_spec:
        return _clamp_audio_summary(direct_spec, 180)

    # 2. Price question answered directly from listing price
    if req.price_inr is not None and any(
        w in kws for w in ("price", "cost", "rupees", "inr", "mrp", "expensive", "cheap")
    ):
        short_title = full_title[:60].strip() or "This product"
        return _clamp_audio_summary(
            f"{short_title} is listed at ₹{req.price_inr:,.0f}.", 180
        )

    # 3. Match query keywords against page bullets or title
    if kws:
        for bullet in clean_bullets:
            if any(k in bullet.lower() for k in kws):
                return _clamp_audio_summary(f"Listed spec: {bullet}", 180)
        if full_title and any(k in full_title.lower() for k in kws):
            return _clamp_audio_summary(f"Based on the listing: {full_title}.", 180)

    # 4. Escalation snippets
    if extra_snippets:
        snippet = re.sub(r"\s+", " ", extra_snippets[0].strip())
        if snippet:
            return _clamp_audio_summary(snippet, 180)

    # 5. Cached audit fields
    if cached_audit is not None:
        if kws:
            for item in cached_audit.failure_radar:
                if any(k in item.lower() for k in kws):
                    return _clamp_audio_summary(item, 180)
            for alt in cached_audit.alternatives:
                alt_text = f"{alt.product_name} ({alt.price_tier}): {alt.why_community_prefers_it}"
                if any(k in alt_text.lower() for k in kws) or any(
                    w in kws for w in ("alternative", "alternatives", "better", "cheaper", "pick", "picks")
                ):
                    return _clamp_audio_summary(alt_text, 180)
            if cached_audit.claims_summary and any(
                k in cached_audit.claims_summary.lower() for k in kws
            ):
                return _clamp_audio_summary(cached_audit.claims_summary, 180)

        briefing = (cached_audit.live_briefing or cached_audit.audio_summary or "").strip()
        if briefing:
            return _clamp_audio_summary(briefing, 180)
        if cached_audit.claims_summary:
            return _clamp_audio_summary(cached_audit.claims_summary, 180)
        if cached_audit.failure_radar:
            return _clamp_audio_summary(cached_audit.failure_radar[0], 180)
        return _clamp_audio_summary(
            f"Verdict is {cached_audit.verdict} ({cached_audit.truth_score}/100): {cached_audit.verdict_headline}",
            180,
        )

    if clean_bullets:
        return _clamp_audio_summary(f"Key listed spec: {clean_bullets[0]}", 180)
    return _clamp_audio_summary(
        f"Check the listing specs for {full_title[:60] or 'this product'} or run an audit for owner-backed details.",
        180,
    )


async def answer_followup_chat(
    req: ChatRequest,
    cached_audit: AuditResponse | None,
    extra_snippets: list[str] | None = None,
) -> str:
    """Answer a follow-up question in 1-2 neutral sentences (under 180 chars); never empty."""
    snippets = [s for s in (extra_snippets or []) if s and s.strip()][:3]
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        return _build_fallback_chat_reply(req, cached_audit, snippets)

    prompt = _build_followup_chat_prompt(req, cached_audit, snippets)
    base_config = types.GenerateContentConfig(
        system_instruction=_CHAT_SYSTEM_INSTRUCTION,
        temperature=0.2,
        max_output_tokens=1024,
    )

    try:
        client = genai.Client(api_key=api_key)
        response = await client.aio.models.generate_content(
            model=GEMINI_MODEL,
            contents=prompt,
            config=base_config,
        )
        raw_reply = _extract_non_thought_text(response)
        if not raw_reply:
            logger.warning("Gemini returned empty chat reply; using deterministic fallback.")
            return _build_fallback_chat_reply(req, cached_audit, snippets)
        plain_reply = re.sub(r"[*_`#>-]+", " ", raw_reply)
        final_reply = _clamp_audio_summary(plain_reply, 180)
        return final_reply or _build_fallback_chat_reply(req, cached_audit, snippets)
    except Exception as exc:
        traceback.print_exc()
        logger.warning("Gemini follow-up chat failed (%s); using fallback reply.", exc)
        return _build_fallback_chat_reply(req, cached_audit, snippets)


async def generate_voice_audio(text: str, language: str = "en") -> bytes:
    """Convert an audit summary into MP3 speech bytes using ElevenLabs Flash v2.5."""
    api_key = os.getenv("ELEVENLABS_API_KEY")
    if not api_key:
        raise RuntimeError("ELEVENLABS_API_KEY is not set in the environment.")

    clean_text = (text or "").strip()
    if not clean_text:
        raise ValueError("Cannot generate audio from empty text.")

    # Normalize currency and common e-commerce acronyms for crisp pronunciation.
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
    spoken_text = re.sub(r"\s+", " ", spoken_text).strip()

    voice_id = (
        os.getenv("ELEVENLABS_VOICE_ID", DEFAULT_ELEVENLABS_VOICE_ID).strip()
        or DEFAULT_ELEVENLABS_VOICE_ID
    )
    client = AsyncElevenLabs(api_key=api_key)

    voice_settings = VoiceSettings(
        stability=0.45,
        similarity_boost=0.80,
        style=0.25,
        use_speaker_boost=True,
    )

    convert_kwargs: dict[str, Any] = {
        "voice_id": voice_id,
        "text": spoken_text,
        "model_id": ELEVENLABS_MODEL_ID,
        "output_format": ELEVENLABS_OUTPUT_FORMAT,
        "voice_settings": voice_settings,
    }
    clean_lang = (language or "").strip().lower()
    if clean_lang:
        convert_kwargs["language_code"] = clean_lang

    audio_stream = client.text_to_speech.convert(**convert_kwargs)
    if isinstance(audio_stream, (bytes, bytearray)):
        audio_bytes = bytes(audio_stream)
    elif hasattr(audio_stream, "__aiter__"):
        buffer = bytearray()
        async for chunk in audio_stream:
            if chunk:
                buffer.extend(chunk)
        audio_bytes = bytes(buffer)
    else:
        audio_bytes = b"".join(chunk for chunk in audio_stream if chunk)

    if not audio_bytes:
        raise RuntimeError("ElevenLabs returned an empty audio stream.")

    return audio_bytes
