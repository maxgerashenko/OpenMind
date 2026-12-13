"""Funded companies in an idea's niche, from the Y Combinator directory.

For each idea the directory is searched for companies about the same thing, and four inputs are
recorded: how many there are, what share is still alive, what share launched recently, and how big
the active ones are. These are extra inputs for custom hypotheses only; the 8 built-in criteria do
not read them.

Matching is a rough keyword match, not a judgement: a company matches when it shares at least two
RARE words with the idea (words used by fewer than 5% of companies), the shared rare words are
distinctive enough together, and at least one of them is in the company's one-liner or tags.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
from statistics import median

from openmind.matching import _words
from openmind.models import BusinessIdea, PainPoint, RawSignal

COMPANY_INPUT_IDS = ["yc_companies", "yc_survival", "yc_recent", "yc_team_size"]
RARE_SHARE = 0.05      # a word used by more of the directory than this says little about a niche
MIN_RARE_WORDS = 2
MIN_SCORE = 1.45       # sum over shared rare words of idf / log(N); one very rare word scores close to 1
MIN_FOR_RATES = 3      # shares and medians of fewer companies than this are noise, so they are not recorded
RECENT_YEARS = 3
DEAD_STATUS = "Inactive"


def company_launched(signal: RawSignal) -> datetime | None:
    try:
        when = datetime.fromisoformat(str(signal.metadata.get("launched_at") or ""))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def company_alive(signal: RawSignal) -> bool:
    return signal.metadata.get("status") != DEAD_STATUS


def company_team(signal: RawSignal) -> float | None:
    size = signal.metadata.get("team_size")
    return float(size) if isinstance(size, (int, float)) and not isinstance(size, bool) and size > 0 else None


class CompanyIndex:
    """The company directory prepared for matching (word sets and how common each word is)."""

    def __init__(self, companies: list[RawSignal]) -> None:
        self.rows: list[tuple[RawSignal, set[str], set[str]]] = []
        df: dict[str, int] = {}
        for c in companies:
            meta = c.metadata
            short = _words(" ".join([c.title, " ".join(meta.get("tags") or []), str(meta.get("subindustry") or "")]))
            full = short | _words(c.body)
            self.rows.append((c, short, full))
            for w in full:
                df[w] = df.get(w, 0) + 1
        self.df = df
        self.n = len(self.rows)

    def __len__(self) -> int:
        return self.n

    def match(self, text: str, query: str = "") -> list[tuple[float, RawSignal, list[str]]]:
        """Companies about the same thing as `text`, best first: (score, company, shared rare words)."""
        if self.n < 2:
            return []
        words = _words(text) - _words(query)
        rare = {w for w in words if 0 < self.df.get(w, 0) < max(2.0, self.n * RARE_SHARE)}
        if len(rare) < MIN_RARE_WORDS:
            return []
        scale = math.log(self.n)
        out: list[tuple[float, RawSignal, list[str]]] = []
        for company, short, full in self.rows:
            shared = rare & full
            if len(shared) < MIN_RARE_WORDS or not shared & short:
                continue
            score = sum(math.log(self.n / (1 + self.df[w])) for w in shared) / scale
            if score >= MIN_SCORE:
                out.append((round(score, 2), company, sorted(shared)))
        out.sort(key=lambda r: (-r[0], r[1].external_id))
        return out


def compute_company_inputs(
    text: str, index: CompanyIndex | None, query: str = "", now: datetime | None = None,
) -> list[tuple[str, float | None, str]]:
    """Input values for one idea. Empty when no directory is available: "not recorded" is not zero."""
    if index is None or not len(index):
        return []
    now = now or datetime.now(timezone.utc)
    found = [c for _, c, _ in index.match(text, query)]
    names = ", ".join(c.title.split(":")[0] for c in found[:6]) + (" ..." if len(found) > 6 else "")
    out: list[tuple[str, float | None, str]] = [
        ("yc_companies", float(len(found)), names or "no matching company in the directory"),
    ]
    if len(found) < MIN_FOR_RATES:
        return out
    n = len(found)
    alive = sum(1 for c in found if company_alive(c))
    out.append(("yc_survival", round(100 * alive / n, 1), f"{alive} of {n} still active, acquired or public"))
    cut = now - timedelta(days=365 * RECENT_YEARS)
    recent = sum(1 for c in found if (company_launched(c) or cut) > cut)
    out.append(("yc_recent", round(100 * recent / n, 1), f"{recent} of {n} launched in the last {RECENT_YEARS} years"))
    teams = [t for t in (company_team(c) for c in found if c.metadata.get("status") == "Active") if t]
    if teams:
        out.append(("yc_team_size", float(median(teams)), f"median of {len(teams)} active companies with a known team size"))
    return out


def compute_company_signal_inputs(signal: RawSignal, now: datetime | None = None) -> list[tuple[str, float | None, str]]:
    """What one company record itself carries (the per-idea values are built from these)."""
    now = now or datetime.now(timezone.utc)
    status = str(signal.metadata.get("status") or "unknown status")
    out: list[tuple[str, float | None, str]] = [
        ("yc_companies", 1.0, str(signal.metadata.get("batch") or "")),
        ("yc_survival", 100.0 if company_alive(signal) else 0.0, status),
    ]
    launched = company_launched(signal)
    if launched:
        recent = launched > now - timedelta(days=365 * RECENT_YEARS)
        out.append(("yc_recent", 100.0 if recent else 0.0, f"launched {launched:%Y-%m-%d}"))
    team = company_team(signal)
    if team:
        out.append(("yc_team_size", team, f"{team:g} people"))
    return out


def idea_niche_text(idea: BusinessIdea, pain_point: PainPoint | None) -> str:
    """The words that say what an idea is about."""
    return " ".join([
        idea.title, idea.problem_statement, idea.solution_concept, idea.target_icp,
        pain_point.title if pain_point else "", pain_point.summary if pain_point else "",
    ])
