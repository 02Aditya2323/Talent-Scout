"""Terminal interface. `scout "Data Analyst, Bangalore" --out samples/data-analyst-bangalore`"""

import argparse
import json
import uuid
from pathlib import Path

from .session import Scout
from .state import ScoutContext


def ask_clarify(value: dict) -> list[str]:
    answers = []
    for q in value["questions"]:
        hint = f" [{' / '.join(q['options'])}]" if q["options"] else ""
        answers.append(input(f"\n? {q['text']}{hint}\n> ").strip())
    return answers


def ask_plan(value: dict, auto: bool) -> dict:
    plan = value["plan"]
    print("\nSearch plan:\n" + json.dumps(plan, indent=2))
    if auto:
        print("(auto-approved)")
        return {"action": "approve"}
    reply = input(
        "\nPress Enter to approve, or type JSON to change fields, e.g. "
        '{"location": "Karnataka"}\n> '
    ).strip()
    return {"action": "edit", "plan": json.loads(reply)} if reply else {"action": "approve"}


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Write a talent market brief for a hiring request."
    )
    parser.add_argument("request", help='e.g. "Data Analyst, Bangalore"')
    parser.add_argument("--user", default="default", help="whose saved preferences to use")
    parser.add_argument("--yes", action="store_true", help="approve the search plan without asking")
    parser.add_argument(
        "--out", type=Path, help="folder to write brief.json, brief.md and questions.md"
    )
    args = parser.parse_args()

    scout, thread = Scout(), str(uuid.uuid4())
    context = ScoutContext(user_id=args.user, review_plan=True)
    asked: list[tuple[str, str]] = []
    events = scout.run(thread, request=args.request, context=context)
    while True:
        resume = None
        for event in events:
            if event["type"] == "step":
                print(f"  {event['node']:<14} {event['detail']}")
            elif event["type"] == "error":
                raise SystemExit(f"Run failed: {event['message']}")
            elif event["type"] == "interrupt":
                value = event["value"]
                if value["kind"] == "clarify":
                    resume = ask_clarify(value)
                    asked += [
                        (q["text"], a) for q, a in zip(value["questions"], resume, strict=True)
                    ]
                else:
                    resume = ask_plan(value, args.yes)
            elif event["type"] == "done":
                print("\n" + event["markdown"])
                if args.out:
                    save(args.out, args.request, event, asked)
                return
        if resume is None:
            return
        events = scout.run(thread, resume=resume, context=context)


def save(folder: Path, request: str, event: dict, asked: list[tuple[str, str]]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.json").write_text(json.dumps(event["brief"], indent=2, ensure_ascii=False))
    (folder / "brief.md").write_text(event["markdown"])
    lines = [f"# Request: {request}", ""]
    lines += [f"**Q:** {q}  \n**A:** {a}\n" for q, a in asked] or [
        "No clarifying questions were asked."
    ]
    (folder / "questions.md").write_text("\n".join(lines) + "\n")
    print(f"\nSaved to {folder}/")


if __name__ == "__main__":
    main()
