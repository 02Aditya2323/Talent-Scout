"""End-to-end runs of the real graph with a scripted model and a mocked Adzuna."""

from langgraph.store.memory import InMemoryStore

from scout.schemas import BriefDraft, InsightDraft, Question, RequestAssessment
from scout.session import Scout
from scout.state import ScoutContext


def run_to_end(scout: Scout, request: str, answers=(), context=None, thread="t1"):
    """Drive a run, answering each pause in turn. Returns (pauses, final event)."""
    context = context or ScoutContext()
    pauses, events = [], scout.run(thread, request=request, context=context)
    answers = list(answers)
    while True:
        last = list(events)[-1]
        if last["type"] != "interrupt":
            return pauses, last
        pauses.append(last["value"])
        reply = answers.pop(0) if last["value"]["kind"] == "clarify" else {"action": "approve"}
        events = scout.run(thread, resume=reply, context=context)


def test_clear_request_skips_clarify_and_pauses_for_plan(fake_model, fake_adzuna, fake_jsearch):
    fake_model()
    fake_adzuna(per_query=60)
    fake_jsearch()
    pauses, done = run_to_end(Scout(store=InMemoryStore()), "Data Analyst, Bangalore")

    assert [p["kind"] for p in pauses] == ["review_plan"]
    assert done["type"] == "done"
    brief = done["brief"]
    assert brief["run_notes"]["questions"] == []
    assert brief["run_notes"]["retries"] == 0
    assert brief["recommendations"]["salary_band"]["currency"] == "INR"
    assert brief["recommendations"]["lead_skills"] == ["SQL", "Excel"]  # unknown skill dropped
    assert all(i["postings"] > 0 for i in brief["insights"])
    assert brief["outlook"]["rating"] in ("Favourable", "Competitive", "Hard to fill")


def test_ambiguous_request_pauses_and_resumes_with_answers(fake_model, fake_adzuna):
    def assess(messages):
        if len(messages) == 2:  # no answers yet
            return RequestAssessment(
                role="Engineer",
                location="Texas",
                country="us",
                is_clear=False,
                questions=[Question(text="Which kind of engineer?", options=["Software", "Civil"])],
            )
        assert messages[-1].content == "Software"
        return RequestAssessment(
            role="Software Engineer", location="Texas", country="us", is_clear=True
        )

    fake_model({RequestAssessment: assess})
    fake_adzuna(per_query=60)
    pauses, done = run_to_end(
        Scout(store=InMemoryStore()), "Engineer, Texas", answers=[["Software"]]
    )

    assert [p["kind"] for p in pauses] == ["clarify", "review_plan"]
    assert done["brief"]["run_notes"]["questions"] == [
        {"question": "Which kind of engineer?", "answer": "Software"}
    ]
    assert done["brief"]["recommendations"]["salary_band"]["currency"] == "USD"


def test_vague_answers_stop_after_two_rounds(fake_model, fake_adzuna):
    def assess(messages):
        forced = "Do not ask anything more" in messages[-1].content
        return RequestAssessment(
            role="Engineer",
            location="Texas",
            country="us",
            is_clear=False,
            questions=[] if forced else [Question(text="Which kind?")],
            assumptions=["Read 'Engineer' as software engineer"] if forced else [],
        )

    fake_model({RequestAssessment: assess})
    fake_adzuna(per_query=60)
    pauses, done = run_to_end(
        Scout(store=InMemoryStore()), "Engineer, Texas", answers=[[""], ["idk"]]
    )

    assert [p["kind"] for p in pauses] == ["clarify", "clarify", "review_plan"]
    assert "Read 'Engineer' as software engineer" in done["brief"]["run_notes"]["assumptions"]


def test_few_postings_broadens_twice_then_continues(fake_model, fake_adzuna):
    fake_model()
    adzuna = fake_adzuna(per_query=4)
    _, done = run_to_end(Scout(store=InMemoryStore()), "Data Analyst, Bangalore")

    notes = done["brief"]["run_notes"]
    assert notes["retries"] == 2
    assert any("thin evidence" in a for a in notes["assumptions"])
    assert len(adzuna.calls) >= 6  # three attempts of two titles each
    assert {i["confidence"] for i in done["brief"]["insights"]} == {"Low"}


def test_api_failure_still_returns_a_brief(fake_model, fake_adzuna):
    fake_model()
    fake_adzuna(status=401)
    _, done = run_to_end(Scout(store=InMemoryStore()), "Data Analyst, Bangalore")

    notes = done["brief"]["run_notes"]
    assert notes["retries"] == 0  # a bad key is not worth broadening for
    assert any("refused every search" in a for a in notes["assumptions"])
    assert done["brief"]["recommendations"]["salary_band"] is None


def test_ungrounded_number_triggers_one_rewrite(fake_model, fake_adzuna):
    from tests.conftest import grounded_draft

    def writer(messages):
        draft = grounded_draft(messages)
        if "broke the rules" not in messages[-1].content:
            draft.insights.append(InsightDraft(text="Pay rose 37% this year.", fact_ids=["F1"]))
        return draft

    fake = fake_model({BriefDraft: writer})
    fake_adzuna(per_query=60)
    _, done = run_to_end(Scout(store=InMemoryStore()), "Data Analyst, Bangalore")

    assert fake.seen[BriefDraft] == 2
    assert not any("37%" in i["text"] for i in done["brief"]["insights"])


def test_preferences_persist_across_runs(fake_model, fake_adzuna):
    def assess(messages):
        prefs_seen.append(messages[0].content)
        currency = "USD" if "in USD" in messages[1].content else None
        return RequestAssessment(
            role="Data Analyst",
            location="Bangalore",
            country="in",
            currency=currency,
            is_clear=True,
        )

    prefs_seen: list[str] = []
    fake_model({RequestAssessment: assess})
    fake_adzuna(per_query=60)
    scout = Scout(store=InMemoryStore())
    ctx = ScoutContext(user_id="aditya", review_plan=False)
    run_to_end(scout, "Data Analyst, Bangalore, in USD", context=ctx, thread="a")
    run_to_end(scout, "Data Analyst, Bangalore", context=ctx, thread="b")

    assert '"currency": "USD"' in prefs_seen[1]


def test_both_sources_merge_and_duplicates_count_once(fake_model, fake_adzuna, fake_jsearch):
    model = fake_model()
    model.tools = ["search_adzuna", "search_google_jobs"]
    fake_adzuna(per_query=40)
    fake_jsearch(per_query=20, same_as_adzuna=True)  # the same 20 jobs, seen on Google
    _, done = run_to_end(Scout(store=InMemoryStore()), "Data Analyst, Bangalore")

    notes = done["brief"]["run_notes"]
    assert notes["sources"] == ["Adzuna", "Google Jobs"]
    assert notes["postings_fetched"] == 2 * (40 + 20)
    assert notes["postings_unique"] == 2 * 40


def test_one_source_failing_does_not_stop_the_run(fake_model, fake_adzuna, fake_jsearch):
    model = fake_model()
    model.tools = ["search_adzuna", "search_google_jobs"]
    fake_adzuna(status=403)  # e.g. trial calls used up
    fake_jsearch(per_query=20)
    _, done = run_to_end(Scout(store=InMemoryStore()), "Data Analyst, Bangalore")

    notes = done["brief"]["run_notes"]
    assert notes["sources"] == ["Google Jobs"]
    assert any("failed (Adzuna returned HTTP 403)" in s for s in notes["searches"])
    band = done["brief"]["recommendations"]["salary_band"]
    assert band["median"] == 60_000 * 12  # monthly pay from Google Jobs, shown per year
