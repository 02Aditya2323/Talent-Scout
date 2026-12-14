"""Graph nodes and routing functions, in the order the graph runs them."""

import json
import re
from datetime import UTC, datetime
from itertools import zip_longest

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.runtime import Runtime
from langgraph.types import Send, interrupt

from . import prompts
from .adzuna import CURRENCY
from .llm import describe as model_names
from .llm import structured, with_tools
from .pay import fx_rate
from .report import render_markdown
from .schemas import (
    BatchAnalysis,
    BriefDraft,
    Clarification,
    HiringOutlook,
    Insight,
    InsightDraft,
    MarketBrief,
    Posting,
    Question,
    Recommendations,
    RequestAssessment,
    RunNotes,
    SearchPlan,
)
from .skills import key as skill_key
from .state import BatchInput, ScoutContext, ScoutState, fingerprint, merge_postings
from .stats import HIGH, Market, analyse_market, lowest
from .tools import TOOLS

MAX_CLARIFY_ROUNDS = 2  # then proceed on stated assumptions
MAX_FETCH_ATTEMPTS = 3  # the first search plus two broadenings
ENOUGH_POSTINGS = HIGH  # the same bar a finding needs for High confidence
MAX_TOOL_CALLS = 6  # per attempt; keeps a run inside both APIs' per-minute limits
MAX_ANALYSED = 400
BATCH_SIZE = 25  # full ads run ~2,500 characters; smaller batches answer well inside timeouts
MAX_DRAFTS = 2
PREFS = "prefs"
SOURCE_NAMES = {"adzuna": "Adzuna", "jsearch": "Google Jobs"}


def dump(model) -> str:
    return json.dumps(model.model_dump(mode="json"), indent=2)


# ---- Intake and clarification ------------------------------------------------------


def intake(state: ScoutState, runtime: Runtime[ScoutContext]) -> dict:
    """Load this user's saved preferences from the long-term Store."""
    item = runtime.store.get((PREFS, runtime.context.user_id), "default") if runtime.store else None
    return {"prefs": item.value if item else {}, "clarify_rounds": 0, "attempt": 0, "drafts": 0}


def assess(state: ScoutState) -> dict:
    """Parse the request and decide whether it is clear enough to search."""
    rounds = state.get("clarify_rounds", 0)
    messages = [
        SystemMessage(prompts.ASSESS.format(prefs=json.dumps(state.get("prefs") or {}))),
        HumanMessage(state["request"]),
    ]
    for qa in state.get("clarifications", []):
        messages += [AIMessage(qa.question), HumanMessage(qa.answer)]
    out_of_questions = rounds >= MAX_CLARIFY_ROUNDS
    if out_of_questions:
        messages.append(HumanMessage("Do not ask anything more. Decide now and list assumptions."))

    a: RequestAssessment = structured(RequestAssessment).invoke(messages)
    a.country = a.country.strip().lower()
    a.questions = a.questions[:3]

    if a.country not in CURRENCY:
        if out_of_questions:
            fallback = state.get("prefs", {}).get("country", "us")
            a.assumptions.append(
                f"'{a.location}' is not covered by Adzuna; searched {fallback.upper()}"
            )
            a.country, a.location = fallback, ""
        else:
            a.is_clear = False
            a.questions = [
                Question(
                    text="I can only search job ads in some countries. Which one should I use?",
                    options=["India", "United States", "United Kingdom"],
                )
            ]
    if out_of_questions or (not a.is_clear and not a.questions):
        a.is_clear = True  # nothing left to ask: proceed and say what was assumed

    return {"assessment": a, "notes": a.assumptions if a.is_clear else []}


def route_after_assess(state: ScoutState) -> str:
    return "plan" if state["assessment"].is_clear else "clarify"


def clarify(state: ScoutState) -> dict:
    """Pause the run and wait for answers. Resumes via Command(resume=answers)."""
    questions = state["assessment"].questions
    reply = interrupt({"kind": "clarify", "questions": [q.model_dump() for q in questions]})
    answers = reply if isinstance(reply, list) else [reply]
    pairs = [
        Clarification(question=q.text, answer=str(a or "").strip() or "(no answer)")
        for q, a in zip_longest(questions, answers[: len(questions)])
    ]
    return {"clarifications": pairs, "clarify_rounds": state.get("clarify_rounds", 0) + 1}


