"""Repeat the public-corpus launch fixture, carrying explicit follow-up history.

Defaults to a quota-free preview. Live execution belongs in Actions after owner
approval and ingestion; no deployment or production database is required.
"""

import argparse
from collections import defaultdict
import json
import os
from pathlib import Path
import sys
import time
from urllib.parse import urlsplit
import uuid

from answer_quality import consistency, score_answer
from launch_evidence import source_records

APPROVAL = "RUN_BASELINE_180_TURNS"
SMOKE_APPROVAL = "RUN_BASELINE_SMOKE_3_TURNS"
FIXTURE = Path(__file__).with_name("launch_cases.json")
SERVER = Path(__file__).resolve().parents[2]


def groups(fixture):
    cases = {case["id"]: case for case in fixture["singles"]}
    result = [(case["id"], [case]) for case in cases.values()]
    for conversation in fixture["conversations"]:
        turns = [{**cases.get(turn.get("case_id"), {}), **turn} for turn in conversation["turns"]]
        result.append((conversation["id"], turns))
    return result


def preview(fixture):
    turns = sum(len(turns) for _, turns in groups(fixture))
    return {"single_questions": len(fixture["singles"]), "conversations": len(fixture["conversations"]),
            "repeats": fixture["repeats"], "planned_chat_turns": turns * fixture["repeats"],
            "embedding_calls": 0, "llm_calls": 0}


def source_hit(sources, expected):
    if not expected:
        return None
    def key(url):
        parsed = urlsplit(url)
        return (parsed.netloc.lower().removeprefix("www."), parsed.path.rstrip("/"), parsed.query, parsed.fragment)
    return any(key(source.get("url", "") if isinstance(source, dict) else str(source)) == key(expected)
               for source in sources)


def run_fixture(fixture, ask, interval=20, sleep=time.sleep, max_turns=None):
    records, answers = [], defaultdict(list)
    planned = preview(fixture)["planned_chat_turns"]
    requested = planned if max_turns is None else max_turns
    if not isinstance(requested, int) or isinstance(requested, bool) or not 1 <= requested <= planned:
        raise ValueError("Requested turns must be within the fixture budget")
    run_id = uuid.uuid4().hex[:12]
    stopped = False
    for repeat in range(fixture["repeats"]):
        for group_id, turns in groups(fixture):
            history, summary = [], ""
            conversation_id = f"eval-{run_id}-{repeat}-{group_id}"
            for turn_index, case in enumerate(turns):
                if len(records) == requested:
                    break
                if records and interval:
                    sleep(interval)
                result = {}
                try:
                    result = ask(question=case["question"], history=list(history), summary=summary,
                                 conversation_id=conversation_id)
                    if result.get("status") == "failed" or not result.get("answer"):
                        raise RuntimeError("Pipeline returned a failed answer")
                except Exception as exc:
                    # Do not serialize exception details, headers, or credentials.
                    records.append({"group": group_id, "repeat": repeat, "turn": turn_index,
                                    "error_type": type(exc).__name__,
                                    "sources": source_records(result.get("sources") or []),
                                    "evidence": result.get("evaluation_evidence", {})})
                    stopped = True
                    break
                answer = result["answer"]
                quality = score_answer(case["expected_answer"], answer)
                record = {"group": group_id, "repeat": repeat, "turn": turn_index,
                          "question": case["question"], "answer": answer, "quality": quality,
                          "sources": source_records(result.get("sources") or []),
                          "evidence": result.get("evaluation_evidence", {}),
                          "source_hit": source_hit(result.get("sources") or [], case.get("expected_source", ""))}
                records.append(record)
                answers[f"{group_id}:{turn_index}"].append(answer)
                history.extend([{"role": "user", "content": case["question"]},
                                {"role": "assistant", "content": answer}])
                summary = result.get("summary") or summary
            if stopped or len(records) == requested:
                break
        if stopped or len(records) == requested:
            break
    scored = [record for record in records if "quality" in record]
    citations = [record["source_hit"] for record in scored if record["source_hit"] is not None]
    complete = not stopped and len(scored) == planned
    agreement = {key: consistency(values) if len(values) == fixture["repeats"] else 0.0
                 for key, values in answers.items()}
    return {"complete": complete, "planned_chat_turns": planned, "requested_chat_turns": requested,
            "budget_complete": not stopped and len(scored) == requested, "completed_chat_turns": len(scored),
            "answer_accuracy": sum(bool(record["quality"]["correct"]) for record in scored) / len(scored) if scored else 0.0,
            "source_hit_rate": sum(citations) / len(citations) if citations else 0.0,
            "consistency": sum(agreement.values()) / len(agreement) if agreement else 0.0,
            "scoring_note": "Offline lexical answer/number checks and source matching; no judge model. Public guest baseline only.",
            "agreement_by_turn": agreement, "records": records}


