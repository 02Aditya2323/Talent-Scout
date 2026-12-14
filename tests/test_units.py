from datetime import UTC, datetime

import httpx
import pytest

from scout import adzuna, http, jsearch
from scout.http import ApiError, CachedClient
from scout.nodes import insight_problems, looks_relevant
from scout.pay import annual_pay, guess_period, stated_in, with_text_pay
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
    b.location = "Bengaluru, Karnataka, India"  # and the city's other name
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


def mocked(handler) -> CachedClient:
    return CachedClient("Test", client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_client_retries_rate_limits_then_succeeds(monkeypatch):
    responses = iter(
        [
            httpx.Response(429),
            httpx.Response(503),
            httpx.Response(200, json={"count": 0, "results": []}),
        ]
    )
    monkeypatch.setattr(http.time, "sleep", lambda _: None)
    api = adzuna.Adzuna("id", "key", http=mocked(lambda _: next(responses)))
    assert api.search("in", "analyst") == (0, [])


def test_client_does_not_retry_auth_errors():
    calls = []
    api = adzuna.Adzuna("id", "key", http=mocked(lambda r: calls.append(r) or httpx.Response(401)))
    with pytest.raises(ApiError) as err:
        api.search("in", "analyst")
    assert not err.value.retryable and len(calls) == 1


def test_api_keys_never_reach_the_cache_key(tmp_path):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"status": "OK", "data": {"jobs": []}})

    client = CachedClient("Test", httpx.Client(transport=httpx.MockTransport(handler)), tmp_path)
    jsearch.JSearch("secret-key", http=client).search("us", "nurse", "Austin")
    jsearch.JSearch("secret-key", http=client).search("us", "nurse", "Austin")
    assert len(seen) == 1  # second call served from cache
    assert seen[0].headers["x-api-key"] == "secret-key"
    assert "secret-key" not in "".join(f.read_text() + f.name for f in tmp_path.iterdir())


def test_jsearch_rows_carry_their_pay_period():
    raw = {
        "job_id": "abc",
        "job_title": "Nurse",
        "employer_name": "Clinic",
        "job_city": "Austin",
        "job_state": "Texas",
        "job_posted_at_datetime_utc": "2026-12-10T00:00:00.000Z",
        "job_description": "Needs BLS.",
        "job_highlights": {"Qualifications": ["RN license"]},
        "job_min_salary": 40,
        "job_max_salary": 50,
        "job_salary_period": "HOUR",
        "job_employment_types": ["FULLTIME"],
    }
    p = jsearch.parse(raw, "nurse")
    assert (p.id, p.location, p.salary_period) == ("js-abc", "Austin, Texas", "hour")
    assert p.description.startswith("RN license")
    assert annual_pay(p, "USD") == 45 * 2080
    assert jsearch.parse({"job_id": "x"}, "q") is None


def test_malformed_rows_are_dropped():
    assert adzuna.parse({"id": 1, "title": "x"}, "q") is None


@pytest.mark.parametrize(
    ("amount", "text", "found"),
    [
        (120_000, "Pay: $120,000 - $150,000 a year", True),
        (150_000, "Salary $120K-$150K", True),
        (1_200_000, "CTC 12-18 LPA", True),
        (1_800_000, "12 to 18 lakh per annum", True),
        (45, "$45/hr", True),
        (130_000, "Salary $120K-$150K", False),  # a figure the ad never states
        (12_000, "We have 120,000 users", False),
    ],
)
def test_pay_read_from_text_must_appear_in_it(amount, text, found):
    assert stated_in(amount, text) is found


def test_text_pay_fills_only_missing_salaries():
    ad = posting(1)
    ad.description = "Compensation: $95,000 - $120,000 per year."
    assert annual_pay(with_text_pay(ad, 95_000, 120_000), "USD", "year") == 107_500
    assert with_text_pay(ad, 99_000, 120_000).salary_min is None  # invented figure dropped
    stated = posting(2, lo=80_000, hi=90_000)
    assert with_text_pay(stated, 1, 2).salary_min == 80_000


def test_every_key_is_tried_before_a_weaker_model(monkeypatch):
    from scout import llm

    monkeypatch.setenv("GEMINI_API_KEY_1", "k1")
    monkeypatch.setenv("GEMINI_API_KEY_2", "k2")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(llm, "MODELS", ["lite", "flash"])
    assert llm.api_keys() == ["k1", "k2"]
    assert llm.targets() == [("lite", 0), ("lite", 1), ("flash", 0), ("flash", 1)]


def test_unwritable_cache_does_not_break_a_search(tmp_path):
    blocked = tmp_path / "ro"
    blocked.mkdir()
    blocked.chmod(0o500)
    ok = httpx.Response(200, json={"status": "OK", "data": {"jobs": []}})
    client = CachedClient(
        "Test", httpx.Client(transport=httpx.MockTransport(lambda _: ok)), blocked / "c"
    )
    try:
        assert jsearch.JSearch("k", http=client).search("us", "nurse") == []
    finally:
        blocked.chmod(0o700)
