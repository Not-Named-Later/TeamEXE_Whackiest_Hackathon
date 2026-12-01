import logging

from fastapi import FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware

try:
    from backend.analyzer import generate_voice_audio, synthesize_audit
    from backend.filter import clean_and_score_evidence, evaluate_seller_safety
    from backend.retriever import fetch_reddit_evidence
    from backend.schemas import AudioRequest, AuditRequest, AuditResponse
except ImportError:
    from analyzer import generate_voice_audio, synthesize_audit
    from filter import clean_and_score_evidence, evaluate_seller_safety
    from retriever import fetch_reddit_evidence
    from schemas import AudioRequest, AuditRequest, AuditResponse

logger = logging.getLogger(__name__)

app = FastAPI(title="GroundTruth API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

AUDIT_CACHE: dict[str, AuditResponse] = {}


def _normalize_url(url: str) -> str:
    return url.strip().rstrip("/").lower()


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "groundtruth-backend"}


@app.post("/audit", response_model=AuditResponse)
async def audit_product(req: AuditRequest) -> AuditResponse:
    cache_key = _normalize_url(req.url)
    if cache_key in AUDIT_CACHE:
        return AUDIT_CACHE[cache_key].model_copy(update={"cached": True})

    raw_evidence = await fetch_reddit_evidence(req.title, req.bullets)
    clean_evidence, telemetry, needs_search_fallback = clean_and_score_evidence(
        raw_evidence
    )
    seller_safety = evaluate_seller_safety(req.seller_name, req.return_policy)

    try:
        response = await synthesize_audit(
            req=req,
            evidence=clean_evidence,
            telemetry=telemetry,
            seller_safety=seller_safety,
            needs_search_fallback=needs_search_fallback,
        )
    except Exception as exc:
        logger.exception("Audit synthesis failed for %s", req.url)
        raise HTTPException(
            status_code=502,
            detail=f"Audit synthesis failed: {exc}",
        ) from exc

    AUDIT_CACHE[cache_key] = response
    return response


@app.post("/audio")
async def generate_audio(req: AudioRequest) -> Response:
    if not req.text.strip():
        raise HTTPException(status_code=400, detail="Audio text must not be empty.")

    try:
        audio_bytes = await generate_voice_audio(req.text, req.language)
    except Exception as exc:
        logger.exception("ElevenLabs audio synthesis failed")
        raise HTTPException(
            status_code=502,
            detail=f"Audio generation failed: {exc}",
        ) from exc

    return Response(content=audio_bytes, media_type="audio/mpeg")
