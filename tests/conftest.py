"""Offline fakes: a scripted model and mocked job APIs, so the whole graph runs without keys."""

import re
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from langchain_core.messages import AIMessage

from scout import adzuna, http, jsearch, nodes, tools
from scout.http import CachedClient
from scout.schemas import (
    BatchAnalysis,
    BriefDraft,
    InsightDraft,
    PostingTags,
    RequestAssessment,
    SearchPlan,
)

NOW = datetime.now(UTC)
SKILLS = [["SQL", "Excel", "Power BI"], ["sql", "Python", "Postgres"], ["PostgreSQL", "Tableau"]]


def raw_posting(i: int, title: str = "Data Analyst", salary: float | None = 600_000) -> dict:
    return {
        "id": str(1000 + i),
        "title": title,
        "company": {"display_name": f"Company {i}"},
        "location": {"display_name": "Bangalore, Karnataka"},
        "created": (NOW - timedelta(days=i % 20)).isoformat().replace("+00:00", "Z"),
        "description": "Looking for an analyst with SQL and Excel.",
        "redirect_url": f"https://www.adzuna.in/details/{1000 + i}",
        "salary_min": salary,
        "salary_max": salary * 1.2 if salary else None,
        "salary_is_predicted": "0",
        "contract_time": "full_time",
    }


class FakeAdzuna:
    """Serves `per_query` postings per title; `status` forces an HTTP error."""

    def __init__(self, per_query: int = 60, status: int = 200):
        self.per_query, self.status, self.calls = per_query, status, []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request.url)
        if self.status != 200:
            return httpx.Response(self.status)
        what = request.url.params["title_only"]
        page = int(request.url.path.rsplit("/", 1)[-1])
        offset = (sum(map(ord, what)) % 50) * 1000  # distinct ids per title
        start = (page - 1) * 50
        rows = [
            raw_posting(offset + i, title=what.title())
            for i in range(start, min(start + 50, self.per_query))
        ]
        return httpx.Response(200, json={"count": self.per_query * 10, "results": rows})


@pytest.fixture
def fake_adzuna(monkeypatch):
    def install(**kwargs) -> FakeAdzuna:
        fake = FakeAdzuna(**kwargs)
        transport = httpx.Client(transport=httpx.MockTransport(fake.handler))
        client = adzuna.Adzuna(
            "id", "key", http=CachedClient("Adzuna", client=transport, retries=1)
        )
        monkeypatch.setattr(tools, "adzuna_client", lambda: client)
        monkeypatch.setattr(http.time, "sleep", lambda _: None)
        return fake

    return install


class FakeJSearch:
    """Serves Google Jobs results; `same_as_adzuna` repeats Adzuna's jobs to test dedupe."""

    def __init__(self, per_query: int = 20, same_as_adzuna: bool = False):
        self.per_query, self.same, self.calls = per_query, same_as_adzuna, []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request.url)
        title = request.url.params["query"].split(" jobs")[0]
        offset = (sum(map(ord, title)) % 50) * 1000 if self.same else 900_000
        title = title.title()
        jobs = [
            {
                "job_id": f"g{offset + i}",
                "job_title": title,
                "employer_name": f"Company {offset + i}",
                "job_location": "Bangalore, Karnataka, India",
                "job_posted_at_datetime_utc": NOW.isoformat().replace("+00:00", "Z"),
                "job_description": "Full description naming SQL, Python and Tableau.",
                "job_highlights": {"Qualifications": ["3+ years of SQL"]},
                "job_apply_link": f"https://example.com/{i}",
                "job_min_salary": 50_000,
                "job_max_salary": 70_000,
                "job_salary_period": "MONTH",
                "job_employment_types": ["FULLTIME"],
                "job_is_remote": i % 2 == 0,
            }
            for i in range(self.per_query)
        ]
        return httpx.Response(200, json={"status": "OK", "data": {"jobs": jobs}})


@pytest.fixture
def fake_jsearch(monkeypatch):
    def install(**kwargs) -> FakeJSearch:
        fake = FakeJSearch(**kwargs)
        transport = httpx.Client(transport=httpx.MockTransport(fake.handler))
        client = jsearch.JSearch("key", http=CachedClient("JSearch", client=transport, retries=1))
        monkeypatch.setattr(tools, "jsearch_client", lambda: client)
        return fake

    return install


# ---- Fake model --------------------------------------------------------------------


def clear_assessment(_messages) -> RequestAssessment:
    return RequestAssessment(role="Data Analyst", location="Bangalore", country="in", is_clear=True)


def default_plan(_messages) -> SearchPlan:
    return SearchPlan(
        titles=["Data Analyst", "Business Analyst"],
        location="Bangalore",
        country="in",
        max_days_old=30,
        target_postings=100,
        rationale="Common titles for the role.",
    )


def tag_batch(messages) -> BatchAnalysis:
    ids = re.findall(r"^\[([\w=-]+)\]", messages[-1].content, re.M)
    return BatchAnalysis(
        postings=[
            PostingTags(id=i, relevant=True, seniority="mid", skills=SKILLS[n % 3])
            for n, i in enumerate(ids)
        ]
    )


def grounded_draft(messages) -> BriefDraft:
    facts = re.findall(r"^(F\d+) \[[^\]]+\] ([^:]+): (.+)$", messages[-1].content, re.M)
    return BriefDraft(
        summary="Demand is steady.",
        insights=[InsightDraft(text=value, fact_ids=[fid]) for fid, _, value in facts[:4]],
        job_title="Data Analyst",
        lead_skills=["sql", "Excel", "Kubernetes"],
        outlook_reason="Many employers are hiring.",
    )


class FakeModel:
    def __init__(self, responders: dict):
        self.responders = responders
        self.seen: dict[type, int] = {}
        self.tools = ["search_adzuna"]  # which tools the fake "chooses" per title

    def structured(self, schema):
        model = self

        class Runnable:
            def invoke(self, messages):
                model.seen[schema] = model.seen.get(schema, 0) + 1
                return model.responders[schema](messages)

        return Runnable()

    def with_tools(self, _tools):
        model = self

        class Runnable:
            def invoke(self, messages):
                block = re.findall(r'"titles": \[(.*?)\]', messages[0].content, re.S)[0]
                titles = re.findall(r'"([^"]+)"', block)
                calls = [
                    {"name": name, "id": f"{name}-{t}", "args": {"title": t, "max_ads": 100}}
                    for t in titles
                    for name in model.tools
                ]
                return AIMessage(content="", tool_calls=calls)

        return Runnable()


@pytest.fixture
def fake_model(monkeypatch):
    def install(overrides: dict | None = None) -> FakeModel:
        responders = {
            RequestAssessment: clear_assessment,
            SearchPlan: default_plan,
            BatchAnalysis: tag_batch,
            BriefDraft: grounded_draft,
            **(overrides or {}),
        }
        fake = FakeModel(responders)
        monkeypatch.setattr(nodes, "structured", fake.structured)
        monkeypatch.setattr(nodes, "with_tools", fake.with_tools)
        monkeypatch.setattr(nodes, "fx_rate", lambda base, target: (0.012, "2026-12-11"))
        return fake

    return install
