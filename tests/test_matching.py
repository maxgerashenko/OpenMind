"""Idea -> real app links: method and confidence are stored, weak matches are capped."""

from openmind.matching import MAX_KEYWORD_CONFIDENCE, match_idea
from openmind.models import BusinessIdea, PainPoint, RawSignal, SignalKind, SourceType
from openmind.storage.db import Database


def _idea(**over) -> BusinessIdea:
    base = dict(
        pain_point_id="pp1", title="Invoice chasing tool", one_liner="x",
        problem_statement="Freelancers waste time chasing late invoices and reconciling billing",
        target_icp="freelance designers", solution_concept="Automated invoice reminders with billing sync",
        monetization_model="m", distribution_wedge="d", mvp_scope="s",
    )
    return BusinessIdea(**{**base, **over})


def _post(title: str, **over) -> RawSignal:
    base = dict(source=SourceType.HACKER_NEWS, external_id=title[:8], title=title, url="https://news.ycombinator.com/item?id=1")
    return RawSignal(**{**base, **over})


def _listing(title: str, niche: str = "", **meta) -> RawSignal:
    return RawSignal(
        source=SourceType.MICRONS, external_id=title[:8], title=title, url="https://microns.io/" + title[:5],
        metadata={"signal_kind": SignalKind.LISTING, "niche": niche, **meta},
    )


def test_show_hn_post_is_linked_as_existing_app():
    sig = _post("Show HN: Nichestarter \u2013 Stop guessing what to build")
    rows = match_idea(_idea(), None, [sig], [])
    assert [(r["app_name"], r["method"], r["confidence"], r["app_url"]) for r in rows] == [
        ("Nichestarter", "launch_post", 0.9, sig.url)
    ]


def test_ask_hn_post_is_not_an_app():
    assert match_idea(_idea(), None, [_post("Ask HN: how do you chase invoices?")], []) == []


def test_listing_needs_two_shared_words_and_is_capped():
    weak = _listing("Pizza oven shop", niche="food", revenue=5)
    one = _listing("Calendar widget", niche="invoice")
    strong = _listing("Invoice billing reminder app", niche="invoice billing", revenue=1200.0, asking_price=30000.0)
    rows = match_idea(_idea(), None, [], [weak, one, strong])
    assert [r["app_name"] for r in rows] == ["Invoice billing reminder app"]
    r = rows[0]
    assert r["method"] == "listing_keywords" and 0 < r["confidence"] <= MAX_KEYWORD_CONFIDENCE
    assert "invoice" in r["matched_terms"] and r["details"]["revenue"] == 1200.0


def test_query_words_do_not_create_matches():
    rows = match_idea(_idea(problem_statement="small business pain points", solution_concept="x", target_icp="y"), None, [],
                      [_listing("Small business pain points app")], query="small business pain points")
    assert rows == []


def test_save_and_backfill(tmp_path):
    db = Database(tmp_path / "t.db")
    from openmind.models import DiscoveryRun
    run = DiscoveryRun(query="q", sources=[SourceType.HACKER_NEWS], preset_id="bootstrapped_micro_saas")
    db.save_run(run)
    sig = _post("Show HN: Thryft \u2013 Shopify for Instagram", run_id=run.id)
    db.save_signals(run.id, [sig])
    pp = PainPoint(run_id=run.id, title="t", summary="s", target_persona="p", severity=5, signal_ids=[sig.id])
    db.save_pain_points(run.id, [pp])
    idea = _idea(run_id=run.id, pain_point_id=pp.id)
    db.save_ideas(run.id, [idea])
    done = db.backfill_matches()
    assert done == {"runs": 1, "ideas": 1, "matches": 1}
    assert db.backfill_matches() == {"runs": 0, "ideas": 0, "matches": 0}
    (m,) = db.get_idea_matches(idea.id)
    assert (m["app_name"], m["method"], m["confidence"]) == ("Thryft", "launch_post", 0.9)