# ---- Planning ----------------------------------------------------------------------


def tidy_plan(plan: SearchPlan, role: str) -> SearchPlan:
    """Clamp a model-written or user-edited plan to values the search can use."""
    titles = list(dict.fromkeys(t.strip() for t in plan.titles if t.strip()))[:5] or [role]
    return plan.model_copy(
        update={
            "titles": titles,
            "country": plan.country.lower() if plan.country.lower() in CURRENCY else "us",
            "max_days_old": max(7, min(plan.max_days_old, 90)),
            "target_postings": max(30, min(plan.target_postings, 300)),
            "exclude": [w.strip().lower() for w in plan.exclude if w.strip()],
        }
    )


def plan(state: ScoutState) -> dict:
    a = state["assessment"]
    draft = structured(SearchPlan).invoke([SystemMessage(prompts.PLAN), HumanMessage(dump(a))])
    draft.country = a.country
    return {"plan": tidy_plan(draft, a.role)}


def review_plan(state: ScoutState, runtime: Runtime[ScoutContext]) -> dict:
    """Second pause: the user approves the plan or edits any of its fields."""
    if not runtime.context.review_plan:
        return {}
    current = state["plan"]
    reply = interrupt({"kind": "review_plan", "plan": current.model_dump()})
    edits = reply.get("plan") if isinstance(reply, dict) else None
    if not edits:
        return {}
    try:
        edited = tidy_plan(
            SearchPlan.model_validate({**current.model_dump(), **edits}), current.titles[0]
        )
    except ValueError as exc:
        return {"notes": [f"Plan edit ignored, it was not valid: {exc.errors()[0]['msg']}"]}
    changed = [f for f in edits if getattr(edited, f, None) != getattr(current, f, None)]
    note = f"User edited the search plan ({', '.join(changed)})" if changed else None
    return {"plan": edited, "notes": [note] if note else []}


# ---- Fetching ----------------------------------------------------------------------


def fetch(state: ScoutState) -> dict:
    """Let the model decide which searches to run; the ToolNode then runs them."""
    p = state["plan"]
    attempt = state.get("attempt", 0) + 1
    prompt = prompts.FETCH.format(
        target=p.target_postings,
        max_calls=MAX_TOOL_CALLS,
        plan=dump(p),
        history="\n".join(state.get("searches", [])) or "none",
    )
    notes = []
    try:
        reply = with_tools(TOOLS).invoke(
            [SystemMessage(prompt), HumanMessage("Run the searches now.")]
        )
        calls = reply.tool_calls
    except Exception as exc:  # the run can still search without the model
        calls = []
        notes.append(
            f"Tool-calling model failed ({exc.__class__.__name__}); used one search per title"
        )
    if not calls:  # one count from Adzuna, detail from Google Jobs for each title
        calls = [{"name": "search_adzuna", "args": {"title": p.titles[0]}}]
        calls += [{"name": "search_google_jobs", "args": {"title": t}} for t in p.titles]
        for i, call in enumerate(calls):
            call["id"] = f"default-{attempt}-{i}"
    for call in calls[:MAX_TOOL_CALLS]:
        call["args"].setdefault("location", p.location)
        call["args"].setdefault("max_days_old", p.max_days_old)
        call["args"]["country"] = p.country
    message = AIMessage(content="", tool_calls=calls[:MAX_TOOL_CALLS])
    return {"messages": [message], "attempt": attempt, "notes": notes}


def looks_relevant(title: str, p: SearchPlan) -> bool:
    """Cheap title filter before the LLM's stricter relevance check."""
    t = title.lower()
    if any(re.search(rf"\b{re.escape(word)}", t) for word in p.exclude):
        return False
    heads = {variant.lower().split()[-1] for variant in p.titles}
    return any(re.search(rf"\b{re.escape(head)}", t) for head in heads)


