"""Node 2 orchestrator: deterministic processing only, with no model/API calls."""
from __future__ import annotations

import threading
import time
import re
from dataclasses import dataclass, field

from .alias_resolver import AliasResolver
from .constraint_extractor import extract_constraints
from .input_validator import validate_input
from .provenance import source_records
from .schemas import InputEnvelope, ProcessedQuery
from .span_detector import detect_spans
from .unicode_policy import build_text_views
from .preservation_validator import validate_preservation


@dataclass
class ProcessingMetrics:
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    requests: int = 0
    validation_errors: int = 0
    degraded: int = 0
    latency_total_ms: float = 0.0

    def record(self, latency_ms: float, *, validation_error: bool = False, degraded: bool = False) -> None:
        with self._lock:
            self.requests += 1
            self.validation_errors += int(validation_error)
            self.degraded += int(degraded)
            self.latency_total_ms += latency_ms

    def snapshot(self) -> dict:
        with self._lock:
            return {"requests": self.requests, "validation_errors": self.validation_errors,
                    "degraded": self.degraded, "latency_total_ms": round(self.latency_total_ms, 3)}


_METRICS = ProcessingMetrics()


class InputProcessor:
    def __init__(self, alias_resolver: AliasResolver | None = None, metrics: ProcessingMetrics | None = None):
        self.alias_resolver = alias_resolver or AliasResolver()
        self.metrics = metrics or _METRICS

    def process(self, value: InputEnvelope | dict) -> ProcessedQuery:
        started = time.perf_counter()
        try:
            envelope = validate_input(value)
            raw = envelope.query
            model_text, match_text, offsets, norm_log, scripts = build_text_views(raw)
            spans = detect_spans(model_text, offsets, raw, match_text=match_text)
            aliases = self.alias_resolver.resolve(model_text, offsets)
            constraints, ambiguity = extract_constraints(model_text, offsets, raw)
            for span in spans:
                if span.kind == "date" and re.fullmatch(r"\d{1,2}[/-]\d{1,2}[/-]\d{2,4}", span.text):
                    parts = re.split(r"[/-]", span.text)
                    if len(parts) == 3 and int(parts[0]) <= 12 and int(parts[1]) <= 12:
                        ambiguity = (*ambiguity, "ambiguous_numeric_date")
                if span.kind == "relative_time" and span.text.casefold() in {"tomorrow", "yesterday"}:
                    ambiguity = (*ambiguity, "relative_time_requires_reference_date")
                if span.kind == "relative_time" and span.text.casefold() == "kal":
                    ambiguity = (*ambiguity, "ambiguous_code_mixed_temporal")
            preserved, preserve_flags = validate_preservation(raw, model_text, spans)
            degraded = not preserved
            if degraded:
                # Fail closed to the untouched user text; never emit a lossy rewrite.
                model_text = raw
                norm_log = (*norm_log, "safe_fallback_raw_model_text")
            diagnostics = (*preserve_flags, *(f"ambiguous_alias:{a.surface}" for a in aliases if a.confidence == "ambiguous"))
            elapsed = (time.perf_counter() - started) * 1000
            self.metrics.record(elapsed, degraded=degraded)
            return ProcessedQuery(
                raw_query=raw,
                model_text=model_text,
                match_text=match_text,
                protected_spans=spans,
                aliases=aliases,
                constraints=constraints,
                ambiguity_flags=tuple(sorted(set((*ambiguity, *(f"ambiguous_alias:{a.surface}" for a in aliases if a.confidence == "ambiguous"))))),
                source_provenance=source_records(envelope),
                detected_scripts=scripts,
                offset_map=offsets,
                normalization_log=norm_log,
                degraded=degraded,
                processing_latency_ms=round(elapsed, 3),
                diagnostics=tuple(diagnostics),
            )
        except Exception as exc:
            elapsed = (time.perf_counter() - started) * 1000
            from .schemas import InputValidationError
            self.metrics.record(elapsed, validation_error=isinstance(exc, InputValidationError))
            raise


def process_input(value: InputEnvelope | dict) -> ProcessedQuery:
    """Convenience API for the deterministic input-processing node."""
    return InputProcessor().process(value)


def input_processing_metrics() -> dict:
    return _METRICS.snapshot()
