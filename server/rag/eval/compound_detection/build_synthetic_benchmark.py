"""Build a reproducible controlled 300-query Node 5 development benchmark.

Gold labels come from the query templates, never from the detector under test.
These synthetic examples are useful for regression, not a substitute for human
annotated real queries.
"""
from __future__ import annotations

import itertools
import json
from pathlib import Path

OUT = Path(__file__).parent / "datasets" / "synthetic_300.jsonl"

TEMPLATES = {
    "SINGLE": [
        "What is {topic}?", "Show my {topic}.", "Compare {a} and {b}.",
        "What classes do I have between 9 and 11 AM?", "Find courses with fewer than 4 credits.",
        "Explain Data Structures and Algorithms.", "What is Research and Development?",
        "Explain the advantages and disadvantages of {topic}.",
    ],
    "MULTI_FACET": [
        "Explain {topic} with advantages and disadvantages.",
        "Describe {topic} with examples and limitations.",
        "Give me the definition, uses, and risks of {topic}.",
        "Explain {topic} in Gujarati with pros and cons.",
    ],
    "PARALLEL": [
        "Show my timetable and explain {topic}.",
        "What is my attendance and what is the hostel fee?",
        "Show my profile; explain the attendance policy.",
        "Explain {a}, and find the exam schedule.",
        "Show tomorrow's classes and find library hours.",
    ],
    "SEQUENTIAL": [
        "Find my next exam and then add a reminder for it.",
        "Find the {topic} syllabus, then summarize it.",
        "Check whether I am free before adding the meeting.",
        "Show my timetable, find a free slot, then propose a study session in that slot.",
        "Find the exam date and create a reminder using that date.",
    ],
    "CONDITIONAL": [
        "If my attendance is below 75%, email my professor.",
        "Add a study event only if I am free tomorrow.",
        "Unless the exam is cancelled, remind me tomorrow.",
        "If tomorrow is a holiday, show the next working day's timetable.",
        "Add a meeting if I approve.",
    ],
    "ALTERNATIVE": [
        "Move my calendar event to Monday or Tuesday.",
        "Either show my timetable or show my attendance.",
        "Add a meeting at 10 AM or 11 AM, whichever is free.",
        "Should I choose {a} or {b}?",
        "Move the meeting to Monday, alternatively Tuesday.",
    ],
    "MIXED_RELATIONSHIPS": [
        "Find my next exam, suggest preparation material, and add a reminder if I approve.",
        "Show my timetable and explain {topic}, but don't sync my calendar.",
        "Find the exam date, then add a reminder only if I approve.",
        "Show attendance; explain {topic}; add a study event if I am free.",
    ],
    "UNCERTAIN": [
        "Check that and change the other one.",
        "Move it, but not that one.",
        "Do that after the other thing is fixed.",
        "Change the one we discussed, unless I meant the other one.",
    ],
}

TOPICS = ["PCA", "LDA", "IT314 syllabus", "hostel fee", "exam schedule", "attendance policy", "CSE", "ICT"]


def build() -> list[dict[str, str]]:
    rows = []
    for label, templates in TEMPLATES.items():
        # Balanced template instantiations per structure, with
        # four additional uncertain cases to reach exactly 300.
        target = 41 if label == "UNCERTAIN" else 37
        it = itertools.cycle(templates)
        index = 0
        while index < target:
            template = next(it)
            topic = TOPICS[index % len(TOPICS)]
            a, b = TOPICS[(index + 1) % len(TOPICS)], TOPICS[(index + 2) % len(TOPICS)]
            query = template.format(topic=topic, a=a, b=b)
            if index % 4 == 1:
                query = query.replace(" and ", " અને ", 1) if label in {"SINGLE", "PARALLEL"} else query
            elif index % 4 == 2:
                query = query.replace(" and ", " aur ", 1) if label in {"SINGLE", "PARALLEL"} else query
            elif index % 4 == 3:
                query = "મારું ટાઇમટેબલ બતાવો અને હોસ્ટેલ ફી જણાવો." if label == "PARALLEL" else query
            rows.append({"id": f"DEV{len(rows)+1:03d}", "query": query, "gold_structure": label,
                         "language_slice": ("English", "Gujarati-mixed", "Hindi-romanized", "Gujarati")[index % 4],
                         "gold_clause_count": 2 if label in {"PARALLEL", "SEQUENTIAL", "CONDITIONAL", "MIXED_RELATIONSHIPS"} else 1,
                         "constraint_tokens": [token for token in ("tomorrow", "75%", "Monday", "Tuesday", "9 AM", "11 AM") if token.casefold() in query.casefold()]})
            index += 1
    return rows


if __name__ == "__main__":
    OUT.parent.mkdir(parents=True, exist_ok=True)
    rows = build()
    OUT.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows))
    print(f"wrote {len(rows)} controlled synthetic queries to {OUT}")
