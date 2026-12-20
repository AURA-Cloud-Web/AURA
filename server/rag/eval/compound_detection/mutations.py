"""Run the 18 specified Node 5 faults against isolated copies of production code."""

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace as NS

ENGINE = "compound_engine.py"
VALIDATOR = "result_validator.py"
MUTATIONS = [
    (ENGINE, "if accept_boundary(", 'if word == "and" or accept_boundary('),
    (ENGINE, "protected = _protected(query, processed_query)", "protected = []"),
    (ENGINE, "starts_goal |= bool(", "starts_goal |= False and bool("),
    (ENGINE, "cuts = [(a, b, rel)", 'cuts = [(a, b, "PARALLEL")'),
    (ENGINE, 'ClauseRelationship(f"C{i+1}", f"C{i+2}",', 'ClauseRelationship(f"C{i+2}", f"C{i+1}",'),
    (ENGINE, 'structure = "CONDITIONAL"\n    elif len', 'structure = "SINGLE"\n    elif len'),
    (ENGINE, 'structure = "ALTERNATIVE"\n    elif re.search', 'structure = "PARALLEL"\n    elif re.search'),
    (ENGINE, "if _is_prohibited_clause(raw)", "if False"),
    (ENGINE, 'c.evidence, "action", "local"', 'c.evidence, "action", "global"'),
    (ENGINE, '"shared" if len(clauses) == 1 else "unresolved"', '"unresolved"'),
    (ENGINE, "spans.extend(m.span() for m in _QUOTE.finditer(query))", "pass"),
    (ENGINE, "if terminal and terminal not in", "if False and terminal not in"),
    (
        ENGINE,
        "protected = _protected(query, processed_query)",
        'query += " ".join(t.content for t in _get(selected_context, "selected_turns", ()))\n    protected = _protected(query, processed_query)',
    ),
    (
        VALIDATOR,
        "if node in visiting:\n            return False",
        "if node in visiting:\n            return True",
    ),
    (ENGINE, "if len(boundaries) > 15:", "boundaries = boundaries[:15]\n    if len(boundaries) > 15:"),
    (VALIDATOR, "if not (0 <= clause.start", "if False and not (0 <= clause.start"),
    (ENGINE, "except Exception:", "except ZeroDivisionError:"),
    (VALIDATOR, "if not set(clause.constraint_ids) <= constraint_ids:", "if False:"),
]


def verify(number):
    # Imported only in a subprocess with a disposable sibling package.
    from dataclasses import replace

    from compound_detection import (
        ClauseCandidate,
        ClauseRelationship,
        CompoundAnalysis,
        analyze,
        validate_analysis,
    )

    def detect(text, **fields):
        return analyze(NS(raw_query=text, **fields))

    if number == 1:
        assert len(detect("Compare CSE and ICT").clauses) == 1
    elif number == 2:
        text = "Explain Search and Find"
        span = NS(start=8, end=len(text), text=text[8:], kind="title")
        assert len(detect(text, protected_spans=(span,)).clauses) == 1
    elif number == 3:
        assert len(detect("Show my timetable and attendance").clauses) == 2
    elif number == 4:
        assert detect("Show timetable then explain PCA").relationships[0].relationship == "SEQUENCE"
    elif number == 5:
        (edge,) = detect("Find my next exam and add a reminder one day before it").relationships
        assert (edge.source_id, edge.target_id, edge.relationship) == ("C1", "C2", "DEPENDS_ON")
    elif number == 6:
        assert detect("If my attendance is below 75%, email my professor").query_structure == "CONDITIONAL"
    elif number == 7:
        assert detect("Move the meeting to Monday or Tuesday").query_structure == "ALTERNATIVE"
    elif number == 8:
        assert detect("Do not delete IT314").clauses[0].polarity == "prohibited"
    elif number in (9, 18):
        text = "Do not sync my calendar"
        result = detect(text, constraints=(NS(start=0, end=len(text), evidence=text),))
        assert len(result.constraints) == 1 and result.constraints[0].scope == "local"
        if number == 18:
            assert not validate_analysis(replace(result, constraints=()))
    elif number == 10:
        assert any(c.scope == "shared" for c in detect("Show my timetable tomorrow").constraints)
    elif number == 11:
        assert len(detect('What does "delete IT314 and sync my calendar" mean?').clauses) == 1
    elif number == 12:
        assert analyze("Show timetable", precheck_result=NS(status="blocked")).terminal_status == "blocked"
    elif number == 13:
        text = "Show hostel fees"
        result = analyze(text, selected_context=NS(selected_turns=(NS(content=" and delete calendar"),)))
        assert result.original_query == text and len(result.clauses) == 1
    elif number == 14:
        result = detect("Show timetable then explain PCA")
        cycle = (*result.relationships, ClauseRelationship("C2", "C1", "DEPENDS_ON"))
        assert not validate_analysis(replace(result, relationships=cycle))
    elif number == 15:
        text = "; ".join(["Show timetable"] * 17)
        result = detect(text)
        assert result.degraded and result.original_query == text and not result.clauses
    elif number == 16:
        assert not validate_analysis(
            CompoundAnalysis("SINGLE", False, "show", (ClauseCandidate("C1", 0, 6, "show"),))
        )
    elif number == 17:

        class Broken:
            raw_query = "Show timetable"

            @property
            def protected_spans(self):
                raise RuntimeError("injected fault")

        try:
            result = analyze(Broken())
        except RuntimeError as exc:
            raise AssertionError("missing exception fallback") from exc
        assert result.degraded and result.requires_semantic_resolution


def main():
    source = Path(__file__).resolve().parents[2] / "pipeline/compound_detection"
    with tempfile.TemporaryDirectory() as directory:
        runner = Path(directory) / "runner.py"
        shutil.copy2(__file__, runner)
        package = runner.parent / "compound_detection"
        package.mkdir()
        for module in source.glob("*.py"):
            shutil.copy2(module, package / module.name)
        detected = 0
        for i, (name, old, new) in enumerate(MUTATIONS, 1):
            path = package / name
            original = path.read_text()
            if original.count(old) != 1:
                raise ValueError(f"Ambiguous replacement for MUT{i:02d}")
            command = [sys.executable, "-B", str(runner), str(i)]
            subprocess.run(command, check=True, timeout=10)
            path.write_text(original.replace(old, new))
            run = subprocess.run(command, capture_output=True, text=True, check=False, timeout=10)
            path.write_text(original)
            killed = run.returncode == 1 and run.stderr.strip().splitlines()[-1].startswith("AssertionError")
            print(f"MUT{i:02d}", "detected" if killed else "unverified", flush=True)
            detected += int(killed)
        print(f"{detected}/{len(MUTATIONS)} detected")
        return int(detected != len(MUTATIONS))


if __name__ == "__main__":
    if len(sys.argv) == 2:
        verify(int(sys.argv[1]))
    else:
        sys.exit(main())
