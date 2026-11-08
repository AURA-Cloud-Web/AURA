"""Evaluate recorded, authorized RAG evidence with Ragas and AURA's LLM router.

Usage: PYTHONPATH=server:server/rag python -m eval.run_ragas samples.jsonl --output report.json
Use --validate-only to check a dataset without making any model calls.
"""
import argparse
import json
import math
import os
from pathlib import Path

os.environ.setdefault("RAGAS_DO_NOT_TRACK", "true")


def load_samples(path):
    from ragas import SingleTurnSample
    samples = []
    for line_number, line in enumerate(Path(path).read_text().splitlines(), 1):
        if not line.strip():
            continue
        try:
            data = json.loads(line)
            for key in ("user_input", "response", "reference"):
                if not isinstance(data.get(key), str) or not data[key].strip():
                    raise ValueError(f"{key} is required")
            contexts = data.get("retrieved_contexts")
            if not isinstance(contexts, list) or any(not isinstance(c, str) for c in contexts):
                raise ValueError("retrieved_contexts must be a list of strings")
            samples.append(SingleTurnSample(**data))
        except Exception as exc:
            raise ValueError(f"Invalid evaluation sample on line {line_number}") from exc
    if not samples:
        raise ValueError("Evaluation dataset is empty")
    return samples


def evaluate_samples(samples):
    from ragas import EvaluationDataset, evaluate
    from ragas.llms import LangchainLLMWrapper
    from ragas.metrics import (Faithfulness, FactualCorrectness,
                               LLMContextPrecisionWithReference, LLMContextRecall)
    from ragas.run_config import RunConfig
    from pipeline.langchain_runtime import AuraChatModel
    from pipeline.observability import trace_request

    with trace_request():
        result = evaluate(
            EvaluationDataset(samples=samples),
            metrics=[Faithfulness(), LLMContextPrecisionWithReference(),
                     LLMContextRecall(), FactualCorrectness()],
            llm=LangchainLLMWrapper(AuraChatModel(max_tokens=2048)),
            run_config=RunConfig(timeout=120, max_retries=1, max_workers=2),
            raise_exceptions=True, show_progress=True,
        )
    scores = [{k: float(v) if math.isfinite(float(v)) else None for k, v in row.items()}
              for row in result.scores]
    means = {}
    for key in scores[0]:
        values = [row[key] for row in scores if row[key] is not None]
        means[key] = sum(values) / len(values) if values else None
    return {"sample_count": len(samples), "means": means, "scores": scores,
            "note": "Model-judged metrics; compare on the same dataset and judge configuration."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--output", type=Path, default=Path("ragas-report.json"))
    parser.add_argument("--validate-only", action="store_true")
    args = parser.parse_args()
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    samples = load_samples(args.input)
    if args.validate_only:
        print(f"Validated {len(samples)} samples; no evaluation calls made.")
        return
    report = evaluate_samples(samples)
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    print(f"Wrote {args.output}")


if __name__ == "__main__":
    main()
