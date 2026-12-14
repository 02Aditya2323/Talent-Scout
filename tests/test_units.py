from datetime import UTC, datetime

import httpx
import pytest

from scout import adzuna
from scout.nodes import insight_problems, looks_relevant
from scout.pay import annual_pay, guess_period
from scout.schemas import Fact, InsightDraft, Posting, PostingTags, SearchPlan
from scout.skills import count_skills
from scout.state import merge_postings
from scout.stats import analyse_market, outlook

NOW = datetime(2026, 12, 14, tzinfo=UTC)


def posting(i, title="Data Analyst", lo=None, hi=None, predicted=False, company="Acme"):
    return Posting(
        id=str(i),
        title=title,
        company=company,
        location="Bangalore",
        created=NOW,
        salary_min=lo,
        salary_max=hi,
        salary_predicted=predicted,
    )


def test_skill_variants_merge_and_count_once_per_posting():
    counts = dict(
        count_skills(
            {
                "1": ["Postgres", "PostgreSQL", "SQL"],  # same skill twice in one posting
                "2": ["postgre sql", "Node.js"],
                "3": ["nodejs", "MS Excel"],
            }
        )
    )
    assert counts["PostgreSQL"] == ["1", "2"]
    assert counts["Node.js"] == ["2", "3"]
    assert counts["Excel"] == ["3"]


@pytest.mark.parametrize(
    ("amount", "currency", "period"),
    [
        (25, "USD", "hour"),
        (4_000, "USD", "month"),
        (85_000, "USD", "year"),
        (45_000, "INR", "month"),
        (900_000, "INR", "year"),
    ],
)
def test_period_is_guessed_from_size(amount, currency, period):
    assert guess_period(amount, currency) == period


def test_pay_normalisation_handles_mixed_and_missing_pay():
    assert annual_pay(posting(1, lo=20, hi=30), "USD") == 25 * 2080
    assert annual_pay(posting(2, lo=50_000), "INR", stated_period="month") == 600_000
    assert annual_pay(posting(3), "USD") is None
    assert annual_pay(posting(4, lo=90_000, predicted=True), "USD") is None  # Adzuna's estimate


def test_salary_stats_use_one_period_and_report_disclosure():
    postings = [posting(i, lo=v, hi=v) for i, v in enumerate([40, 50, 60, 70, 80])]
    postings += [posting(9), posting(10, lo=99, hi=99, predicted=True)]
    market = analyse_market(postings, {}, currency="USD", period="hour", now=NOW)
    assert market.salary_band.median == 60
    assert (market.salary_band.low, market.salary_band.high) == (50, 70)
    assert market.salary_band.postings_with_pay == 5
    disclosure = next(f for f in market.facts if f.label == "Pay disclosure")
    assert disclosure.value.startswith("71%")


def test_empty_market_does_not_crash():
    market = analyse_market([], {}, currency="INR", now=NOW)
    assert market.salary_band is None
    assert market.outlook_confidence == "Low"


def test_outlook_thresholds():
    assert (
        outlook(market_total=50, fresh_share=0.1, employers=5, senior_share=0.1)[0] == "Favourable"
    )
    assert (
        outlook(market_total=500, fresh_share=0.5, employers=10, senior_share=0)[0] == "Competitive"
    )
    assert (
        outlook(market_total=5000, fresh_share=0.5, employers=40, senior_share=0.6)[0]
        == "Hard to fill"
    )


def test_confidence_follows_posting_counts():
    many = [posting(i, company=f"C{i}") for i in range(40)]
    tags = {
        p.id: PostingTags(id=p.id, relevant=True, skills=["SQL"] if int(p.id) < 12 else [])
        for p in many
    }
    market = analyse_market(many, tags, currency="INR", now=NOW)
    assert market.facts[0].confidence == "High"
    sql = next(f for f in market.facts if f.label == "Skill: SQL")
    assert (sql.postings, sql.confidence) == (12, "Medium")


def test_dedupe_reducer_merges_reposts_across_boards():
    a = posting(1, title="Data Analyst")
    b = posting(2, title="Data  analyst ")  # same job, another board's id and spacing
    c = posting(3, title="Data Engineer")
    merged = merge_postings({}, {"a": a})
    merged = merge_postings(merged, {"b": b, "c": c})
    assert sorted(p.id for p in merged.values()) == ["1", "3"]


def test_title_filter_uses_head_word_and_exclusions():
    plan = SearchPlan(
        titles=["Software Engineer", "Backend Developer"],
        location="",
        country="us",
        max_days_old=30,
        target_postings=100,
        exclude=["civil"],
        rationale="",
    )
    assert looks_relevant("Senior Software Engineering Lead", plan)
    assert looks_relevant("Python Developer", plan)
    assert not looks_relevant("Civil Engineer", plan)
    assert not looks_relevant("Sales Manager", plan)


def test_grounding_check_rejects_invented_numbers():
    facts = {
        "F1": Fact(
            id="F1",
            label="Salary",
            value="median INR 650,000 per year",
            postings=42,
            confidence="High",
        )
    }
    assert (
        insight_problems(
            InsightDraft(text="Median pay is INR 650,000 (42 postings).", fact_ids=["F1"]), facts
        )
        == []
    )
    assert insight_problems(InsightDraft(text="Pay is INR 700,000.", fact_ids=["F1"]), facts)
    assert insight_problems(InsightDraft(text="Pay is high.", fact_ids=["F9"]), facts)


def test_adzuna_retries_rate_limits_then_succeeds(monkeypatch):
    responses = iter(
        [
            httpx.Response(429),
            httpx.Response(503),
            httpx.Response(200, json={"count": 0, "results": []}),
        ]
    )
    client = httpx.Client(transport=httpx.MockTransport(lambda _: next(responses)))
    monkeypatch.setattr(adzuna.time, "sleep", lambda _: None)
    assert adzuna.Adzuna("id", "key", client=client, retries=3).search("in", "analyst") == (0, [])


def test_adzuna_does_not_retry_auth_errors(monkeypatch):
    calls = []
    client = httpx.Client(
        transport=httpx.MockTransport(lambda r: calls.append(r) or httpx.Response(401))
    )
    with pytest.raises(adzuna.AdzunaError) as err:
        adzuna.Adzuna("id", "key", client=client).search("in", "analyst")
    assert not err.value.retryable and len(calls) == 1


def test_malformed_rows_are_dropped():
    assert adzuna._parse({"id": 1, "title": "x"}, "q") is None
