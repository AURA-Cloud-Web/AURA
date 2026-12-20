"""Content-free contracts for the shared inference router and profiler."""
from dataclasses import dataclass
from enum import Enum


class TaskType(str, Enum):
    UTILITY = "utility"
    GENERATION = "generation"
    SAFETY = "safety"
    UNDERSTANDING = "understanding"
    PLANNING = "planning"
    VALIDATION = "validation"
    CORRECTION = "correction"
    RECOVERY = "recovery"
    EMBEDDING = "embedding"
    RERANKING = "reranking"


class DataClass(str, Enum):
    PUBLIC = "public"
    RESTRICTED = "restricted"


@dataclass(frozen=True)
class InferenceTask:
    kind: TaskType
    data_class: DataClass = DataClass.RESTRICTED
    complexity: int = 1
    language: str = ""


@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_input_tokens: int | None = None

    @classmethod
    def from_response(cls, response):
        usage = getattr(response, "usage", None)

        def count(obj, name):
            value = getattr(obj, name, None)
            return value if type(value) is int and value >= 0 else None

        return cls(
            count(usage, "prompt_tokens"),
            count(usage, "completion_tokens"),
            count(getattr(usage, "prompt_tokens_details", None), "cached_tokens"),
        )
