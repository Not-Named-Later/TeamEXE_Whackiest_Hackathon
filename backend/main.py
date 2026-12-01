import asyncio
import hashlib
import logging
import os
import re
import traceback
from urllib.parse import urlparse

import httpx
from fastapi import FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware

try:
    from backend.analyzer import (
        answer_followup_chat,
        generate_voice_audio,
        synthesize_audit,
    )
    from backend.filter import (
        clean_and_score_evidence,
        evaluate_seller_safety,
        select_and_rank_store_reviews,
    )
    from backend.retriever import (
        _exa_lite_search,
        extract_product_tokens,
        extract_search_query,
        fetch_counterpart_store_reviews,
        fetch_multi_forum_evidence,
        fetch_trusted_store_prices,
    )
    from backend.schemas import (
        AudioRequest,
        AuditRequest,
        AuditResponse,
        ChatRequest,
        ChatResponse,
    )
except ImportError:
    from analyzer import (
        answer_followup_chat,
        generate_voice_audio,
        synthesize_audit,
    )
    from filter import (
        clean_and_score_evidence,
        evaluate_seller_safety,
        select_and_rank_store_reviews,
    )
    from retriever import (
        _exa_lite_search,
        extract_product_tokens,
        extract_search_query,
        fetch_counterpart_store_reviews,
        fetch_multi_forum_evidence,
        fetch_trusted_store_prices,
    )
    from schemas import (
        AudioRequest,
        AuditRequest,
        AuditResponse,
        ChatRequest,
        ChatResponse,
    )

logger = logging.getLogger(__name__)

app = FastAPI(title="GroundTruth API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

AUDIT_CACHE: dict[tuple[str, tuple[str, ...], str], AuditResponse] = {}


def _normalize_url(url: str) -> str:
    return url.strip().rstrip("/").lower()


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "groundtruth-backend"}


@app.post("/audit", response_model=AuditResponse)
async def audit_product(req: AuditRequest) -> AuditResponse:
    priorities = [p.strip() for p in req.user_priorities if p and p.strip()]
    if (
        not priorities
        and req.product_category != "simple_goods"
        and req.user_priority.strip()
    ):
        priorities = [req.user_priority.strip()]

    cache_key = (
        _normalize_url(req.url),
        tuple(sorted(p.lower() for p in priorities)),
        (req.specific_query or "").strip().lower(),
    )
    if cache_key in AUDIT_CACHE:
        return AUDIT_CACHE[cache_key].model_copy(update={"cached": True})

    clean_product_name, pre_core_tokens, pre_variant_tokens = extract_product_tokens(
        req.title
    )
    current_host = urlparse(req.url or "").netloc.lower().strip()

    evidence_bundle, trusted_store_prices, counterpart_reviews = await asyncio.gather(
        fetch_multi_forum_evidence(
            req.title,
            req.bullets,
            user_priority=req.user_priority,
            user_priorities=priorities,
            product_category=req.product_category,
            specific_query=req.specific_query,
        ),
        fetch_trusted_store_prices(
            clean_product_name,
            req.product_category,
            current_host=current_host,
        ),
        fetch_counterpart_store_reviews(
            clean_product_name,
            pre_variant_tokens,
            current_url=req.url,
            core_tokens=pre_core_tokens,
        ),
    )
    raw_evidence, core_tokens, variant_tokens, explicit_claims = evidence_bundle
    clean_evidence, telemetry, source_breakdown = clean_and_score_evidence(
        raw_evidence,
        core_tokens,
        variant_tokens,
        user_priority=req.user_priority,
        user_priorities=priorities,
        specific_query=req.specific_query,
    )
    selected_store_reviews = select_and_rank_store_reviews(
        req.page_reviews,
        counterpart_reviews,
        current_url=req.url,
        user_priorities=priorities,
        specific_query=req.specific_query,
    )
    seller_safety = evaluate_seller_safety(req.seller_name, req.return_policy)

    try:
        response = await synthesize_audit(
            req=req,
            evidence=clean_evidence,
            telemetry=telemetry,
            seller_safety=seller_safety,
            source_breakdown=source_breakdown,
            explicit_claims=explicit_claims,
            trusted_store_prices=trusted_store_prices,
            store_reviews=selected_store_reviews,
        )
    except Exception as exc:
        logger.exception("Audit synthesis failed for %s", req.url)
        raise HTTPException(
            status_code=502,
            detail=f"Audit synthesis failed: {exc}",
        ) from exc

    AUDIT_CACHE[cache_key] = response
    return response


