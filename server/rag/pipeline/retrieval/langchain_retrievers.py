"""LangChain retrieval adapters, diversity selection and extractive CCR."""
import json
import logging
import os
from typing import Any

import numpy as np
from langchain_classic.retrievers import ContextualCompressionRetriever
from langchain_core.documents import BaseDocumentCompressor, Document
from langchain_core.output_parsers import JsonOutputParser
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.retrievers import BaseRetriever
from langchain_core.vectorstores.utils import maximal_marginal_relevance

from pipeline.langchain_runtime import AuraChatModel
from pipeline.prompts.retrieval import COMPRESS
from pipeline.retrieval.multi_query import enabled

logger = logging.getLogger(__name__)


def as_document(result):
    metadata = dict(result.get("metadata") or {})
    return Document(id=str(result["id"]), page_content=metadata.get("text", ""),
                    metadata={**metadata, "aura_result": result})


class HybridRetriever(BaseRetriever):
    backend: Any
    top_k: int = 30
    metadata_filter: dict | None = None
    allowed_roles: list[str] | None = None

    def _get_relevant_documents(self, query, *, run_manager):
        results = self.backend._retrieve(query, self.top_k, self.metadata_filter,
                                         self.allowed_roles)
        return [as_document(result) for result in results]


class CandidateRetriever(BaseRetriever):
    documents: list[Document]

    def _get_relevant_documents(self, query, *, run_manager):
        return self.documents


class ScopedSearchRetriever(BaseRetriever):
    search: Any

    def _get_relevant_documents(self, query, *, run_manager):
        return [as_document(result) for result in self.search(query)]


def diversify(query, candidates, backend, k):
    if not enabled("AURA_MMR_ENABLED") or len(candidates) <= k or k < 1:
        return candidates
    try:
        weight = float(os.getenv("AURA_MMR_LAMBDA", "0.7"))
        if not 0 <= weight <= 1:
            raise ValueError("AURA_MMR_LAMBDA must be in [0, 1]")
        vectors = backend.embed_documents([c.get("metadata", {}).get("text", "")
                                           for c in candidates])
        query_vector = backend.embed_query(query)
        if not vectors or query_vector is None:
            from pipeline.query_diagnostics import record_degraded
            record_degraded('retrieval.mmr_no_vectors')
            return candidates
        selected = maximal_marginal_relevance(np.asarray(query_vector), vectors,
                                               lambda_mult=weight, k=k)
        # MMR's relevance term is raw cosine, so without this it can drop the
        # chunk the cross-encoder and boosts ranked first.
        selected = [0] + [i for i in selected if i != 0][:k - 1]
        # Keep unselected candidates available for explicit document-title boosts.
        selected_set = set(selected)
        return [candidates[i] for i in selected] + [
            c for i, c in enumerate(candidates) if i not in selected_set]
    except Exception as exc:
        from pipeline.query_diagnostics import record_degraded
        record_degraded('retrieval.mmr_failed')
        logger.warning("MMR unavailable (%s); retaining rerank order", type(exc).__name__)
        return candidates


class EvidenceCompressor(BaseDocumentCompressor):
    """The model selects ranges; Python slices source text to prevent invention."""

    def compress_documents(self, documents, query, callbacks=None):
        docs = list(documents)
        # Bounded prompt, with untouched overflow evidence retained.
        selected, overflow, size = [], [], 0
        for doc in docs:
            if size + len(doc.page_content) > 24_000:
                overflow.append(doc)
            else:
                selected.append(doc)
                size += len(doc.page_content)
        if not selected:
            return docs
        numbered = {str(i): list(enumerate(doc.page_content.splitlines(), 1))
                    for i, doc in enumerate(selected)}
        chain = (ChatPromptTemplate.from_template(COMPRESS)
                 | AuraChatModel(max_tokens=800) | JsonOutputParser())
        try:
            ranges = chain.invoke({"question": query, "documents": json.dumps(numbered)},
                                  config={"callbacks": callbacks})
            if not isinstance(ranges, dict):
                from pipeline.query_diagnostics import record_degraded
                record_degraded('retrieval.compression_invalid')
                return docs
            result = []
            for i, doc in enumerate(selected):
                spans = ranges.get(str(i))
                lines = doc.page_content.splitlines()
                if not isinstance(spans, list):
                    from pipeline.query_diagnostics import record_degraded
                    record_degraded('retrieval.compression_missing_ranges')
                    result.append(doc)
                    continue
                if not spans:  # Explicitly irrelevant to this question.
                    continue
                valid = all(isinstance(pair, list) and len(pair) == 2
                            and all(type(n) is int for n in pair)
                            and 1 <= pair[0] <= pair[1] <= len(lines) for pair in spans)
                if not valid:
                    from pipeline.query_diagnostics import record_degraded
                    record_degraded('retrieval.compression_invalid_ranges')
                    result.append(doc)
                    continue
                indices = sorted({n for lo, hi in spans for n in range(lo - 1, hi)})
                text = "\n".join(lines[n] for n in indices)
                metadata = {**doc.metadata, "compressed_line_indices": [n + 1 for n in indices]}
                result.append(Document(id=doc.id, page_content=text, metadata=metadata))
            return result + overflow
        except Exception as exc:
            from pipeline.query_diagnostics import record_degraded
            record_degraded('retrieval.compression_failed')
            logger.warning("Context compression unavailable (%s)", type(exc).__name__)
            return docs


def compress_candidates(query, candidates):
    if not candidates or not enabled("AURA_COMPRESSION_ENABLED"):
        return candidates
    retriever = ContextualCompressionRetriever(
        base_retriever=CandidateRetriever(documents=[as_document(c) for c in candidates]),
        base_compressor=EvidenceCompressor(),
    )
    documents = retriever.invoke(query)
    results = []
    for doc in documents:
        original = doc.metadata["aura_result"]
        metadata = {k: v for k, v in doc.metadata.items() if k != "aura_result"}
        metadata["text"] = doc.page_content
        if "compressed_line_indices" in metadata:
            # ContextBuilder otherwise prefers the original expanded core and
            # would silently undo compression when fitting the token budget.
            for field in ("core_text", "context_before", "context_after"):
                metadata.pop(field, None)
        results.append({**original, "metadata": metadata})
    # Compression cannot erase the entire verified evidence pool on a model error.
    if not results:
        from pipeline.query_diagnostics import record_degraded
        record_degraded('retrieval.compression_empty_fallback')
    return results or candidates
