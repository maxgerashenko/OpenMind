"""Proper analytical criteria and rubric definitions for business idea validation."""

from openmind.models import CriterionDefinition

ANALYTICAL_CRITERIA: list[CriterionDefinition] = [
    CriterionDefinition(
        id="pain_urgency",
        name="Pain Urgency & Frequency",
        category="market",
        description=(
            "How severe, frequent, and emotionally costly the problem is for the target user "
            "(vitamin vs. hair-on-fire painkiller)."
        ),
        evidence_signals=[
            "Repeated complaints across independent threads or communities",
            "Active hacking together of spreadsheets, scripts, or manual workarounds",
            "Explicit frustration, wasted hours, revenue loss, or compliance risk",
        ],
        scoring_anchors={
            "1-3": "Mild annoyance or rare problem; users tolerate status quo easily.",
            "4-6": "Recurring friction with moderate annoyance, some ad-hoc workarounds.",
            "7-8": "Frequent, costly bottleneck where users actively seek alternatives.",
            "9-10": "Urgent hair-on-fire pain with high financial, time, or legal cost.",
        },
        default_weight=0.16,
        is_killer_risk=True,
    ),
    CriterionDefinition(
        id="market_demand",
        name="Market Size & Demand Momentum",
        category="market",
        description=(
            "Reachable addressable demand, category growth trend, and volume of buyers "
            "experiencing the problem today."
        ),
        evidence_signals=[
            "High engagement (upvotes/comments) on problem posts",
            "Growing ecosystem, regulatory shift, or new workflow creating fresh demand",
            "Clear niche with thousands of identifiable buyers",
        ],
        scoring_anchors={
            "1-3": "Tiny or shrinking niche with unclear buyer volume.",
            "4-6": "Stable niche market sufficient for lifestyle/micro-SaaS revenue.",
            "7-8": "Large or fast-growing segment with clear expansion paths.",
            "9-10": "Massive, rapidly expanding market with strong tailwinds.",
        },
        default_weight=0.14,
    ),
    CriterionDefinition(
        id="willingness_to_pay",
        name="Willingness to Pay & Budget",
        category="economics",
        description=(
            "Whether target customers already have budget authority and spend money on "
            "inferior tools, agencies, or labor to solve this problem."
        ),
        evidence_signals=[
            "Mentions of 'I would pay for', expensive incumbents, or agency fees",
            "Clear ROI (saves payroll hours, prevents churn, or generates leads/revenue)",
            "B2B or prosumer buyer with credit-card purchasing power",
        ],
        scoring_anchors={
            "1-3": "Consumers expect free tools; unclear ROI or no budget.",
            "4-6": "Low-ticket prosumer pricing ($9-$29/mo) or price-sensitive buyers.",
            "7-8": "Clear ROI supporting $49-$299/mo B2B or high-value prosumer tiers.",
            "9-10": "Strong ROI supporting $500+/mo B2B contracts with existing budgets.",
        },
        default_weight=0.18,
        is_killer_risk=True,
    ),
    CriterionDefinition(
        id="competition_moat",
        name="Competitive Gap & Defensibility",
        category="defensibility",
        description=(
            "Quality of incumbent weaknesses (bloat, legacy UX, enterprise-only pricing) "
            "and ability to build a wedge or moat over time."
        ),
        evidence_signals=[
            "Complaints that existing tools are overpriced, clunky, or abandoned",
            "Underserved vertical or workflow integration gap",
            "Potential for workflow lock-in, proprietary data, or network effects",
        ],
        scoring_anchors={
            "1-3": "Crowded commodity with free dominant incumbents and zero differentiation.",
            "4-6": "Competitive space, but room for better UX or vertical focus.",
            "7-8": "Clear underserved wedge against slow/expensive legacy incumbents.",
            "9-10": "Strong structural gap plus compounding data or integration moat.",
        },
        default_weight=0.12,
    ),
    CriterionDefinition(
        id="distribution_access",
        name="Distribution & ICP Reachability",
        category="execution",
        description=(
            "How easily and cheaply you can find, reach, and convert the first 100 customers "
            "without massive ad spend."
        ),
        evidence_signals=[
            "Buyers congregate in identifiable subreddits, marketplaces, or directories",
            "High-intent search keywords or clear outbound trigger events",
            "Platform marketplace (Shopify, Slack, Chrome, HubSpot) distribution wedge",
        ],
        scoring_anchors={
            "1-3": "Hard-to-reach buyers, long enterprise procurement, or paid-only CAC.",
            "4-6": "Reachable via content/SEO or targeted outreach over several months.",
            "7-8": "Concentrated communities, directories, or app marketplaces for direct reach.",
            "9-10": "Built-in viral/marketplace loop or instant outbound trigger list.",
        },
        default_weight=0.12,
    ),
    CriterionDefinition(
        id="build_feasibility",
        name="MVP Build Feasibility & Speed",
        category="execution",
        description=(
            "Technical simplicity, low regulatory/platform risk, and ability to ship a "
            "credible v1 within 2-6 weeks."
        ),
        evidence_signals=[
            "Standard web/API stack without heavy hardware or deep R&D blockers",
            "Low dependence on fragile scraping or single-vendor API policy risk",
            "Narrow MVP workflow that still delivers core value",
        ],
        scoring_anchors={
            "1-3": "Heavy R&D, regulatory licensing, marketplace cold-start, or high API risk.",
            "4-6": "Moderate engineering scope (1-3 months) or notable integration complexity.",
            "7-8": "Clean software MVP shippable in 2-4 weeks with standard APIs.",
            "9-10": "Focused tool or automation shippable in days with minimal maintenance.",
        },
        default_weight=0.10,
    ),
    CriterionDefinition(
        id="time_to_revenue",
        name="Time to First Dollar",
        category="economics",
        description=(
            "Speed from initial prototype to first paying customer and validation signal "
            "(short sales cycle, immediate value realization)."
        ),
        evidence_signals=[
            "Self-serve signup or quick pilot without multi-stakeholder signoff",
            "Problem causes immediate pain this week rather than annual planning",
            "Pre-sellable via concierge MVP or paid pilot",
        ],
        scoring_anchors={
            "1-3": "6-12+ month sales cycle or requires critical mass before value.",
            "4-6": "1-3 months to close early adopters.",
            "7-8": "Weeks to first paid pilot or self-serve subscription.",
            "9-10": "Can pre-sell or convert paying users within days of launch.",
        },
        default_weight=0.10,
    ),
    CriterionDefinition(
        id="retention_potential",
        name="Retention & Expansion Potential",
        category="defensibility",
        description=(
            "Whether customers stay subscribed month after month because the product sits "
            "inside a recurring workflow rather than a one-time task."
        ),
        evidence_signals=[
            "Weekly or daily recurring workflow or ongoing monitoring/reporting",
            "Historical data accumulation or team collaboration increases switching cost",
            "Natural seat, usage, or tier expansion over time",
        ],
        scoring_anchors={
            "1-3": "One-and-done utility; users cancel immediately after single use.",
            "4-6": "Seasonal or periodic usage with moderate churn risk.",
            "7-8": "Core weekly workflow with strong renewal motivation.",
            "9-10": "Mission-critical daily system of record with expansion revenue.",
        },
        default_weight=0.08,
    ),
]

CRITERIA_BY_ID: dict[str, CriterionDefinition] = {
    c.id: c for c in ANALYTICAL_CRITERIA
}


def list_criteria() -> list[CriterionDefinition]:
    """Return all defined analytical criteria."""
    return list(ANALYTICAL_CRITERIA)


def get_criterion(criterion_id: str) -> CriterionDefinition | None:
    """Look up an analytical criterion by ID."""
    return CRITERIA_BY_ID.get(criterion_id)
