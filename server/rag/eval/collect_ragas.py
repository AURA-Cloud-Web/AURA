"""Collect public-document RAG samples from AURA's existing evaluation CSV."""
import argparse
import csv
import json
import re
from pathlib import Path


def collect(rows, pipeline, generator):
    for row in rows:
        question, reference = row.get("Question", "").strip(), row.get("Expected Answer", "").strip()
        if not question or not reference:
            raise ValueError("CSV requires nonempty Question and Expected Answer columns")
        evidence = pipeline.get_context(question, user_role="public", standalone=True)
        answer = generator.generate(query=question, context=evidence["context"],
                                    plan=evidence["plan"], profile={"role": "guest"})
        # Evaluate exactly the bounded text handed to generation, not the larger
        # candidate pool, which could make recall look better than it was.
        contexts = re.findall(r"<doc\b[^>]*>\s*(.*?)\s*</doc>", evidence["context"], re.DOTALL)
        yield dict(user_input=question, response=answer, retrieved_contexts=contexts,
                   reference=reference)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=20)
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("--limit must be positive")
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    from pipeline.retrieval.retrieval_pipeline import RetrievalPipeline
    from pipeline.generation.answer_generator import AnswerGenerator
    from pipeline.observability import trace_request
    from itertools import islice
    with args.input.open() as source, args.output.open("x") as target, trace_request():
        rows = islice(csv.DictReader(source), args.limit)
        for sample in collect(rows, RetrievalPipeline(), AnswerGenerator()):
            target.write(json.dumps(sample, ensure_ascii=False) + "\n")
            target.flush()


if __name__ == "__main__":
    main()