def live_ask(approval):
    if approval not in (APPROVAL, SMOKE_APPROVAL) or os.getenv("GITHUB_ACTIONS") != "true":
        raise ValueError("Live evaluation requires explicit approval and GitHub Actions")
    if os.getenv("PYTHON_DOTENV_DISABLED") != "1":
        raise ValueError("Disable local dotenv loading before evaluation")
    if not all(os.getenv(key) for key in ("PINECONE_API_KEY", "PINECONE_INDEX_HOST", "GROQ_API_KEY")):
        raise ValueError("Fresh-account Pinecone and Groq Actions secrets are required")
    if os.getenv("EMBEDDING_PROVIDER") != "pinecone" or os.getenv("RERANKER_MODE") != "off":
        raise ValueError("Evaluation must use hosted embeddings with the local reranker off")
    if os.getenv("PINECONE_EMBED_MODEL") != "llama-text-embed-v2" or os.getenv("PINECONE_EMBED_DIMENSION") != "768":
        raise ValueError("Evaluation must use the launch embedding model and dimension")
    sys.path.extend([str(SERVER), str(SERVER / "rag")])
    metadata_path = SERVER / "rag/pipeline/vector_store/metadata.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    if not metadata or any(chunk.get("embedding_model") != "pinecone/llama-text-embed-v2"
                           or chunk.get("corpus_version") != "1" for chunk in metadata):
        raise ValueError("The verified Phase 2 metadata artifact must be installed first")
    ingestion = json.loads(metadata_path.with_name("ingestion-result.json").read_text(encoding="utf-8"))
    if ingestion.get("pinecone_count") != len(metadata) or ingestion.get("chunks") != len(metadata):
        raise ValueError("The ingestion artifact must have a verified matching index count")
    from rag import AURA
    from launch_evidence import capture_turn
    aura = AURA()
    def ask(question, history, summary, conversation_id):
        with capture_turn() as evidence:
            try:
                result = aura.ask(question, history=history, summary=summary,
                                  identity={"role": "guest", "erp_id": conversation_id})
            except Exception:
                result = {"status": "failed"}
        return {**result, "evaluation_evidence": evidence}
    return ask


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--smoke", action="store_true", help="Only the first three single questions, once")
    parser.add_argument("--approval", default="")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    try:
        if preview(fixture)["planned_chat_turns"] != 180:
            raise ValueError("The approved fixture must contain exactly 180 chat turns")
        if args.run:
            expected_approval = SMOKE_APPROVAL if args.smoke else APPROVAL
            if args.approval != expected_approval:
                raise ValueError("Approval must match the requested evaluation budget")
            report = run_fixture(fixture, live_ask(args.approval), max_turns=3 if args.smoke else None)
            report["mode"] = "smoke" if args.smoke else "baseline"
            report["model"] = os.getenv("GROQ_MODEL", "")
        else:
            report = preview(fixture)
    except Exception as exc:
        print(f"Evaluation stopped ({type(exc).__name__})")
        return 1
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key not in {"records", "agreement_by_turn"}}))
    return int(args.run and not report["budget_complete"])


if __name__ == "__main__":
    raise SystemExit(main())
