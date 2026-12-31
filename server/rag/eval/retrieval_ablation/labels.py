"""Questions and their gold passages for the retrieval comparison.

Gold passages are resolved from the corpus, not picked by hand. A passage is
gold for a fact when it belongs to one of the case's expected documents, the
case's role may read it, and its text contains the fact under the answer
audit's own normalisation (``answer_audit_scoring.contains``). The questions
come from three existing, reviewed audit sets, so no new labelling judgement is
introduced here.

A case whose fact cannot be found in its expected documents is excluded with a
reason instead of being guessed. A fact found in more than ``LOOSE_GOLD``
passages is a generic marker (a bare "90", say); such cases are kept but marked
``loose`` so the report can show the strict subset separately.
"""

import ast
import json
from pathlib import Path

from answer_audit_scoring import contains, normalise

EVAL_DIR = Path(__file__).resolve().parents[1]
LOOSE_GOLD = 5

# Audit categories whose acceptable outcome is "nothing to find".
_NO_ANSWER_CATEGORIES = {"retrieval_failure_no_answer", "unseen_undocumented", "negative_control"}


def labels_of(row):
    """Authorization labels of a chunk row, as a set; the bundle stores some as text."""
    value = row.get("authorization") or []
    if isinstance(value, str):
        value = ast.literal_eval(value) if value.startswith("[") else [value]
    return {"public" if label == "guest" else label for label in value}


def visible(row, allowed_roles):
    """Same rule as retrieve_planned's ``permitted`` for a role without academic scope."""
    roles = {"public" if role == "guest" else role for role in allowed_roles}
    return bool(labels_of(row) & roles)


def _fact_entries(facts):
    """Audit facts: a list per required fact, {"at_least": n, "of": [...]}, or {"pairs": [[item, figure], ...]}."""
    entries = []
    for entry in facts or []:
        if isinstance(entry, dict) and "pairs" in entry:
            # Which item a figure belongs to matters in an answer. A passage only has to hold the figure.
            entries += [{"needed": 1, "options": list(figure)} for _, figure in entry["pairs"]]
        elif isinstance(entry, dict):
            entries.append({"needed": int(entry["at_least"]), "options": list(entry["of"])})
        else:
            entries.append({"needed": 1, "options": list(entry)})
    return entries


def load_cases(eval_dir=EVAL_DIR):
    """Single-turn questions from the verified and answer audit sets, deduplicated by text."""
    cases, seen = [], set()

    def add(case):
        key = normalise(case["question"])
        if key in seen:
            return
        seen.add(key)
        cases.append(case)

    verified = json.loads((eval_dir / "verified_audit_dataset.json").read_text(encoding="utf-8"))
    for row in verified["cases"]:
        no_answer = row.get("expected_answer") == "NOT_FOUND"
        if not no_answer and not row.get("answer_fragment"):
            continue
        add({
            "id": row["id"], "source": "verified_audit_dataset", "category": row["category"],
            "question": row["question"], "role": row["role"],
            "kind": "no_answer" if no_answer else "answer",
            "facts": [] if no_answer else [{"needed": 1, "options": [row["answer_fragment"]]}],
            "documents": [] if no_answer else list(row.get("acceptable_documents") or [row["expected_document"]]),
            "document_match": "exact",
        })

    for name in ("answer_audit_questions.json", "answer_audit_unseen_questions.json"):
        audit = json.loads((eval_dir / name).read_text(encoding="utf-8"))
        for row in audit["cases"]:
            if row.get("history"):
                continue  # follow-ups need the conversation; this measures one retrieval
            outcomes = row.get("outcomes") or []
            if outcomes == ["answer"] and row.get("facts") and row.get("sources"):
                kind = "answer"
            elif row["category"] in _NO_ANSWER_CATEGORIES and not row.get("facts"):
                kind = "no_answer"
            else:
                continue  # refusals, clarifications and trick questions are not retrieval cases
            add({
                "id": row["id"], "source": Path(name).stem, "category": row["category"],
                "question": row["query"], "role": "guest", "kind": kind,
                "facts": _fact_entries(row.get("facts")) if kind == "answer" else [],
                "documents": [p for group in row.get("sources") or [] for p in group],
                "document_match": "contains",
            })
    return cases


def _in_documents(path, case):
    if case["document_match"] == "exact":
        return path in case["documents"]
    return any(pattern in path for pattern in case["documents"])


def resolve(cases, rows, allowed_roles_for):
    """Attach gold chunk ids to each answerable case; return (kept, excluded).

    ``rows`` are bundle chunk rows. ``allowed_roles_for(role)`` gives the
    document roles a user role may read (``rbac.get_allowed_roles``).
    """
    by_path = {}
    for row in rows:
        by_path.setdefault(row.get("relative_path") or "", []).append(row)
    text_cache = {}

    def text_of(row):
        key = row["chunk_id"]
        if key not in text_cache:
            text_cache[key] = normalise(row.get("text") or "")
        return text_cache[key]

    kept, excluded = [], []
    for case in cases:
        if case["kind"] == "no_answer":
            kept.append({**case, "gold": [], "label_quality": "control"})
            continue
        doc_rows = [row for path, group in by_path.items() if _in_documents(path, case) for row in group]
        if not doc_rows:
            excluded.append({"id": case["id"], "reason": "expected_document_not_in_corpus"})
            continue
        allowed = allowed_roles_for(case["role"])
        readable = [row for row in doc_rows if visible(row, allowed)]
        gold, reason = [], None
        for entry in case["facts"]:
            options = []
            for option in entry["options"]:
                hits = [row["chunk_id"] for row in readable if contains(text_of(row), option)]
                options.append({"text": option, "chunk_ids": hits})
            if sum(bool(o["chunk_ids"]) for o in options) < entry["needed"]:
                hidden = any(contains(text_of(row), o) for row in doc_rows for o in entry["options"])
                reason = "gold_not_visible_to_role" if hidden else "fact_not_found_verbatim"
                break
            gold.append({"needed": entry["needed"], "options": options})
        if reason:
            excluded.append({"id": case["id"], "reason": reason})
            continue
        widest = max(len({cid for o in g["options"] for cid in o["chunk_ids"]}) for g in gold)
        kept.append({**case, "gold": gold, "label_quality": "loose" if widest > LOOSE_GOLD else "strict"})
    return kept, excluded
