from typing import Literal

from pydantic import BaseModel, Field


class AuditRequest(BaseModel):
    url: str
    title: str
    bullets: list[str] = Field(default_factory=list)
    page_reviews: list[str] = Field(default_factory=list)
    seller_name: str = ""
    return_policy: str = ""
    user_priority: str = "Best Value"
    user_priorities: list[str] = Field(default_factory=list)
    price_inr: float | None = None
    product_category: Literal[
        "complex_tech", "sensitive_beauty", "simple_goods"
    ] = "complex_tech"
    specific_query: str = ""


class Telemetry(BaseModel):
    scanned: int
    dropped: int
    verified: int


class ClaimMarker(BaseModel):
    exact_page_text: str
    status: Literal["false", "caveated", "verified"]
    reality_note: str
    source_url: str


class SellerSafety(BaseModel):
    seller_name: str
    risk_level: Literal["low", "medium", "high"]
    warnings: list[str]


class AlternativeRecommendation(BaseModel):
    product_name: str
    why_community_prefers_it: str
    price_tier: Literal["Cheaper", "Similar", "Higher"]
    source_url: str


class SourceBreakdown(BaseModel):
    reddit: int = 0
    hackernews: int = 0
    stackexchange: int = 0
    exa: int = 0


class PriceOffer(BaseModel):
    store_name: str
    price_inr: float | None = None
    price_display: str = ""
    trust_tier: Literal[
        "Official Store", "Verified Retailer", "Check Seller"
    ] = "Verified Retailer"
    safety_note: str = ""
    url: str = ""


class AuditResponse(BaseModel):
    verdict: Literal["BUY", "CAUTION", "SKIP"]
    verdict_headline: str
    claims_summary: str = ""
    live_briefing: str = ""
    truth_score: int = Field(ge=0, le=100)
    telemetry: Telemetry
    claim_markers: list[ClaimMarker]
    seller_safety: SellerSafety
    alternatives: list[AlternativeRecommendation] = Field(default_factory=list)
    price_comparison: list[PriceOffer] = Field(default_factory=list)
    price_safety_verdict: str = ""
    source_breakdown: SourceBreakdown = Field(default_factory=SourceBreakdown)
    failure_radar: list[str]
    unboxing_checklist: list[str]
    audio_summary: str = ""
    cached: bool = False


class ChatRequest(BaseModel):
    url: str = ""
    product_title: str = ""
    bullets: list[str] = Field(default_factory=list)
    price_inr: float | None = None
    user_query: str = ""
    distilled_keywords: list[str] = Field(default_factory=list)
    product_category: str = "complex_tech"


class ChatResponse(BaseModel):
    reply: str
    used_escalation: bool = False


class AudioRequest(BaseModel):
    text: str
    language: str = "en"
