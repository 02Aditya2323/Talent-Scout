"""Markdown rendering of a MarketBrief. The JSON is the source; this is a view of it."""

from .schemas import MarketBrief
from .stats import money


def render_markdown(brief: MarketBrief) -> str:
    r, notes = brief.recommendations, brief.run_notes
    market = f", {notes.market_total:,} live ads matched on Adzuna" if notes.market_total else ""
    sources = " and ".join(notes.sources) or "no source"
    lines = [
        f"# Talent market brief: {brief.role}, {brief.location}",
        "",
        f"_Generated {brief.generated_at:%d %b %Y %H:%M} UTC from {notes.postings_relevant} "
        f"relevant postings ({sources}{market})._",
        "",
        "## Summary",
        "",
        brief.summary,
        "",
        f"## Hiring outlook: {brief.outlook.rating}",
        "",
        f"{brief.outlook.reason} _(confidence: {brief.outlook.confidence})_",
        "",
        *[f"- {s}" for s in brief.outlook.signals],
        "",
        "## Insights",
        "",
        "| Finding | Confidence | Postings | Evidence |",
        "|---|---|---|---|",
        *[
            f"| {i.text} | {i.confidence} | {i.postings} | {', '.join(i.evidence)} |"
            for i in brief.insights
        ],
        "",
        "## Recommendations",
        "",
        f"- **Job title:** {r.job_title}",
    ]
    if band := r.salary_band:
        lines.append(
            f"- **Salary band:** {money(band.low, band.currency)} to "
            f"{money(band.high, band.currency)} "
            f"per {band.period} (median {money(band.median, band.currency)}, "
            f"from {band.postings_with_pay} postings that state pay)"
        )
    else:
        lines.append(
            "- **Salary band:** too few postings state pay to recommend one (see the Salary "
            "fact, if any, for what was found)"
        )
    lines += [
        f"- **Lead the job description with:** {', '.join(r.lead_skills) or 'n/a'}",
        "",
        "## Run notes",
        "",
    ]
    if notes.questions:
        lines += [f"- **Asked:** {qa.question} **Answer:** {qa.answer}" for qa in notes.questions]
    else:
        lines.append("- No clarifying questions were needed.")
    lines += [
        f"- Postings fetched {notes.postings_fetched}, unique {notes.postings_unique}, "
        f"analysed {notes.postings_analysed}, relevant {notes.postings_relevant}; "
        f"search retries {notes.retries}.",
        *[f"- Search: {s}" for s in notes.searches],
        *[f"- {a}" for a in notes.assumptions],
        f"- Model: {notes.model}",
        "",
        "## Evidence",
        "",
        "| Fact | Value | Postings | Confidence |",
        "|---|---|---|---|",
        *[f"| {f.id} {f.label} | {f.value} | {f.postings} | {f.confidence} |" for f in brief.facts],
        "",
    ]
    return "\n".join(lines)
