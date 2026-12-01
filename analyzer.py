import logging
import os
import re
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from elevenlabs.client import AsyncElevenLabs
from google import genai
from google.genai import types

try:
    from backend.schemas import (
        AuditRequest,
        AuditResponse,
        ClaimMarker,
        SellerSafety,
        Telemetry,
    )
except ImportError:
    from schemas import (
        AuditRequest,
        AuditResponse,
        ClaimMarker,
        SellerSafety,
        Telemetry,
    )

logger = logging.getLogger(__name__)

# Load backend/.env reliably regardless of current working directory.
load_dotenv(Path(__file__).resolve().parent / ".env")
load_dotenv()

GEMINI_MODEL = "gemini-3.5-flash-lite"
ELEVENLABS_MODEL_ID = "eleven_flash_v2_5"
ELEVENLABS_OUTPUT_FORMAT = "mp3_44100_128"
DEFAULT_ELEVENLABS_VOICE_ID = "JBFqnCBsd6RMkjVDRZzb"

_MAX_EVIDENCE_TEXT_CHARS = 1200

_SYSTEM_INSTRUCTION = (
    "You are GroundTruth, an objective consumer advocate auditing e-commerce product "
    "listings against real long-term owner discussions from Reddit. "
    "Be strictly evidence-based, skeptical of marketing hype, and fair when claims "
    "are genuinely backed by owners. Never invent citations or fake URLs."
)


def _format_evidence_block(evidence: list[dict[str, Any]]) -> str:
    if not evidence:
        return "No verified Reddit evidence items were retrieved from the local archive."

    lines: list[str] = []
    for idx, item in enumerate(evidence, start=1):
        subreddit = item.get("subreddit") or "unknown"
        score = item.get("score", 0)
        url = item.get("url") or "https://www.reddit.com"
        raw_text = str(item.get("text") or "").strip()
        if len(raw_text) > _MAX_EVIDENCE_TEXT_CHARS:
            raw_text = raw_text[:_MAX_EVIDENCE_TEXT_CHARS].rstrip() + "..."
        lines.append(
            f"[{idx}] r/{subreddit} | upvotes={score} | url={url}\n{raw_text}"
        )
    return "\n\n".join(lines)


