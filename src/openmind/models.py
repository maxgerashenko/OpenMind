"""Domain models for crawled signals, pain points, criteria, presets, and validated ideas."""

from datetime import datetime, timezone
from enum import Enum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator


def utc_now() -> datetime:
    """Return current UTC timestamp."""
    return datetime.now(timezone.utc)


def new_id(prefix: str) -> str:
    """Generate a short prefixed identifier."""
    return f"{prefix}_{uuid4().hex[:10]}"


class SourceType(str, Enum):
    """Supported crawl sources."""

    HACKER_NEWS = "hackernews"
    REDDIT = "reddit"
    WEB_SEARCH = "web"
    RSS = "rss"
    # Marketplace listings: what small software businesses are for sale (niche, price, revenue).
    # These are supply/price signals, NOT user-pain posts; see SignalKind.
    EMPIRE_FLIPPERS = "empireflippers"
    BUSINESSES_FOR_SALE = "businessesforsale"
    MICRONS = "microns"
    BUY_MICRO_STARTUPS = "buymicrostartups"
    APP_ACQUIRE = "appacquire"
    # Verified-revenue startup directory, read through its official API (key required).
    TRUSTMRR = "trustmrr"
    # Directories of what founders are building (not pain posts, not for sale).
    Y_COMBINATOR = "ycombinator"
    BUILD_IN_PUBLIC = "buildinpublic"
    # Founder-interview podcast episodes (config.rss_urls on the source row).
    PODCAST = "podcast"
    # App reviews: real users complaining about apps/plugins they use (stay ordinary pain signals).
    APPLE_REVIEWS = "applereviews"
    WORDPRESS_REVIEWS = "wordpressreviews"


class SignalKind:
    """Value of RawSignal.metadata["signal_kind"]; absent means PAIN (community posts)."""

    PAIN = "pain"
    LISTING = "listing"  # a business/app for sale: niche, price, revenue
    INTERVIEW = "interview"  # a founder interview / podcast episode
    COMPANY = "company"  # an entry in a company directory (Y Combinator): what exists, not for sale
    PROMO = "promo"  # a maker promoting their own product (Show HN, Launch HN, "I built ...")


def is_pain_signal(signal: "RawSignal") -> bool:
    """Only community posts may feed pain-point extraction; listings and interviews may not."""
    return signal.metadata.get("signal_kind", SignalKind.PAIN) == SignalKind.PAIN


class SelectionVerdict(str, Enum):
    """Outcome of applying a selection preset to an evaluated business idea."""

    SELECTED = "selected"
    VALIDATE_FIRST = "validate_first"
    REJECTED = "rejected"
    # The board depends on a hypothesis that has no data behind it yet, so no verdict is given.
    NOT_ASSESSABLE = "not_assessable"


class RawSignal(BaseModel):
    """Normalized item crawled from an external community or search source."""

    id: str = Field(default_factory=lambda: new_id("sig"))
    run_id: str = ""
    source: SourceType
    external_id: str
    title: str
    body: str = ""
    url: str
    author: str = ""
    community: str = ""
    engagement_score: int = 0
    comment_count: int = 0
    published_at: datetime | None = None
    crawled_at: datetime = Field(default_factory=utc_now)
    query: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)


class PainPoint(BaseModel):
    """Extracted recurring problem or unmet need backed by crawled signals."""

    id: str = Field(default_factory=lambda: new_id("pain"))
    run_id: str = ""
    title: str
    summary: str
    target_persona: str
    severity: float = Field(ge=1.0, le=10.0)
    frequency_signal: str = ""
    existing_workarounds: list[str] = Field(default_factory=list)
    evidence_quotes: list[str] = Field(default_factory=list)
    signal_ids: list[str] = Field(default_factory=list)
    source_urls: list[str] = Field(default_factory=list)


class CriterionScore(BaseModel):
    """Evaluation of a single analytical criterion for a business idea."""

    criterion_id: str
    score: float = Field(ge=1.0, le=10.0)
    confidence: float = Field(default=0.7, ge=0.0, le=1.0)
    rationale: str
    evidence: list[str] = Field(default_factory=list)