def collect(state: ScoutState) -> dict:
    """Read the tool results, dedupe, and pick the postings worth tagging."""
    results: list[ToolMessage] = []
    for message in reversed(state["messages"]):
        if isinstance(message, AIMessage):
            break
        if isinstance(message, ToolMessage):
            results.append(message)

    new: dict[str, Posting] = {}
    sources: set[str] = set()
    fetched, total, fatal = 0, state.get("market_total", 0), bool(results)
    for message in results:
        artifact = message.artifact or {}
        postings = artifact.get("postings", [])
        fetched += len(postings)
        sources |= {SOURCE_NAMES[p.source] for p in postings}
        new.update({fingerprint(p): p for p in postings})
        total = max(total, artifact.get("total", 0))
        fatal = fatal and artifact.get("fatal", message.status == "error")

    p = state["plan"]
    pool = merge_postings(state.get("postings", {}), new)
    ordered = sorted(pool.values(), key=lambda x: x.created, reverse=True)
    earlier = set(state.get("candidates", []))
    candidates = [x.id for x in ordered if x.id in earlier or looks_relevant(x.title, p)]

    notes = []
    if fatal and not pool:
        notes.append("The jobs API refused every search (check the API keys); no postings found")
    if len(candidates) > MAX_ANALYSED:
        notes.append(f"Analysed the newest {MAX_ANALYSED} of {len(candidates)} matching postings")
        candidates = candidates[:MAX_ANALYSED]

    return {
        "postings": new,
        "fetched": fetched,
        "market_total": total,
        "searches": [m.content for m in results],
        "sources": sorted(sources | set(state.get("sources", []))),
        "candidates": candidates,
        "fetch_failed": fatal and not pool,
        "notes": notes,
    }


def route_after_collect(state: ScoutState) -> str | list[Send]:
    """Fan out tagging, in parallel batches, for candidates not tagged on an earlier try."""
    tagged = state.get("tags", {})
    by_id = {p.id: p for p in state["postings"].values()}
    batch = [by_id[i] for i in state["candidates"] if i not in tagged]
    if not batch:
        return "tally"
    a, p = state["assessment"], state["plan"]
    return [
        Send(
            "analyse_batch",
            {
                "batch_id": i // BATCH_SIZE + 1,
                "role": a.role,
                "titles": p.titles,
                "postings": batch[i : i + BATCH_SIZE],
            },
        )
        for i in range(0, len(batch), BATCH_SIZE)
    ]


def relevant_ids(state: ScoutState) -> list[str]:
    """Candidates the model confirmed. Untagged ones (a failed batch) are given the benefit."""
    tags = state.get("tags", {})
    return [i for i in state.get("candidates", []) if i not in tags or tags[i].relevant]


def tally(state: ScoutState) -> dict:
    """Join point after tagging: record why the search stops, if it stops short."""
    found, attempt = len(relevant_ids(state)), state["attempt"]
    if found < ENOUGH_POSTINGS and attempt >= MAX_FETCH_ATTEMPTS:
        return {
            "notes": [
                f"Only {found} relevant postings after {attempt - 1} broadened searches; "
                "findings rest on thin evidence"
            ]
        }
    return {}


def route_after_tally(state: ScoutState) -> str:
    """Enough relevant postings? If not, broaden and fetch again, at most twice."""
    enough = len(relevant_ids(state)) >= ENOUGH_POSTINGS
    if enough or state["fetch_failed"] or state["attempt"] >= MAX_FETCH_ATTEMPTS:
        return "measure"
    return "broaden"


def broaden(state: ScoutState) -> dict:
    current = state["plan"]
    prompt = prompts.BROADEN.format(
        found=len(relevant_ids(state)),
        needed=ENOUGH_POSTINGS,
        plan=dump(current),
        history="\n".join(state["searches"]),
    )
    try:
        wider = structured(SearchPlan).invoke(
            [SystemMessage(prompt), HumanMessage("Broaden the plan.")]
        )
        wider.country = current.country
        wider = tidy_plan(wider, current.titles[0])
    except Exception:
        wider = current

    # Make sure each retry actually searches something new.
    wider.max_days_old = max(wider.max_days_old, current.max_days_old)
    if wider.titles == current.titles and wider.location == current.location:
        if current.max_days_old < 90:
            wider.max_days_old = min(90, current.max_days_old * 2)
            wider.rationale = "Doubled the date window."
        else:
            wider.location = ""
            wider.rationale = "Searched the whole country."
    return {
        "plan": wider,
        "notes": [f"Broadened the search (retry {state['attempt']}): {wider.rationale}"],
    }


