"""Repeat the public-corpus launch fixture, carrying explicit follow-up history.

Defaults to a quota-free preview. Live execution belongs in Actions after owner
approval and ingestion; no deployment or production database is required.
"""

import argparse
from collections import defaultdict
import hashlib
import json
import os
from pathlib import Path
import subprocess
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
            "max_live_batch_turns": 6, "max_smoke_turns": 3,
            "embedding_calls": 0, "llm_calls": 0}


def source_hit(sources, expected):
    if not expected:
        return None
    def key(url):
        parsed = urlsplit(url or "")
        return (parsed.netloc.lower().removeprefix("www."), parsed.path.rstrip("/"), parsed.query, parsed.fragment)
    return any(key(source.get("url", "") if isinstance(source, dict) else str(source)) == key(expected)
               for source in sources)


def fixture_fingerprint(fixture):
    return hashlib.sha256(json.dumps(fixture, sort_keys=True).encode()).hexdigest()


def evaluation_signature(mode):
    # Git tree IDs avoid reading model artifacts or any environment file.
    trees = subprocess.check_output([
        "git", "rev-parse", "HEAD:server/rag/pipeline", "HEAD:server/rag/rag.py",
        "HEAD:server/rag/eval", "HEAD:.github/workflows/evaluate-corpus.yml", "HEAD:data",
    ], text=True, cwd=SERVER.parent).splitlines()
    settings = {key: os.getenv(key, "") for key in (
        "GROQ_MODEL", "PINECONE_EMBED_MODEL", "PINECONE_EMBED_DIMENSION",
        "AURA_CORPUS_VERSION", "AURA_UNICODE_CITATIONS",
        "AURA_EVAL_INGESTION_RUN_ID",
        "AURA_UNIFIED_PLANNER", "GROQ_UTILITY_MODEL", "RERANKER_MODE",
        "AURA_RAG_QUALITY_GUARDS", "AURA_RAG_RELAX_QUESTION_WORDS",
        "AURA_RAG_BORDERLINE_EVIDENCE", "AURA_RAG_RESCUE_RANKED_EVIDENCE", "AURA_RAG_PROGRAMME_NAMES", "LLM_GEMINI_SAMPLING_PARAMS",
        "AURA_MIN_RELEVANCE_SCORE", "AURA_FOLDER_RRF_BOOST", "AURA_MULTI_PER_QUESTION_TOP_K",
        "AURA_GTE_EVIDENCE_RESCUE", "AURA_GTE_PROMOTION_SCORE", "AURA_GTE_LOOSE_SCORE", "AURA_GTE_PARALLEL",
        "BGE_LAMBDA_MAX_PASSAGES", "BGE_LAMBDA_MAX_CHARS",
    )}
    return hashlib.sha256(json.dumps([mode, trees, settings], sort_keys=True).encode()).hexdigest()


