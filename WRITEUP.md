# Talent Market Scout: write-up

Aditya · [Repository README](README.md) · [Sample runs](samples/)

## Architecture

The agent is one LangGraph `StateGraph` over a typed `ScoutState`. I split the work by who
should do it. The model does what needs judgement: reading the request, planning the
search, choosing which job API to call, tagging postings and writing prose. Python does
everything with a right answer: deduplication, pay normalisation, medians, shares,
confidence and the outlook score.

![Agent graph](docs/graph.png)

**State.** Inputs (`request`, `prefs`), model decisions (`assessment`, `plan`, `tags`,
`draft`) and computed results (`market`, `brief`) are separate fields, so each step can be
inspected on its own. Reducers make the loops safe: `postings` dedupes by title, employer
and city, so a retry or the second API never counts a job twice; `tags` merges the
parallel batches; `clarifications`, `searches` and `notes` append, so the run notes are
built as the run goes.

**Routing.** Three conditional edges carry the decisions: clarify or plan, broaden or
measure, rewrite or finish. A fourth fans postings out to `analyse_batch` with `Send`, 25
per branch, joined at `tally`. The "enough postings" check counts postings the model
confirmed as the role, not raw hits. In my first version it ran before tagging, and one
run stopped with 43 hits of which only 18 were relevant; moving it after tagging fixed it.

**Why two job APIs.** No single source covers everything a brief needs. Adzuna reports
how many ads match, which sizes the market, but cuts each ad to about 500 characters.
JSearch (Google for Jobs) has no total count, but returns the full ad from LinkedIn,
Indeed, Glassdoor and career sites, which is where skills and stated pay live. With
Adzuna alone, skills appeared in 2 of 31 postings; with both, SQL showed in 29% of 82
Bangalore postings. Both are LangChain `@tool`s bound to the model, whose descriptions say
what each is good for, so the model picks per run. If one fails, the other carries the
run. Postings travel as the tool artifact, so they never pass through the model.

**Grounded output.** `measure` turns postings into numbered `Fact`s, each holding its
posting IDs and a confidence tag (High 30+, Medium 10–29, Low under 10). The writer must
cite fact IDs, and `check_brief` rejects any number not in the cited facts, sending the
draft back once and then dropping what still fails. Pay read from ad text is kept only if
the figure is written in that ad. Every model output is a Pydantic model; malformed
replies are retried, then a fallback model takes over.

## Human-in-the-loop

Both pauses are `interrupt()` calls inside nodes, with `MemorySaver` holding the thread.

1. **Clarify.** When `assess` finds the request ambiguous ("Engineer", "Texas"), the graph
   pauses with 1–3 questions and suggested answers. The UI resumes it with
   `Command(resume=answers)` on the same thread; the node re-runs, `interrupt()` returns
   the answers, and they go into state before looping back to `assess`. A vague answer
   gets one more round, then the graph proceeds on recorded assumptions, so it cannot be
   stalled.
2. **Review plan.** Before any API call, the user approves or edits the search plan.
   Edits are validated and clamped exactly like model output.

Nothing before an `interrupt()` has side effects, since nodes re-run on resume. A LangGraph
`Store` keeps each user's currency, pay period and country across runs.

## Failure modes

- **Missing pay.** Only 4% of Bangalore postings stated a salary, so that brief gives no
  band. That is correct, but less useful to a client.
- **Demand without supply.** The outlook scores ad volume, freshness, employer count and
  seniority. It cannot see how many candidates exist, so a niche role can look
  "Favourable" when talent is actually scarce.
- **Model wording.** Numbers are checked, but phrasing is not. One draft wrote "63 ads out
  of 92", mixing Adzuna's count with the combined total; both numbers were real.
- **Relevance and skills.** The model's relevance tag can be wrong on borderline titles,
  and it sometimes returns generic skills such as "data analysis".
- **Pay period guessing.** With no stated period, the size of the figure decides; a
  ₹1.2L monthly salary can read as a low annual one.
- **Small integers pass the check.** Numbers under 10 are allowed so "top 3 skills"
  passes, which means a wrong "5 employers" would too.
- **Exact dedupe.** The same job reworded on two boards counts twice.
- **In-memory runs.** A paused run does not survive a server restart.

## What's next

- **Supply signal.** Add candidate or profile counts so the outlook compares demand with
  supply.
- **Pay context.** Benchmark the band against the wider country or nearby cities, so it
  reads as above or below market.
- **Ad advice for CSMs.** Turn facts into concrete job-ad guidance, e.g. "show the salary:
  only 4% of competitors do".
- **Trend view.** Re-run saved searches weekly and chart demand and pay over time.
- **Evaluation set.** Twenty requests with hand-checked briefs, to tune prompts and
  thresholds on data, plus a phrasing check for mixed-up figures.
- **Production.** SQLite or Postgres checkpointer, LangSmith tracing, fuzzy dedupe on
  description similarity.
