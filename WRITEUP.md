# Talent Market Scout: write-up

## Architecture

The agent is one LangGraph `StateGraph` of 14 nodes over a typed `ScoutState`. I split the
work by who should do it. The model does what needs judgement: reading the request,
planning searches, choosing tool calls, tagging postings, and writing prose. Python does
everything that has a right answer: deduplication, pay normalisation, medians, shares,
confidence, and the outlook score.

That split shapes the state. Raw inputs (`request`, `prefs`), model decisions
(`assessment`, `plan`, `tags`, `draft`) and computed results (`market`, `brief`) are
separate fields, so any step can be inspected or replayed on its own. Accumulating fields
use reducers: `postings` dedupes by fingerprint, so the broaden loop can re-fetch without
double counting; `clarifications`, `searches` and `notes` append, so the run notes come
from state rather than being rebuilt at the end.

The brief is produced in two layers. `measure` turns postings into numbered `Fact`s, each
with its posting ids and a confidence tag. `write_brief` may only cite those facts, and
`check_brief` rejects any number in the draft that the cited facts do not contain. The
first rejection sends the draft back with the exact problem; after that, bad insights are
dropped and the run notes say so. This is what makes "every number traces back to real
postings" a property of the code, not a hope about the prompt.

Batch analysis fans out with `Send`, 50 postings per branch, and the branches merge
through the `tags` reducer. Structured calls retry on malformed JSON and fall back from
`gemini-4-hydrogen` to `gemini-3.8-flash`.

## Human-in-the-loop

There are two pauses, both `interrupt()` calls inside nodes, with `MemorySaver` holding
the thread.

1. `clarify` runs only when `assess` marks the request unclear ("Engineer" or "Texas").
   It sends 1-3 questions with suggested answers. `Command(resume=answers)` re-runs the
   node from the top. `interrupt()` now returns the answers, which go into state, and the
   graph loops back to `assess` with the full Q&A in context. A vague answer gets one
   more round. After two rounds the graph proceeds on stated assumptions, so a user who
   keeps saying "idk" cannot stall it.
2. `review_plan` shows the search plan before any API call. The user can approve it or
   edit any field. Edits are validated and clamped like model output.

Because nodes re-run from the start on resume, nothing before an `interrupt()` has side
effects. Preferences (currency, pay period, country) persist across runs in a LangGraph
`SqliteStore` keyed by user.

## Failure modes (honest)

- **Skill counts are biased low.** Adzuna returns only the first ~500 characters of each
  description, so skills listed later in an ad are missed.
- **The outlook only sees demand.** It scores ad volume, freshness, employer count and
  seniority. A niche role with few postings scores "Favourable" even if candidates are
  scarce. Its confidence tag drops in that case, but the label can still mislead.
- **Pay period guessing.** When the text gives no period, the size of the figure decides.
  A ₹1.2L monthly salary can read as a low annual one.
- **Relevance is decided after the "enough?" check.** The broaden decision uses a title
  heuristic. If the model later rejects many postings as off-role, the brief can rest on
  fewer than 30 without a further retry.
- **Small numbers escape the grounding check.** Integers under 10 are allowed so phrases
  like "top 3 skills" pass, which means a wrong "5 employers" would too.
- **Paused runs live in memory.** A server restart loses them; a SQLite checkpointer is
  a one-line change.

## What's next

- Fetch full descriptions from each posting's page where the terms allow it, to fix the
  skill undercount.
- Add a supply signal (e.g. profile counts from a talent source) so the outlook compares
  demand with supply.
- Compare pay against the wider country or a neighbouring city, so a band reads as
  "above market" or "below market".
- Persist checkpoints in SQLite or Postgres, and add LangSmith tracing for production.
- Build an evaluation set of 20 requests with hand-checked briefs, to tune the prompts
  and the confidence and outlook thresholds against data instead of judgement.