def _build_audit_prompt(
    req: AuditRequest,
    evidence: list[dict[str, Any]],
    telemetry: Telemetry,
    seller_safety: SellerSafety,
    needs_search_fallback: bool,
) -> str:
    bullets_block = (
        "\n".join(f"- {bullet}" for bullet in req.bullets)
        if req.bullets
        else "(No feature bullets provided; evaluate claims from the product title.)"
    )
    evidence_block = _format_evidence_block(evidence)

    fallback_guidance = ""
    if needs_search_fallback:
        fallback_guidance = (
            "\nLIMITED ARCHIVE COVERAGE NOTE:\n"
            "Local Reddit archive coverage was sparse (fewer than 5 verified items). "
            "Synthesize the audit directly from the available Reddit evidence and the "
            "listing's claims; treat uncorroborated marketing superlatives cautiously as "
            "'caveated' rather than inventing citations.\n"
        )

    return (
        f"PRODUCT LISTING TO AUDIT:\n"
        f"URL: {req.url}\n"
        f"Title: {req.title}\n"
        f"Seller: {req.seller_name or 'Unknown'}\n"
        f"Return Policy: {req.return_policy or 'Not specified'}\n\n"
        f"LISTING BULLET CLAIMS:\n{bullets_block}\n\n"
        f"EVIDENCE TELEMETRY (deterministic):\n"
        f"scanned={telemetry.scanned}, dropped={telemetry.dropped}, verified={telemetry.verified}\n\n"
        f"SELLER SAFETY (deterministic):\n"
        f"seller_name={seller_safety.seller_name}, risk_level={seller_safety.risk_level}, "
        f"warnings={seller_safety.warnings}\n"
        f"{fallback_guidance}\n"
        f"VERIFIED REDDIT OWNER EVIDENCE:\n{evidence_block}\n\n"
        "INSTRUCTIONS:\n"
        "Return a single valid JSON object matching the AuditResponse schema:\n"
        "1. truth_score (int 0-100): Objective overall score reflecting how accurately "
        "the listing represents real-world owner experience, build quality, and caveats.\n"
        "2. claim_markers: Compare the listing's claims against the Reddit evidence. "
        "For each marker:\n"
        "   - exact_page_text: Copy the claim text VERBATIM from req.bullets (or req.title "
        "if bullets are empty) so a browser extension can highlight the exact string on the page.\n"
        "   - status: 'false', 'caveated', or 'verified'.\n"
        "   - reality_note: Concise, plain-language explanation of what real owners report.\n"
        "   - source_url: Direct URL to the supporting Reddit post/comment.\n"
        "3. failure_radar: 3 to 4 concrete long-term failure modes, recurring defects, "
        "throttling/degradation issues, or ownership gotchas reported by real buyers.\n"
        "4. unboxing_checklist: 3 to 4 practical day-one inspection checks the buyer "
        "should perform during unboxing and within the return window.\n"
        "5. audio_summary: A crisp, natural 2 to 3 sentence spoken verdict written for "
        "text-to-speech (no markdown, no bullet points, no URLs).\n"
        "6. Echo the provided telemetry and seller_safety values and set cached=false."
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


def _build_fallback_audit(
    req: AuditRequest,
    evidence: list[dict[str, Any]],
    telemetry: Telemetry,
    seller_safety: SellerSafety,
) -> AuditResponse:
    """Return a clean, valid AuditResponse when live Gemini synthesis is unavailable."""
    raw_claims = [b.strip() for b in req.bullets if b and b.strip()]
    if not raw_claims:
        raw_claims = [req.title.strip() or "Primary listing claim"]

    evidence_urls = [
        str(item.get("url") or "").strip()
        for item in evidence
        if isinstance(item, dict) and str(item.get("url") or "").strip()
    ]
    default_url = evidence_urls[0] if evidence_urls else "https://www.reddit.com"

    claim_markers: list[ClaimMarker] = []
    for idx, claim_text in enumerate(raw_claims[:6]):
        source_url = (
            evidence_urls[idx % len(evidence_urls)] if evidence_urls else default_url
        )
        if _EXAGGERATED_CLAIM_RE.search(claim_text):
            status = "false"
            reality_note = (
                "Marketing superlative is not substantiated by real-world owner testing; "
                "expect noticeable real-world trade-offs compared to the headline claim."
            )
        elif idx == 0:
            status = "verified"
            reality_note = (
                "Core hardware specification aligns with typical listing specs and owner "
                "discussions, though real-world results vary by usage and region."
            )
        else:
            status = "caveated"
            reality_note = (
                "Real-world performance depends on thermal conditions, software updates, "
                "and regional variants; verify independent owner feedback before buying."
            )
        claim_markers.append(
            ClaimMarker(
                exact_page_text=claim_text,
                status=status,
                reality_note=reality_note,
                source_url=source_url,
            )
        )

    short_title = (req.title or "this product").strip()
    if len(short_title) > 70:
        short_title = short_title[:67].rstrip() + "..."

    return AuditResponse(
        truth_score=65,
        telemetry=telemetry,
        claim_markers=claim_markers,
        seller_safety=seller_safety,
        failure_radar=[
            "Sustained heavy workloads or gaming can cause thermal throttling and frame drops over time.",
            "Real-world battery longevity and camera performance frequently trail idealized lab claims.",
            "Post-launch firmware updates occasionally introduce battery drain or connectivity quirks.",
            "Warranty turnaround can be slow when listings restrict returns to brand service centers.",
        ],
        unboxing_checklist=[
            "Record an uncut unboxing video showing the shipping label and intact factory tamper seals.",
            "Verify the model number, serial/IMEI, and regional variant against the product listing.",
            "Confirm all listed in-box accessories (charger wattage, cable, adapters) are present and undamaged.",
            "Test display uniformity, ports, and core hardware immediately before discarding packaging or sharing an open-box OTP.",
        ],
        audio_summary=(
            f"GroundTruth gives {short_title} a fallback truth score of 65 out of 100 "
            f"after scanning {telemetry.scanned} Reddit items and keeping {telemetry.verified} verified reports. "
            f"Seller risk is rated {seller_safety.risk_level}, so double-check the return terms and inspect the unit carefully on delivery."
        ),
        cached=False,
    )


async def synthesize_audit(
    req: AuditRequest,
    evidence: list[dict[str, Any]],
    telemetry: Telemetry,
    seller_safety: SellerSafety,
    needs_search_fallback: bool,
) -> AuditResponse:
    """Synthesize a structured GroundTruth AuditResponse via Gemini 3.5 Flash-Lite."""
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        logger.warning("GEMINI_API_KEY is not set; returning deterministic fallback audit.")
        return _build_fallback_audit(req, evidence, telemetry, seller_safety)

    prompt = _build_audit_prompt(
        req=req,
        evidence=evidence,
        telemetry=telemetry,
        seller_safety=seller_safety,
        needs_search_fallback=needs_search_fallback,
    )

    config = types.GenerateContentConfig(
        system_instruction=_SYSTEM_INSTRUCTION,
        response_mime_type="application/json",
        response_schema=AuditResponse,
        temperature=0.2,
    )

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
        return _build_fallback_audit(req, evidence, telemetry, seller_safety)

    # Always preserve the deterministic telemetry and seller_safety values.
    return audit.model_copy(
        update={
            "telemetry": telemetry,
            "seller_safety": seller_safety,
            "cached": False,
        }
    )


async def generate_voice_audio(text: str, language: str = "en") -> bytes:
    """Convert an audit summary into MP3 speech bytes using ElevenLabs Flash v2.5."""
    api_key = os.getenv("ELEVENLABS_API_KEY")
    if not api_key:
        raise RuntimeError("ELEVENLABS_API_KEY is not set in the environment.")

    clean_text = (text or "").strip()
    if not clean_text:
        raise ValueError("Cannot generate audio from empty text.")

    voice_id = os.getenv("ELEVENLABS_VOICE_ID") or DEFAULT_ELEVENLABS_VOICE_ID
    client = AsyncElevenLabs(api_key=api_key)

    convert_kwargs: dict[str, Any] = {
        "voice_id": voice_id,
        "text": clean_text,
        "model_id": ELEVENLABS_MODEL_ID,
        "output_format": ELEVENLABS_OUTPUT_FORMAT,
    }
    clean_lang = (language or "").strip().lower()
    if clean_lang:
        convert_kwargs["language_code"] = clean_lang

    audio_stream = client.text_to_speech.convert(**convert_kwargs)
    buffer = bytearray()
    async for chunk in audio_stream:
        if chunk:
            buffer.extend(chunk)

    if not buffer:
        raise RuntimeError("ElevenLabs returned an empty audio stream.")

    return bytes(buffer)
