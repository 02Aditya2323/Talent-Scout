"""Offline fakes: a scripted model and a mocked Adzuna, so the whole graph runs without keys."""

import re
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from langchain_core.messages import AIMessage

from scout import adzuna, nodes, tools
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
        what = request.url.params["what"]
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
        client = adzuna.Adzuna(
            "id", "key", client=httpx.Client(transport=httpx.MockTransport(fake.handler)), retries=1
        )
        monkeypatch.setattr(tools, "client", lambda: client)
        monkeypatch.setattr(adzuna.time, "sleep", lambda _: None)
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
    ids = re.findall(r"^\[(\w+)\]", messages[-1].content, re.M)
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

    def structured(self, schema):
        model = self

        class Runnable:
            def invoke(self, messages):
                model.seen[schema] = model.seen.get(schema, 0) + 1
                return model.responders[schema](messages)

        return Runnable()

    def with_tools(self, _tools):
        class Runnable:
            def invoke(self, messages):
                titles = re.findall(r'"titles": \[(.*?)\]', messages[0].content, re.S)[0]
                calls = [
                    {"name": "search_jobs", "id": f"c{i}", "args": {"title": t, "pages": 2}}
                    for i, t in enumerate(re.findall(r'"([^"]+)"', titles))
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