def save_report(path, report):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def run_fixture(fixture, ask, interval=20, sleep=time.sleep, max_turns=None,
                checkpoint=None, save=None, signature="offline", stop_on_rate_limit=False):
    schedule = [(repeat, group_id, turn, case)
                for repeat in range(fixture["repeats"])
                for group_id, turns in groups(fixture) for turn, case in enumerate(turns)]
    planned = len(schedule)
    limit = planned if max_turns is None else max_turns
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= planned:
        raise ValueError("Requested turns must be within the fixture budget")
    fingerprint = fixture_fingerprint(fixture)
    if checkpoint and (checkpoint.get("schema_version") != 1
                       or checkpoint.get("fixture_sha256") != fingerprint
                       or checkpoint.get("configuration_signature") != signature):
        raise ValueError("Checkpoint fixture or configuration does not match")
    records = list(checkpoint["records"]) if checkpoint else []
    scored = [record for record in records if "quality" in record]
    expected = [(repeat, group, turn) for repeat, group, turn, _ in schedule[:len(scored)]]
    actual = [(record["repeat"], record["group"], record["turn"]) for record in scored]
    if actual != expected or len(scored) > planned:
        raise ValueError("Checkpoint does not contain the completed fixture prefix")
    for record, (_, _, _, case) in zip(scored, schedule):
        if (record.get("question") != case["question"]
                or record["quality"] != score_answer(case["expected_answer"], record["answer"])
                or record["source_hit"] != source_hit(record.get("sources") or [], case.get("expected_source", ""))):
            raise ValueError("Checkpoint answer or score does not match the fixture")
    run_id = checkpoint["run_id"] if checkpoint else uuid.uuid4().hex[:12]
    initial_completed = len(scored)
    requested = min(limit, planned - initial_completed)
    attempted = 0
    pause_reason = None
    inflight = None

    def report():
        successful = [record for record in records if "quality" in record]
        answers = defaultdict(list)
        for record in successful:
            answers[f"{record['group']}:{record['turn']}"].append(record["answer"])
        agreement = {key: consistency(values) if len(values) == fixture["repeats"] else 0.0
                     for key, values in answers.items()}
        citations = [record["source_hit"] for record in successful if record["source_hit"] is not None]
        batch_completed = len(successful) - initial_completed
        return {"schema_version": 1, "run_id": run_id, "fixture_sha256": fingerprint,
                "configuration_signature": signature, "inflight": inflight,
                "complete": len(successful) == planned, "planned_chat_turns": planned,
                "requested_chat_turns": requested, "completed_chat_turns": len(successful),
                "batch_completed_chat_turns": batch_completed, "batch_attempted_chat_turns": attempted,
                "budget_complete": batch_completed == requested, "pause_reason": pause_reason,
                "answer_accuracy": sum(bool(record["quality"]["correct"]) for record in successful) / len(successful) if successful else 0.0,
                "source_hit_rate": sum(citations) / len(citations) if citations else 0.0,
                "consistency": sum(agreement.values()) / len(agreement) if agreement else 0.0,
                "scoring_note": "Offline lexical answer/number checks and source matching; no judge model. Public guest baseline only.",
                "agreement_by_turn": agreement, "records": records}

    def persist():
        snapshot = report()
        if save:
            save(snapshot)
        return snapshot

    # A killed runner may have completed a provider call but not saved its
    # answer. Preserve that uncertainty; retry only that unanswered turn.
    if checkpoint and checkpoint.get("inflight"):
        pending = checkpoint["inflight"]
        if initial_completed == planned or (pending.get("repeat"), pending.get("group"), pending.get("turn")) != schedule[initial_completed][:3]:
            raise ValueError("Checkpoint interrupted turn does not match the next question")
        records.append({**checkpoint["inflight"], "error_type": "InterruptedTurn", "evidence": {}, "sources": []})
    persist()
    for repeat, group_id, turn_index, case in schedule[initial_completed:initial_completed + requested]:
        previous = [record for record in scored if record["repeat"] == repeat and record["group"] == group_id]
        history = [message for record in previous for message in (
            {"role": "user", "content": record["question"]},
            {"role": "assistant", "content": record["answer"]})]
        summary = previous[-1].get("summary_after", "") if previous else ""
        if attempted and interval:
            sleep(interval)
        attempted += 1
        inflight = {"group": group_id, "repeat": repeat, "turn": turn_index,
                    "execution_run_id": os.getenv("GITHUB_RUN_ID", "offline")}
        persist()
        result = {}
        try:
            result = ask(question=case["question"], history=history, summary=summary,
                         conversation_id=f"eval-{run_id}-{repeat}-{group_id}")
            if result.get("status") == "failed" or not result.get("answer"):
                raise RuntimeError("Pipeline returned a failed answer")
        except Exception as exc:
            record = {**inflight, "error_type": type(exc).__name__}
            pause_reason = "pipeline_failure"
        else:
            record = {**inflight, "question": case["question"], "answer": result["answer"],
                      "quality": score_answer(case["expected_answer"], result["answer"]),
                      "source_hit": source_hit(result.get("sources") or [], case.get("expected_source", "")),
                      "summary_after": result.get("summary") or summary}
            scored.append(record)
        record.update(sources=source_records(result.get("sources") or []), evidence=result.get("evaluation_evidence", {}))
        records.append(record)
        inflight = None
        calls = record["evidence"].get("provider_calls", [])
        if stop_on_rate_limit and any(call.get("status") == 429 for call in calls):
            pause_reason = "provider_rate_limit"
        if any(call.get("error_type") == "EvaluationBudgetExceeded" for call in calls):
            pause_reason = "token_reservation_limit"
        persist()
        if pause_reason:
            break
    if not pause_reason and len(scored) < planned:
        pause_reason = "batch_limit"
    return persist()