_CHAT_STOPWORDS = {
    "a",
    "an",
    "and",
    "are",
    "about",
    "any",
    "can",
    "could",
    "did",
    "do",
    "does",
    "for",
    "good",
    "has",
    "have",
    "hey",
    "hi",
    "how",
    "i",
    "in",
    "is",
    "it",
    "its",
    "just",
    "know",
    "like",
    "me",
    "my",
    "of",
    "on",
    "or",
    "please",
    "product",
    "really",
    "should",
    "tell",
    "that",
    "the",
    "there",
    "this",
    "to",
    "was",
    "what",
    "when",
    "where",
    "which",
    "who",
    "why",
    "will",
    "with",
    "would",
    "you",
}


def _distill_chat_keywords(user_query: str, provided: list[str]) -> list[str]:
    cleaned = [k.strip().lower() for k in (provided or []) if k and k.strip()]
    if cleaned:
        return list(dict.fromkeys(cleaned))[:6]

    tokens = re.findall(r"[a-z0-9][a-z0-9+-]*", (user_query or "").lower())
    keywords: list[str] = []
    for tok in tokens:
        if len(tok) < 2 or tok in _CHAT_STOPWORDS:
            continue
        if tok not in keywords:
            keywords.append(tok)
    return keywords[:6]


def _lookup_cached_audit_by_url(url: str) -> AuditResponse | None:
    norm_url = _normalize_url(url)
    if not norm_url:
        return None
    matched: AuditResponse | None = None
    for key, value in AUDIT_CACHE.items():
        if isinstance(key, tuple) and key and key[0] == norm_url:
            matched = value
        elif isinstance(key, str) and key == norm_url:
            matched = value
    return matched


def _keywords_covered_by_cache(
    keywords: list[str],
    cached_audit: AuditResponse | None,
) -> bool:
    if cached_audit is None:
        return False
    if not keywords:
        return True

    digest_parts = [
        cached_audit.verdict,
        cached_audit.verdict_headline,
        cached_audit.claims_summary,
        cached_audit.live_briefing,
        cached_audit.audio_summary,
        cached_audit.seller_safety.seller_name,
        " ".join(cached_audit.seller_safety.warnings),
        " ".join(cached_audit.failure_radar),
        " ".join(cached_audit.unboxing_checklist),
        " ".join(
            f"{m.exact_page_text} {m.reality_note}" for m in cached_audit.claim_markers
        ),
        " ".join(
            f"{a.product_name} {a.why_community_prefers_it}"
            for a in cached_audit.alternatives
        ),
    ]
    digest_lower = " ".join(digest_parts).lower()
    return any(kw in digest_lower for kw in keywords)