# ---- Analysis ----------------------------------------------------------------------


def analyse_batch(batch: BatchInput) -> dict:
    """One parallel branch: tag up to BATCH_SIZE postings for relevance, level and skills."""
    postings = batch["postings"]
    text = "\n\n".join(
        f"[{p.id}] {p.title} | {p.company or 'unknown employer'} | {p.location}\n{p.description}"
        for p in postings
    )
    system = prompts.ANALYSE.format(role=batch["role"], titles=", ".join(batch["titles"]))
    try:
        result: BatchAnalysis = structured(BatchAnalysis).invoke(
            [SystemMessage(system), HumanMessage(text)]
        )
    except Exception as exc:
        return {
            "notes": [
                f"Batch {batch['batch_id']} could not be analysed ({exc.__class__.__name__}); "
                "its postings count toward demand and pay but not skills"
            ]
        }
    ids = {p.id for p in postings}
    tags = {t.id: t for t in result.postings if t.id in ids}  # drop any invented ids
    notes = []
    if missing := len(ids - tags.keys()):
        notes.append(
            f"Batch {batch['batch_id']}: model skipped {missing} postings; kept them untagged"
        )
    return {"tags": tags, "notes": notes}


def measure(state: ScoutState) -> dict:
    """Compute every number in the brief from the relevant postings."""
    a, p = state["assessment"], state["plan"]
    prefs = state.get("prefs") or {}
    tags = state.get("tags", {})
    by_id = {x.id: x for x in state.get("postings", {}).values()}
    relevant = [by_id[i] for i in relevant_ids(state)]

    currency = CURRENCY[p.country]
    wanted = (a.currency or prefs.get("currency") or currency).upper()
    period = a.pay_period or prefs.get("pay_period") or "year"
    notes, fx = [], 1.0
    if wanted != currency:
        if rate := fx_rate(currency, wanted):
            fx = rate[0]
            notes.append(
                f"Pay converted from {currency} to {wanted} at the ECB rate of {rate[1]} ({fx:g})"
            )
        else:
            notes.append(
                f"Could not fetch an exchange rate; pay is shown in {currency}, not {wanted}"
            )
            wanted = currency

    market = analyse_market(
        relevant,
        tags,
        currency=currency,
        display_currency=wanted,
        fx=fx,
        period=period,
        window_days=p.max_days_old,
        market_total=state.get("market_total", 0),
    )
    return {"market": market, "notes": notes}


# ---- Writing and grounding ---------------------------------------------------------

NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def numbers(text: str) -> set[float]:
    return {float(n.replace(",", "")) for n in NUMBER.findall(text)}


def ungrounded(text: str, allowed: set[float]) -> list[float]:
    """Numbers in text that no cited fact contains. Small counts such as '3 skills' pass."""
    return [n for n in numbers(text) if n not in allowed and not (n < 10 and n.is_integer())]


def write_brief(state: ScoutState) -> dict:
    market: Market = state["market"]
    a = state["assessment"]
    caveats = "\n".join(f"Caveat: {n}" for n in state.get("notes", []))
    facts = "\n".join(
        f"{f.id} [{f.confidence}, {f.postings} postings] {f.label}: {f.value}" for f in market.facts
    )
    context = (
        f"FACTS\n{facts}\n\nSearched titles: {state['plan'].titles}\n"
        f"Most common posted titles: {market.titles}\nTop skills: {market.skills}\n"
        f"Outlook {market.outlook}, signals: {market.outlook_signals}"
    )
    if feedback := state.get("feedback"):
        context += "\n\nYour last draft broke the rules. Fix these:\n" + "\n".join(feedback)
    try:
        draft = structured(BriefDraft).invoke(
            [
                SystemMessage(
                    prompts.WRITE.format(
                        role=a.role,
                        location=a.location or a.country.upper(),
                        outlook=market.outlook,
                        caveats=caveats,
                    )
                ),
                HumanMessage(context),
            ]
        )
    except Exception as exc:
        draft = facts_only_draft(market, a.role)
        return {
            "draft": draft,
            "drafts": MAX_DRAFTS,
            "notes": [f"Writer failed ({exc.__class__.__name__}); brief lists facts directly"],
        }
    return {"draft": draft, "drafts": state.get("drafts", 0) + 1}