class CriterionDefinition(BaseModel):
    """Definition and scoring rubric for an analytical criterion."""

    id: str
    name: str
    category: str
    description: str
    evidence_signals: list[str]
    scoring_anchors: dict[str, str]
    default_weight: float = Field(gt=0.0)
    is_killer_risk: bool = False


class SelectionPreset(BaseModel):
    """Weighted selection profile derived from analytical criteria."""

    id: str
    name: str
    description: str
    target_builder: str = ""
    weights: dict[str, float]
    min_criterion_scores: dict[str, float] = Field(default_factory=dict)
    min_selected_score: float = Field(default=72.0, ge=0.0, le=100.0)
    min_validate_score: float = Field(default=55.0, ge=0.0, le=100.0)
    # Hypotheses that must be measured from data before this board may give a verdict.
    # While any of them is in presets.UNMEASURED_CRITERIA every verdict is "not_assessable".
    requires_measured: list[str] = Field(default_factory=list)
    is_builtin: bool = False
    created_at: datetime = Field(default_factory=utc_now)

    @field_validator("weights")
    @classmethod
    def validate_weights(cls, value: dict[str, float]) -> dict[str, float]:
        if not value or sum(v for v in value.values() if v > 0) <= 0:
            raise ValueError("Preset weights must contain at least one positive weight.")
        return value


class PresetEvaluation(BaseModel):
    """Result of scoring and filtering a business idea under a selection preset."""

    preset_id: str
    preset_name: str
    weighted_score: float = Field(ge=0.0, le=100.0)
    verdict: SelectionVerdict
    failed_thresholds: list[str] = Field(default_factory=list)
    # Minimums that could not be checked because the idea has no score for that hypothesis.
    unscored_minimums: list[str] = Field(default_factory=list)
    # Unmeasured hypotheses that make the verdict "not_assessable" (empty otherwise).
    not_assessable: list[str] = Field(default_factory=list)
    breakdown: dict[str, float] = Field(default_factory=dict)


class BusinessIdea(BaseModel):
    """Structured business idea generated from pain points and evaluated on criteria."""

    id: str = Field(default_factory=lambda: new_id("idea"))
    run_id: str = ""
    pain_point_id: str = ""
    title: str
    one_liner: str
    problem_statement: str
    target_icp: str
    solution_concept: str
    monetization_model: str
    distribution_wedge: str
    mvp_scope: str
    assumptions_to_test: list[str] = Field(default_factory=list)
    validation_experiments: list[str] = Field(default_factory=list)
    kill_criteria: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    criterion_scores: list[CriterionScore] = Field(default_factory=list)
    source_urls: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)


class CrawlRequest(BaseModel):
    """Parameters for launching a crawl + analysis run."""

    query: str = Field(min_length=2)
    sources: list[SourceType] = Field(
        default_factory=lambda: [SourceType.HACKER_NEWS, SourceType.REDDIT]
    )
    subreddits: list[str] = Field(
        default_factory=lambda: ["SaaS", "Entrepreneur", "smallbusiness"]
    )
    rss_urls: list[str] = Field(default_factory=list)
    # Per-source config from the `sources` table, keyed by source id (e.g. podcast rss_urls).
    source_config: dict[str, dict[str, Any]] = Field(default_factory=dict)
    limit_per_source: int = Field(default=15, ge=1, le=50)
    preset_id: str = "bootstrapped_micro_saas"
    max_ideas: int = Field(default=5, ge=1, le=15)
    # True = ignore the "since last run" cutoff and crawl everything again.
    full_crawl: bool = False


class DiscoveryRun(BaseModel):
    """Persisted record of a crawl, extraction, and validation run."""

    id: str = Field(default_factory=lambda: new_id("run"))
    query: str
    sources: list[SourceType]
    preset_id: str
    status: str = "pending"
    llm_provider: str = "heuristic"
    signal_count: int = 0
    pain_point_count: int = 0
    idea_count: int = 0
    error: str = ""
    created_at: datetime = Field(default_factory=utc_now)
    completed_at: datetime | None = None
