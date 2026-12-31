"""Run and score the 110-question answer audit.

    python run_answer_audit.py preview
    python run_answer_audit.py run   --output C:/audits/run.json [--only HG,RF-01] [--resume]
    python run_answer_audit.py score --input  C:/audits/run.json --output summary.json

`run` calls the live providers as a signed-out guest, so it uses quota and needs
the backend's environment variables. Its output holds full answers and provider
evidence. This repository is public, so `run` refuses to write inside it.
`score` is offline. Its output holds only question IDs, verdicts and totals.
"""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from answer_audit_scoring import score, summarise

EVAL = Path(__file__).resolve().parent
SERVER = EVAL.parents[1]
ROOT = SERVER.parent
QUESTIONS = EVAL / "answer_audit_questions.json"
METADATA = SERVER / "rag/pipeline/vector_store/metadata.json"
_SETTING = re.compile(r"^(?:AURA_|RERANKER_MODE$|GROQ_\w*MODEL$|GEMINI_\w*MODEL$|PINECONE_EMBED_|EMBEDDING_PROVIDER$|LLM_\w+_PER_MINUTE$)")
_SECRET = re.compile(r"SECRET|PASSWORD|DSN|_DB$|_URL$|_HOST$|(?:^|_)KEYS?$|JWT")


def load_cases(only=None, questions_path=QUESTIONS):
    cases = json.loads(Path(questions_path).read_text(encoding="utf-8"))["cases"]
    wanted = [item.strip().upper() for item in (only or "").split(",") if item.strip()]
    if not wanted:
        return cases
    chosen = [case for case in cases if case["id"] in wanted or case["id"].split("-")[0] in wanted]
    unknown = [item for item in wanted if not any(case["id"] == item or case["id"].startswith(item + "-") for case in cases)]
    if unknown:
        raise ValueError(f"Unknown question or group: {', '.join(unknown)}")
    return chosen


def run_setup(environ=os.environ):
    """What this run tested. Names that look like credentials are never recorded."""
    def git(*args):
        try:
            return subprocess.check_output(["git", *args], cwd=ROOT, text=True, stderr=subprocess.DEVNULL).strip()
        except (OSError, subprocess.CalledProcessError):
            return None
    manifest = METADATA.with_name("manifest.json")
    return {
        "commit": git("rev-parse", "HEAD"), "uncommitted_changes": bool(git("status", "--porcelain", "--untracked-files=no")),
        "corpus_version": json.loads(manifest.read_text(encoding="utf-8")).get("corpus_version") if manifest.exists() else None,
        "settings": {name: value for name, value in sorted(environ.items()) if _SETTING.search(name) and not _SECRET.search(name)},
    }


def corpus_index(role="guest"):
    """Chunk ID to path, and path to whether this audit role may see it."""
    paths, public = {}, {}
    for chunk in json.loads(METADATA.read_text(encoding="utf-8")):
        path = chunk.get("relative_path")
        paths[chunk["chunk_id"]] = path
        public[path] = public.get(path, False) or bool({"public", role} & set(chunk.get("authorization") or []))
    return paths, public


def unique(items):
    return list(dict.fromkeys(item for item in items if item))


def stage_paths(evidence, paths):
    """Documents ranked before the evidence filter, and those that reached the context."""
    candidates = [paths.get(row.get("id")) for stage in evidence.get("retrieval_stages", [])
                  for row in (stage.get("candidates") or {}).get("reranked", [])]
    selected = [source.get("path") for context in evidence.get("retrieval_contexts", []) for source in context.get("sources", [])]
    return unique(candidates), unique(selected)


def from_december_audit(payload):
    """Read the raw file of the 15 December 2026 audit, which a lost script wrote."""
    records = {}
    for run in payload["runs"]:
        retrieval = run["trace"].get("retrieval") or {}
        def paths(name):
            return unique((row.get("relative_path") or "").replace("\\", "/") for row in retrieval.get(name) or [])
        records[run["test_id"]] = {
            "answer": run["actual_answer"], "error": run.get("exception"),
            "sources": unique(source.get("path") for source in run.get("sources") or []),
            "candidates": paths("reranked_pool"), "selected": paths("selected_chunks"),
        }
    return records


def run_questions(cases, ask, interval=20.0, records=None, save=None, sleep=time.sleep, clock=time.monotonic):
    """Ask each question once. The pause between questions is never part of `seconds`."""
    records = dict(records or {})
    pending = [case for case in cases if case["id"] not in records]
    for number, case in enumerate(pending):
        if number and interval:
            sleep(interval)
        started = clock()
        try:
            result = ask(case) or {}
        except Exception as exc:  # A crash is a result too; keep going.
            result = {"error": type(exc).__name__}
        records[case["id"]] = {**result, "seconds": round(clock() - started, 2)}
        if save:
            save(records)
    return records