async def _fetch_chat_escalation_snippets(
    product_title: str,
    keywords: list[str],
) -> list[str]:
    clean_product = extract_search_query(product_title) or product_title.strip()[:60]
    query = f"{clean_product} {' '.join(keywords[:3])}".strip()
    if not query:
        return []

    # Try ultra-compact Exa lite search first (num_results=3, max_characters=220, 4s timeout)
    try:
        async with httpx.AsyncClient(
            headers={"User-Agent": "GroundTruth-Hackathon/1.0"},
            timeout=httpx.Timeout(4.0),
        ) as client:
            exa_items = await asyncio.wait_for(
                _exa_lite_search(client, query, num_results=3, max_characters=220),
                timeout=4.0,
            )
            if exa_items:
                return [
                    re.sub(r"\s+", " ", str(it.get("text") or "").strip())[:220]
                    for it in exa_items[:3]
                    if str(it.get("text") or "").strip()
                ]
    except Exception as exc:
        logger.warning("Chat Exa escalation skipped/failed: %s", exc)

    # Optional ddgs fallback if installed in environment (4s timeout)
    try:
        from ddgs import DDGS  # type: ignore[import-not-found]

        def _run_ddgs() -> list[str]:
            out: list[str] = []
            with DDGS() as ddgs:
                for row in ddgs.text(query, max_results=3):
                    snippet = re.sub(
                        r"\s+",
                        " ",
                        f"{row.get('title', '')}: {row.get('body', '')}".strip(": "),
                    )[:220]
                    if snippet:
                        out.append(snippet)
            return out

        return await asyncio.wait_for(asyncio.to_thread(_run_ddgs), timeout=4.0)
    except Exception:
        return []


@app.post("/chat", response_model=ChatResponse)
async def followup_chat(req: ChatRequest) -> ChatResponse:
    if not (req.user_query or "").strip():
        return ChatResponse(
            reply="Please ask a question about this product's battery, reliability, specs, or alternatives.",
            used_escalation=False,
        )

    cached_audit: AuditResponse | None = None
    used_escalation = False
    try:
        keywords = _distill_chat_keywords(req.user_query, req.distilled_keywords)
        normalized_req = req.model_copy(update={"distilled_keywords": keywords})
        cached_audit = _lookup_cached_audit_by_url(req.url)

        extra_snippets: list[str] = []
        if not _keywords_covered_by_cache(keywords, cached_audit):
            used_escalation = True
            try:
                extra_snippets = await asyncio.wait_for(
                    _fetch_chat_escalation_snippets(req.product_title, keywords),
                    timeout=4.0,
                )
            except Exception:
                traceback.print_exc()
                extra_snippets = []

        reply = (
            await answer_followup_chat(normalized_req, cached_audit, extra_snippets)
        ).strip()
        if not reply:
            reply = (
                (cached_audit.live_briefing or cached_audit.verdict_headline)
                if cached_audit is not None
                else (
                    req.bullets[0][:180]
                    if req.bullets
                    else "Check the listing specs and Claims tab for key details."
                )
            )
        return ChatResponse(reply=reply, used_escalation=used_escalation)
    except Exception:
        traceback.print_exc()
        fallback = (
            (cached_audit.live_briefing or cached_audit.claims_summary or cached_audit.verdict_headline)
            if cached_audit is not None
            else (
                req.bullets[0][:180]
                if req.bullets
                else "I couldn't reach live data just now — check the Claims and Ownership tabs for key risks."
            )
        )
        return ChatResponse(
            reply=(fallback or "Check the Claims and Ownership tabs for key details.")[:180],
            used_escalation=used_escalation,
        )


AUDIO_CACHE: dict[str, bytes] = {}
DEFAULT_VOICE_ID = "9BWtsMINqrJLrRacOk9x"


@app.post("/audio")
async def generate_audio(req: AudioRequest) -> Response:
    if not req.text.strip():
        raise HTTPException(status_code=400, detail="Audio text must not be empty.")

    voice_id = os.getenv("ELEVENLABS_VOICE_ID", DEFAULT_VOICE_ID).strip() or DEFAULT_VOICE_ID
    cache_key = hashlib.sha256(f"{voice_id}:{req.text}".encode("utf-8")).hexdigest()

    if cache_key in AUDIO_CACHE:
        return Response(content=AUDIO_CACHE[cache_key], media_type="audio/mpeg")

    try:
        audio_bytes = await generate_voice_audio(req.text, req.language)
    except Exception as exc:
        logger.exception("ElevenLabs audio synthesis failed")
        raise HTTPException(
            status_code=502,
            detail=f"Audio generation failed: {exc}",
        ) from exc

    AUDIO_CACHE[cache_key] = audio_bytes
    return Response(content=audio_bytes, media_type="audio/mpeg")