def facts_only_draft(market: Market, role: str) -> BriefDraft:
    """Last resort when both models fail: the facts themselves, unedited."""
    return BriefDraft(
        summary=market.facts[0].value + ".",
        insights=[
            InsightDraft(text=f"{f.label}: {f.value}.", fact_ids=[f.id]) for f in market.facts[1:7]
        ],
        job_title=market.titles[0] if market.titles else role,
        lead_skills=market.skills[:5],
        outlook_reason="; ".join(market.outlook_signals),
    )


def check_brief(state: ScoutState) -> dict:
    """Grounding check: every number in the draft must come from a fact it cites."""
    draft, market = state["draft"], state["market"]
    facts = {f.id: f for f in market.facts}
    every_number = set().union(*(numbers(f.value) | {f.postings} for f in market.facts))
    problems = []
    if bad := ungrounded(draft.summary, every_number):
        problems.append(f"Summary uses numbers not in any fact: {bad}")
    for insight in draft.insights:
        problems += insight_problems(insight, facts)
    retry = problems and state["drafts"] < MAX_DRAFTS
    return {"feedback": problems if retry else []}


def insight_problems(insight: InsightDraft, facts: dict) -> list[str]:
    cited = [facts[i] for i in insight.fact_ids if i in facts]
    if not cited:
        return [f"Insight cites no valid fact id: {insight.text[:60]!r}"]
    allowed = set().union(*(numbers(f.value) | {f.postings} for f in cited))
    if bad := ungrounded(insight.text, allowed):
        return [f"Insight uses numbers not in its facts {insight.fact_ids}: {bad}"]
    return []


def route_after_check(state: ScoutState) -> str:
    return "write_brief" if state["feedback"] else "finish"


def finish(state: ScoutState, runtime: Runtime[ScoutContext]) -> dict:
    """Assemble the brief from the draft and the computed facts, then save preferences."""
    draft, market, a = state["draft"], state["market"], state["assessment"]
    facts = {f.id: f for f in market.facts}
    notes = list(state.get("notes", []))

    insights = []
    for d in draft.insights:
        if insight_problems(d, facts):
            notes.append(f"Dropped an insight that failed the grounding check: {d.text[:80]!r}")
            continue
        cited = [facts[i] for i in d.fact_ids if i in facts]
        backing = set().union(*(f.posting_ids for f in cited))
        insights.append(
            Insight(
                text=d.text,
                confidence=lowest([f.confidence for f in cited]),
                postings=len(backing),
                evidence=[f.id for f in cited],
            )
        )

    known = {skill_key(s): s for s in market.skills}
    lead = [known[skill_key(s)] for s in draft.lead_skills if skill_key(s) in known]
    relevant = market.facts[0].postings
    brief = MarketBrief(
        role=a.role,
        location=a.location or f"All of {a.country.upper()}",
        generated_at=datetime.now(UTC),
        summary=draft.summary,
        insights=insights,
        recommendations=Recommendations(
            job_title=draft.job_title,
            salary_band=market.salary_band,
            lead_skills=list(dict.fromkeys(lead)) or market.skills[:5],
        ),
        outlook=HiringOutlook(
            rating=market.outlook,
            reason=draft.outlook_reason,
            signals=market.outlook_signals,
            confidence=market.outlook_confidence,
        ),
        run_notes=RunNotes(
            questions=state.get("clarifications", []),
            postings_fetched=state.get("fetched", 0),
            postings_unique=len(state.get("postings", {})),
            postings_analysed=len(state.get("candidates", [])),
            postings_relevant=relevant,
            market_total=state.get("market_total", 0),
            sources=state.get("sources", []),
            searches=state.get("searches", []),
            retries=max(state.get("attempt", 1) - 1, 0),
            assumptions=list(dict.fromkeys(notes)),
            model=model_names(),
        ),
        facts=market.facts,
    )

    if runtime.store:
        namespace = (PREFS, runtime.context.user_id)
        saved = dict(state.get("prefs") or {})
        saved["country"] = a.country
        if a.currency:
            saved["currency"] = a.currency.upper()
        if a.pay_period:
            saved["pay_period"] = a.pay_period
        runtime.store.put(namespace, "default", saved)

    return {"brief": brief, "markdown": render_markdown(brief)}
