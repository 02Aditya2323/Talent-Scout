# Talent Market Scout: write-up

## Architecture

The agent is one LangGraph `StateGraph` of 15 nodes over a typed `ScoutState`. I split the
work by who should do it. The model does what needs judgement: reading the request,
planning searches, choosing which job API to call, tagging postings, and writing prose.
Python does everything that has a right answer: deduplication, pay normalisation,
medians, shares, confidence, and the outlook score.

That split shapes the state. Raw inputs (`request`, `prefs`), model decisions
(`assessment`, `plan`, `tags`, `draft`) and computed results (`market`, `brief`) are
separate fields, so any step can be inspected or replayed on its own. Accumulating fields
use reducers: `postings` dedupes by a title-employer-city fingerprint, so the broaden loop
and the two job sources never double count; `tags` merges the parallel batches;
`clarifications`, `searches` and `notes` append, so the run notes come from state rather
than being rebuilt at the end.

There are two job tools, Adzuna (market size, short snippets) and JSearch / Google for Jobs
(full descriptions). Their docstrings say what each is good for and the model picks per
run. If one fails, the other carries the run. On the first live runs, Adzuna alone gave
skills for 2 of 31 postings; with both, SQL showed up in 29% of 82 Bangalore postings.

The "enough postings?" decision sits after tagging, at a `tally` join node. It counts
postings the model confirmed as the requested role, not raw search hits. In the first
version it ran before tagging, and one run stopped searching with 43 hits of which only 18
were relevant. Moving it fixed that, and a retry only tags the new postings.

The brief is produced in two layers. `measure` turns postings into numbered `Fact`s, each
with its posting ids and a confidence tag. `write_brief` may only cite those facts, and
`check_brief` rejects any number in the draft that the cited facts do not contain. The
first rejection sends the draft back with the exact problem; after that, bad insights are
dropped and the run notes say so. Salaries the model reads out of ad text pass a similar
check: `pay.stated_in` keeps a figure only if it is written in that posting. This is what
makes "every number traces back to real postings" a property of the code, not a hope
about the prompt.

Structured calls retry once on malformed JSON, then move down a chain of (model, API key)
pairs: `gemini-3.5-flash-lite` on every key, then `gemini-3.1-flash-lite`, then
`gemini-3.8-flash`. The Flash-Lite models have the largest free quota (500 requests a day
per project, against 20 for 3.8 Flash), and the free tier is often overloaded, so a 429
or 503 moves on at once instead of waiting.

## Human-in-the-loop

There are two pauses, both `interrupt()` calls inside nodes, with `MemorySaver` holding
the thread.

1. `clarify` runs only when `assess` marks the request unclear ("Engineer" or "Texas").
   It sends 1-3 questions with suggested answers. `Command(resume=answers)` re-runs the
   node from the top. `interrupt()` now returns the answers, which go into state, and the
   graph loops back to `assess` with the full Q&A in context. A vague answer gets one
   more round. After two rounds the graph proceeds on stated assumptions, so a user who
   keeps saying "idk" cannot stall it.
2. `review_plan` shows the search plan before any API call, so no quota is spent on a bad
   plan. The user can approve it or edit any field. Edits are validated and clamped like
   model output.

Because nodes re-run from the start on resume, nothing before an `interrupt()` has side
effects. Preferences (currency, pay period, country) persist across runs in a LangGraph
`SqliteStore` keyed by user.

## Failure modes (honest)

- **Indian pay is mostly missing.** Only 4% of Bangalore postings stated a salary, so that
  brief recommends no band. That is correct, but less useful to a client.
- **The outlook only sees demand.** It scores ad volume, freshness, employer count and
  seniority. A niche role with few postings scores "Favourable" even if candidates are
  scarce. Its confidence tag drops in that case, but the label can still mislead.
- **Skills depend on JSearch.** Without full descriptions, skill shares fall sharply.
- **Pay period guessing.** When neither the source nor the text gives a period, the size
  of the figure decides. A ₹1.2L monthly salary can read as a low annual one.
- **Small numbers escape the grounding check.** Integers under 10 are allowed so phrases
  like "top 3 skills" pass, which means a wrong "5 employers" would too.
- **Dedupe is exact.** The same job, reworded on two boards, counts twice.
- **Free quotas.** A run makes 8-12 model calls and 5-15 job API requests. Caching makes
  repeats free, but a new role always costs, and JSearch's 200 a month is the tightest.
- **Paused runs live in memory.** A server restart loses them; a SQLite checkpointer is
  a one-line change.

## What's next

- Add a supply signal (e.g. profile counts from a talent source) so the outlook compares
  demand with supply.
- Compare pay against the wider country or a neighbouring city, so a band reads as
  "above market" or "below market".
- Fuzzy dedupe on description similarity, for reworded reposts.
- Persist checkpoints in SQLite or Postgres, and add LangSmith tracing for production.
- Build an evaluation set of 20 requests with hand-checked briefs, to tune the prompts
  and the confidence and outlook thresholds against data instead of judgement.