def live_ask(role="guest"):
    sys.path[:0] = [str(SERVER), str(SERVER / "rag")]
    from launch_evidence import capture_turn
    from rag import AURA

    aura, (paths, _) = AURA(), corpus_index()

    def ask(case):
        # No pacer: waiting inside a turn would use up AURA's own time limit.
        with capture_turn() as evidence:
            result = aura.ask(case["query"], history=case.get("history") or [], summary="",
                              identity={"role": role, "erp_id": f"answer-audit-{case['id']}"})
        candidates, selected = stage_paths(evidence, paths)
        return {"answer": result.get("answer"), "status": result.get("status"), "failure_reason": result.get("failure_reason"),
                "sources": unique(source.get("path") for source in result.get("sources") or [] if isinstance(source, dict)),
                "candidates": candidates, "selected": selected, "provider_calls": evidence["provider_calls"]}
    return ask


def write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    temporary.replace(path)


def outside_repository(path):
    if path.resolve().is_relative_to(ROOT):
        raise ValueError("Raw results hold full answers. Choose an --output path outside this public repository")
    return path


def score_report(payload, cases, public_paths, readings=None):
    december = "runs" in payload
    records = from_december_audit(payload) if december else payload["records"]
    results = {case["id"]: score(case, records[case["id"]], public_paths) for case in cases if case["id"] in records}
    return {
        "run_started": payload.get("timestamp") if december else payload.get("started"),
        "setup": payload.get("setup") or {"note": "The December audit did not record its commit or settings."},
        "summary": summarise(cases, results, records, readings),
        "results": results,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    preview = commands.add_parser("preview", help="Count the questions without calling anything")
    run = commands.add_parser("run", help="Ask AURA the questions. Uses provider quota")
    run.add_argument("--output", type=Path, required=True)
    run.add_argument("--interval", type=float, default=20.0, help="Seconds between questions (default 20)")
    run.add_argument("--resume", action="store_true", help="Keep finished questions and ask the rest, including timeouts")
    judge = commands.add_parser("score", help="Judge saved answers offline")
    judge.add_argument("--input", type=Path, required=True)
    judge.add_argument("--output", type=Path)
    judge.add_argument("--read", nargs="+", default=[], metavar="ID=pass|fail",
                       help="What a person decided after reading an answer marked for it, such as HG-08=pass")
    for command in (preview, run, judge):
        command.add_argument("--only", help="Comma-separated IDs or groups, such as HG,RF,ADV or SN-09")
        command.add_argument("--questions", type=Path, default=QUESTIONS,
                             help="Path to audit questions JSON (defaults to the 110-question audit)")
    args = parser.parse_args(argv)
    try:
        cases = load_cases(args.only, args.questions)
        # Never take an identity or role from an arbitrary question file.
        role = "student" if args.questions.resolve() == (EVAL / "answer_audit_student_english.json").resolve() else "guest"
        if args.command == "preview":
            print(f"{len(cases)} questions, at most {3 * len(cases)} model calls")
            return 0
        if args.command == "run":
            output = outside_repository(args.output)
            payload = {"started": datetime.now(timezone.utc).isoformat(timespec="seconds"), "setup": run_setup(), "records": {}}
            payload["setup"]["audit_role"] = role
            if output.exists():
                if not args.resume:
                    raise ValueError("The output file exists. Add --resume or choose another path")
                saved = json.loads(output.read_text(encoding="utf-8"))
                if saved["setup"] != payload["setup"]:
                    raise ValueError("The code, corpus or settings changed since this file was started. Use a new file")
                by_id = {case["id"]: case for case in load_cases(questions_path=args.questions)}
                payload = {**saved, "records": {key: record for key, record in saved["records"].items()
                                                if score(by_id[key], record)["verdict"] != "infra_error"}}
            run_questions(cases, live_ask(role), args.interval, payload["records"],
                          lambda records: write_json(output, {**payload, "records": records}))
            print(f"Saved to {output}")
            return 0
        readings = dict(word.partition("=")[::2] for word in args.read)
        if not set(readings.values()) <= {"pass", "fail"} or not set(readings) <= {case["id"] for case in cases}:
            raise ValueError("--read takes question IDs, each with =pass or =fail")
        payload = json.loads(args.input.read_text(encoding="utf-8"))
        if (payload.get("setup") or {}).get("audit_role", "guest") != role:
            raise ValueError("The saved results and question set have different access roles")
        report = score_report(payload, cases, corpus_index(role)[1], readings)
    except (ValueError, OSError) as exc:
        print(f"Audit stopped: {exc}", file=sys.stderr)
        return 1
    if args.output:
        write_json(args.output, report)
    print(json.dumps(report["summary"], indent=1))
    for name in ("fail", "infra_error"):
        print(f"{name}: " + " ".join(key for key, result in report["results"].items() if result["verdict"] == name))
    if report["summary"]["read_by_hand"]:
        print("Read these answers by hand: " + " ".join(report["summary"]["read_by_hand"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
