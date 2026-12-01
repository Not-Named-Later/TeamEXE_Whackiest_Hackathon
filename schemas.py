from typing import Literal

from pydantic import BaseModel, Field


class AuditRequest(BaseModel):
    url: str
    title: str
    bullets: list[str] = Field(default_factory=list)
    seller_name: str = ""
    return_policy: str = ""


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


class AuditResponse(BaseModel):
    truth_score: int = Field(ge=0, le=100)
    telemetry: Telemetry
    claim_markers: list[ClaimMarker]
    seller_safety: SellerSafety
    failure_radar: list[str]
    unboxing_checklist: list[str]
    audio_summary: str
    cached: bool = False


class AudioRequest(BaseModel):
    text: str
    language: str = "en"