def live_ask(approval):
    if approval not in (APPROVAL, SMOKE_APPROVAL) or os.getenv("GITHUB_ACTIONS") != "true":
        raise ValueError("Live evaluation requires explicit approval and GitHub Actions")
    if os.getenv("PYTHON_DOTENV_DISABLED") != "1":
        raise ValueError("Disable local dotenv loading before evaluation")
    if not all(os.getenv(key) for key in ("PINECONE_API_KEY", "PINECONE_INDEX_HOST", "GROQ_API_KEY")):
        raise ValueError("Fresh-account Pinecone and Groq Actions secrets are required")
    unified = os.getenv("AURA_UNIFIED_PLANNER", "false").lower() == "true"
    expected_reranker = "pinecone" if unified else "off"
    if os.getenv("EMBEDDING_PROVIDER") != "pinecone" or os.getenv("RERANKER_MODE") != expected_reranker:
        raise ValueError("Evaluation requires hosted embeddings and the selected route's reranker mode")
    if os.getenv("PINECONE_EMBED_MODEL") != "llama-text-embed-v2" or os.getenv("PINECONE_EMBED_DIMENSION") != "768":
        raise ValueError("Evaluation must use the launch embedding model and dimension")
    sys.path.extend([str(SERVER), str(SERVER / "rag")])
    metadata_path = SERVER / "rag/pipeline/vector_store/metadata.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    ingestion = json.loads(metadata_path.with_name("ingestion-result.json").read_text(encoding="utf-8"))
    corpus_version = ingestion.get("corpus_version")
    if not metadata or any(chunk.get("embedding_model") != "pinecone/llama-text-embed-v2"
                           or not corpus_version or chunk.get("corpus_version") != corpus_version for chunk in metadata):
        raise ValueError("The verified matching ingestion metadata must be installed first")
    if ingestion.get("pinecone_count") != len(metadata) or ingestion.get("chunks") != len(metadata):
        raise ValueError("The ingestion artifact must have a verified matching index count")
    if unified:
        from pipeline.retrieval.artifacts import require_bundle
        manifest = require_bundle()
        if manifest.get("chunk_count") != len(metadata) or manifest.get("corpus_version") != corpus_version:
            raise ValueError("Unified evaluation requires the matching ingestion manifest")
    os.environ["AURA_CORPUS_VERSION"] = corpus_version
    from rag import AURA
    from launch_evidence import capture_turn
    from launch_pacing import ProviderPacer
    pacer = ProviderPacer()
    aura = AURA()
    def ask(question, history, summary, conversation_id):
        with capture_turn(pacer) as evidence:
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
    parser.add_argument("--resume", type=Path, help="Matching checkpoint from a previous approved batch")
    parser.add_argument("--approval", default="")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    try:
        if preview(fixture)["planned_chat_turns"] != 180:
            raise ValueError("The approved fixture must contain exactly 180 chat turns")
        if args.run:
            if args.smoke and args.resume:
                raise ValueError("Smoke always evaluates the first three questions once; it cannot resume a baseline")
            expected_approval = SMOKE_APPROVAL if args.smoke else APPROVAL
            if args.approval != expected_approval:
                raise ValueError("Approval must match the requested evaluation budget")
            mode = "smoke" if args.smoke else "baseline"
            checkpoint = json.loads(args.resume.read_text(encoding="utf-8")) if args.resume else None
            ask = live_ask(args.approval)
            signature = evaluation_signature(mode)
            report = run_fixture(fixture, ask, max_turns=3 if args.smoke else 6,
                                 checkpoint=checkpoint, signature=signature, stop_on_rate_limit=True,
                                 save=lambda snapshot: save_report(args.output, {**snapshot, "mode": mode,
                                                                              "model": os.getenv("GROQ_MODEL", "")}))
            report["mode"] = "smoke" if args.smoke else "baseline"
            report["model"] = os.getenv("GROQ_MODEL", "")
            report["implementation"] = os.getenv("GITHUB_SHA", "")
        else:
            report = preview(fixture)
    except Exception as exc:
        print(f"Evaluation stopped ({type(exc).__name__})")
        return 1
    save_report(args.output, report)
    print(json.dumps({key: value for key, value in report.items() if key not in {"records", "agreement_by_turn"}}))
    return int(args.run and report.get("pause_reason") == "pipeline_failure")


if __name__ == "__main__":
    raise SystemExit(main())
