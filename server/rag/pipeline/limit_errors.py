"""Structured classification of LLM provider quota, key, and token limit errors.

Turns raw SDK/HTTP status failures into safe, user-facing explanations that
distinguish:
  1. Key / provider limits (RPM, TPD, RPD, exhausted key TPM, 429 quota, 401/403
     rejected keys) — actionable via Settings -> API keys.
  2. Token limits (input context overflow, single-request >TPM size overflow, 413
     payload too large, output max_tokens truncation) — explained by exact
     input/output/TPM numbers without falsely blaming the API key.

All extracted text is strictly restricted to parsed metrics and safe labels;
raw exception strings and credentials are never forwarded to clients.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from pipeline.exceptions import ContextLengthExceeded

_METRIC_LABELS = {
    "tpm": "Tokens Per Minute (TPM)",
    "rpm": "Requests Per Minute (RPM)",
    "tpd": "Tokens Per Day (TPD)",
    "rpd": "Requests Per Day (RPD)",
}

_STATUS_RE = re.compile(r"\b(?:status|error code)\s*:?\s*(\d{3})\b", re.IGNORECASE)
_LIMIT_RE = re.compile(r"\bLimit\s*:?\s*(\d+)\b", re.IGNORECASE)
_USED_RE = re.compile(r"\bUsed\s*:?\s*(\d+)\b", re.IGNORECASE)
_REQUESTED_RE = re.compile(r"\bRequested\s*:?\s*(\d+)\b", re.IGNORECASE)
_RETRY_IN_RE = re.compile(
    r"try again in\s+([0-9]+(?:\.[0-9]+)?\s*(?:ms|s|m|h|d)(?:\s*[0-9]+(?:\.[0-9]+)?\s*(?:ms|s|m|h|d))*)",
    re.IGNORECASE,
)
_OPENAI_CTX_RE = re.compile(
    r"maximum context length is (\d+) tokens.*?requested (\d+) tokens"
    r"(?: \((\d+) in the messages(?:, (\d+) in the completion)?\))?",
    re.IGNORECASE | re.DOTALL,
)
_GEMINI_CTX_RE = re.compile(
    r"input token count \((\d+)\) exceeds the maximum number of tokens(?: allowed \((\d+)\))?",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ProviderLimitInfo:
    category: str          # "token_limit" | "key_limit" | "auth_rejected"
    limit_kind: str        # e.g. "tpm_request_too_large" | "tpm" | "rpm" | "tpd" | "rpd" | "context_length" | "output_length" | "quota" | "auth_rejected" | "load_failed"
    provider: str = ""     # "groq" | "gemini" | ""
    source: str = ""       # "user" | "platform" | ""
    status_code: int | None = None
    limit: int | None = None
    used: int | None = None
    requested: int | None = None
    retry_after: str | None = None
    token_scope: str | None = None  # "input" | "output" | "total" | None
    reason: str = ""

    @property
    def groq_tpm(self) -> bool:
        return self.provider == "groq" and self.limit_kind in {"tpm", "tpm_request_too_large"}

    @property
    def needs_key_action(self) -> bool:
        """True when adding or updating an API key directly addresses the failure."""
        return self.category in ("key_limit", "auth_rejected")


def _provider_label(provider: str) -> str:
    return provider.capitalize() if provider else "LLM provider"


def _int_match(pattern: re.Pattern[str], text: str) -> int | None:
    m = pattern.search(text)
    if not m:
        return None
    try:
        return int(m.group(1))
    except ValueError:
        return None


def _extract_status(exc: BaseException, text: str) -> int | None:
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        return status
    resp = getattr(exc, "response", None)
    resp_status = getattr(resp, "status_code", None)
    if isinstance(resp_status, int):
        return resp_status
    m = _STATUS_RE.search(text)
    if m:
        try:
            return int(m.group(1))
        except ValueError:
            return None
    return None


def _extract_retry_after(exc: BaseException, text: str) -> str | None:
    m = _RETRY_IN_RE.search(text)
    if m:
        return m.group(1).strip()
    resp = getattr(exc, "response", None)
    headers = getattr(resp, "headers", None) or {}
    val = headers.get("retry-after") or headers.get("Retry-After")
    if val is None:
        return None
    val_str = str(val).strip()
    if not val_str:
        return None
    try:
        secs = float(val_str)
        if secs <= 0:
            return None
        return f"{int(secs)}s" if secs.is_integer() else f"{secs:.1f}s"
    except ValueError:
        return val_str[:32]


_DURATION_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(ms|s|m|h|d)", re.IGNORECASE)
_UNIT_SECONDS = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0, "d": 86400.0}


def retry_after_seconds(retry_after: str | None) -> float | None:
    """Seconds in a ProviderLimitInfo.retry_after such as "7m12.5s"."""
    parts = _DURATION_RE.findall(retry_after or "")
    return sum(float(n) * _UNIT_SECONDS[unit.lower()] for n, unit in parts) if parts else None


def _wait_until_gemini_day_ends() -> str:
    """Google counts daily quotas until midnight Pacific time."""
    now = datetime.now(ZoneInfo("America/Los_Angeles"))
    midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    seconds = (midnight.astimezone(timezone.utc) - now.astimezone(timezone.utc)).total_seconds()
    hours, minutes = divmod(max(1, math.ceil(seconds / 60)), 60)
    return f"{hours}h {minutes}m" if hours else f"{minutes}m"


def _gemini_quota(chain: list[BaseException]) -> tuple[str | None, int | None, str | None]:
    """(metric, limit, wait) from the error details Google sends with a 429.

    str(exc) can hold only the status, and Google names the quota differently from
    Groq (GenerateRequestsPerDayPerProjectPerModel-FreeTier). A used-up day also comes
    with a retryDelay of a few seconds, so the wait is taken from the clock instead.
    """
    violations: list[dict] = []
    wait = None
    for item in chain:
        body = getattr(item, "body", None)
        for part in body if isinstance(body, list) else [body]:
            error = part.get("error", part) if isinstance(part, dict) else None
            details = error.get("details") if isinstance(error, dict) else None
            for detail in details if isinstance(details, list) else []:
                if not isinstance(detail, dict):
                    continue
                found = detail.get("violations")
                violations += [v for v in found if isinstance(v, dict)] if isinstance(found, list) else []
                if seconds := retry_after_seconds(str(detail.get("retryDelay") or "")):
                    wait = f"{math.ceil(seconds)}s"
    by_metric = {}
    for violation in violations:
        quota = str(violation.get("quotaId") or "").lower()
        period = "d" if "perday" in quota else "m" if "perminute" in quota else None
        if period:
            by_metric.setdefault(("tp" if "token" in quota else "rp") + period, str(violation.get("quotaValue") or ""))
    for metric in ("rpd", "tpd", "rpm", "tpm"):
        if metric in by_metric:
            limit = int(by_metric[metric]) if by_metric[metric].isdecimal() else None
            return metric, limit, _wait_until_gemini_day_ends() if metric.endswith("d") else wait
    return None, None, wait


def _detect_rate_metric(text_lower: str) -> str | None:
    if "tokens per minute" in text_lower or "(tpm)" in text_lower or re.search(r"\btpm\b", text_lower):
        return "tpm"
    if "requests per minute" in text_lower or "(rpm)" in text_lower or re.search(r"\brpm\b", text_lower):
        return "rpm"
    if "tokens per day" in text_lower or "(tpd)" in text_lower or re.search(r"\btpd\b", text_lower):
        return "tpd"
    if "requests per day" in text_lower or "(rpd)" in text_lower or re.search(r"\brpd\b", text_lower):
        return "rpd"
    return None


def _format_counts(limit: int | None, used: int | None, requested: int | None) -> str:
    parts = []
    if limit is not None:
        parts.append(f"Limit: {limit:,}")
    if used is not None:
        parts.append(f"Used: {used:,}")
    if requested is not None:
        parts.append(f"Requested: {requested:,}")
    return f" ({', '.join(parts)})" if parts else ""


def _walk_exception_chain(exc: BaseException) -> list[BaseException]:
    seen: set[int] = set()
    chain: list[BaseException] = []
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        chain.append(cur)
        cur = getattr(cur, "__cause__", None) or getattr(cur, "__context__", None)
    return chain


def output_token_limit_info(
    max_tokens: int | None = None,
    *,
    produced_text: bool = True,
    provider: str = "",
) -> ProviderLimitInfo:
    """Build structured info when generation hits the completion/output cap."""
    cap = f" ({max_tokens:,} tokens)" if isinstance(max_tokens, int) and max_tokens > 0 else ""
    if produced_text:
        reason = (
            f"Output token limit reached{cap}: the answer was cut short before completing. "
            "Also check the cited sources below (click any citation for full details), "
            "or ask about one part at a time."
        )
    else:
        reason = (
            f"Output token limit reached{cap} before a visible answer could be produced. "
            "Try asking a narrower or simpler question."
        )
    return ProviderLimitInfo(
        category="token_limit",
        limit_kind="output_length",
        provider=provider,
        limit=max_tokens if isinstance(max_tokens, int) and max_tokens > 0 else None,
        token_scope="output",
        reason=reason,
    )


def classify_provider_error(
    exc: BaseException | None,
    *,
    provider: str = "",
    source: str = "",
) -> ProviderLimitInfo | None:
    """Classify a provider/token exception into a safe structured summary.

    Returns None when the exception does not represent a recognizable token,
    quota, rate-limit, or authentication failure.
    """
    if exc is None:
        return None

    for item in _walk_exception_chain(exc):
        if isinstance(item, ContextLengthExceeded):
            stats = item.stats or {}
            total_input = stats.get("total_input")
            max_len = stats.get("max_model_len")
            if isinstance(total_input, int) and isinstance(max_len, int) and max_len > 0:
                reason = (
                    f"Input token limit exceeded: your question, history, and retrieved context used "
                    f"{total_input:,} tokens against the {max_len:,}-token model limit. "
                    "Try a shorter question or start a new chat."
                )
            else:
                reason = (
                    "Input token limit exceeded: your question and retrieved context exceed what I can "
                    "process in one turn. Try a shorter question or start a new chat."
                )
            return ProviderLimitInfo(
                category="token_limit",
                limit_kind="context_length",
                provider=provider,
                source=source,
                limit=max_len if isinstance(max_len, int) else None,
                requested=total_input if isinstance(total_input, int) else None,
                token_scope="input",
                reason=reason,
            )

    # Walk chain from deepest cause up so the direct SDK APIStatusError takes
    # precedence over outer RAGPipelineError wrappers when inspecting status/headers.
    chain = list(reversed(_walk_exception_chain(exc)))
    combined_text = "\n".join(str(item or "") for item in chain)
    text_lower = combined_text.lower()

    status: int | None = None
    retry_after: str | None = None
    for item in chain:
        item_text = str(item or "")
        if status is None:
            status = _extract_status(item, item_text)
        if retry_after is None:
            retry_after = _extract_retry_after(item, item_text)

    # 1. Context-window 400/input rejections from OpenAI/vLLM/Gemini.
    if ctx_match := _OPENAI_CTX_RE.search(combined_text):
        max_len = int(ctx_match.group(1))
        requested = int(ctx_match.group(2))
        in_tok = int(ctx_match.group(3)) if ctx_match.group(3) else None
        out_tok = int(ctx_match.group(4)) if ctx_match.group(4) else None
        breakdown = ""
        if in_tok is not None and out_tok is not None:
            breakdown = f" ({in_tok:,} input + {out_tok:,} output budget)"
            scope = "input" if in_tok >= max_len else "total"
        elif in_tok is not None:
            breakdown = f" ({in_tok:,} input tokens)"
            scope = "input"
        else:
            scope = "total"
        return ProviderLimitInfo(
            category="token_limit",
            limit_kind="context_length",
            provider=provider,
            source=source,
            status_code=status,
            limit=max_len,
            requested=requested,
            token_scope=scope,
            reason=(
                f"Token limit exceeded ({scope}): requested {requested:,} tokens{breakdown}, "
                f"exceeding the {max_len:,}-token model context limit. "
                "Try a shorter question or start a new chat."
            ),
        )

    if gemini_ctx := _GEMINI_CTX_RE.search(combined_text):
        in_tok = int(gemini_ctx.group(1))
        max_len = int(gemini_ctx.group(2)) if gemini_ctx.group(2) else None
        cap_clause = f" (limit: {max_len:,} tokens)" if max_len else ""
        return ProviderLimitInfo(
            category="token_limit",
            limit_kind="context_length",
            provider=provider or "gemini",
            source=source,
            status_code=status,
            limit=max_len,
            requested=in_tok,
            token_scope="input",
            reason=(
                f"Input token limit exceeded: request contained {in_tok:,} input tokens{cap_clause}. "
                "Try a shorter question or start a new chat."
            ),
        )

    # Gemini's OpenAI-compatible endpoint can reject a key with HTTP 400
    # INVALID_ARGUMENT instead of the usual HTTP 401 or 403.
    gemini_key_rejected = False
    if provider == "gemini" and status == 400:
        # Some SDK versions expose only the HTTP status in str(exc), while
        # the provider's authentication reason remains in the response body.
        auth_text = text_lower + "\n" + "\n".join(
            str(getattr(item, "body", None) or "").lower() for item in chain
        )
        gemini_key_rejected = (
            "please pass a valid api key" in auth_text or "api_key_invalid" in auth_text
        )
    if status in (401, 403) or gemini_key_rejected:
        label = _provider_label(provider)
        return ProviderLimitInfo(
            category="auth_rejected",
            limit_kind="auth_rejected",
            provider=provider,
            source=source,
            status_code=status,
            reason=(
                f"Your saved {label} API key was rejected by the provider (HTTP {status}). "
                "Update it in Settings \u2192 API keys."
            ),
        )

    # 3. Rate limit / TPM / quota / request-too-large (429, 413, or explicit markers).
    metric = _detect_rate_metric(text_lower)
    limit = _int_match(_LIMIT_RE, combined_text)
    used = _int_match(_USED_RE, combined_text)
    requested = _int_match(_REQUESTED_RE, combined_text)
    if provider == "gemini" and status == 429:
        gemini_metric, gemini_limit, gemini_wait = _gemini_quota(chain)
        metric = gemini_metric or metric
        limit = gemini_limit or limit
        retry_after = gemini_wait or retry_after

    is_request_too_large = (
        status == 413
        or "request too large" in text_lower
        or "context_length_exceeded" in text_lower
        or "maximum context length" in text_lower
    )
    is_rate_or_quota = (
        status == 429
        or metric is not None
        or "rate limit" in text_lower
        or "too many requests" in text_lower
        or "resource_exhausted" in text_lower
        or "quota exceeded" in text_lower
        or "exceeded your current quota" in text_lower
    )

    if not is_request_too_large and not is_rate_or_quota:
        return None

    label = _provider_label(provider)

    # 3a. Single request exceeds the per-minute TPM cap or payload limit (pure token limit).
    single_request_overflow = is_request_too_large or (
        metric == "tpm"
        and limit is not None
        and requested is not None
        and requested > limit
    )
    if single_request_overflow:
        kind = "tpm_request_too_large" if metric == "tpm" else "request_too_large"
        if metric == "tpm" and limit is not None and requested is not None:
            reason = (
                f"Token limit exceeded ({label} TPM): this request needed {requested:,} input/total tokens, "
                f"which exceeds the {limit:,} tokens-per-minute limit. "
                "Try a narrower question or fewer parts."
            )
        elif metric == "tpm" and limit is not None:
            reason = (
                f"Token limit exceeded ({label} TPM): this request exceeded the {limit:,} "
                "tokens-per-minute limit. Try a narrower question or fewer parts."
            )
        elif provider:
            reason = (
                f"Input token limit exceeded ({label}): this request is too large for the model's "
                "token limit. Try a narrower question or start a new chat."
            )
        else:
            reason = (
                "Input token limit exceeded: this request is too large for the model's token limit. "
                "Try a narrower question or start a new chat."
            )
        return ProviderLimitInfo(
            category="token_limit",
            limit_kind=kind,
            provider=provider,
            source=source,
            status_code=status,
            limit=limit,
            used=used,
            requested=requested,
            retry_after=retry_after,
            token_scope="input",
            reason=reason,
        )

    # 3b. Provider / API key rate or quota exhaustion (key limit).
    if metric is not None:
        resolved_kind = metric
        metric_desc = _METRIC_LABELS[metric]
    elif "per_day" in text_lower or "per day" in text_lower or "daily" in text_lower:
        resolved_kind = "rpd"
        metric_desc = "daily quota"
    elif "per_minute" in text_lower or "per minute" in text_lower:
        resolved_kind = "rpm"
        metric_desc = "per-minute rate limit"
    elif "quota" in text_lower or "resource_exhausted" in text_lower:
        resolved_kind = "quota"
        metric_desc = "provider quota limit"
    else:
        resolved_kind = "rate_limit"
        metric_desc = "provider rate limit"

    counts = _format_counts(limit, used, requested)
    retry_clause = f" Retry in {retry_after}." if retry_after else ""
    if source == "user" and provider:
        reason = (
            f"Your {label} API key hit its {metric_desc}{counts}.{retry_clause} "
            "Try later or add/switch your API key in Settings."
        )
    elif provider:
        reason = (
            f"AURA's shared {label} service hit its {metric_desc}{counts}.{retry_clause} "
            "Try later or add your own API key in Settings."
        )
    else:
        reason = (
            f"The AI provider hit its {metric_desc}{counts}.{retry_clause} "
            "Try later or add an API key in Settings."
        )

    return ProviderLimitInfo(
        category="key_limit",
        limit_kind=resolved_kind,
        provider=provider,
        source=source,
        status_code=status,
        limit=limit,
        used=used,
        requested=requested,
        retry_after=retry_after,
        reason=reason,
    )


def classify_provider_failure_category(
    exc: BaseException | None,
    *,
    provider: str = "",
    source: str = "",
) -> str:
    """Classify any provider or inference exception into a granular operational taxonomy.

    Distinguishes:
      - authentication_failure (401/403)
      - rate_limit (429 / RPM / TPM / RPD / TPD / quota)
      - context_window_overflow (413 / context length exceeded)
      - token_budget_exhaustion (local token/cost budget)
      - unsupported_model (404 / model not found / decommissioned)
      - provider_timeout (timeout exceptions)
      - provider_unavailable (500/502/503/504 / connection errors)
      - malformed_response (JSONDecodeError / malformed provider payload)
      - invalid_request (400 / invalid parameters)
      - local_configuration_failure (missing API keys / invalid local registry)
    """
    if exc is None:
        return "provider_unavailable"

    import json as _json

    chain = list(reversed(_walk_exception_chain(exc)))
    combined = "\n".join(str(item or "") for item in chain)
    lower = combined.lower()

    for item in chain:
        cls_name = type(item).__name__
        if isinstance(item, TimeoutError) or "timeout" in cls_name.lower():
            return "provider_timeout"
        if isinstance(item, _json.JSONDecodeError) or "malformed" in str(item).lower():
            return "malformed_response"

    if "token budget" in lower or "cost budget" in lower:
        return "token_budget_exhaustion"

    if "no llm providers configured" in lower or "model capability registry is invalid" in lower:
        return "local_configuration_failure"

    info = classify_provider_error(exc, provider=provider, source=source)
    if info is not None:
        if info.category == "auth_rejected":
            return "authentication_failure"
        if info.category == "token_limit":
            return "context_window_overflow"
        if info.category == "key_limit":
            return "rate_limit"

    status: int | None = None
    for item in chain:
        status = _extract_status(item, str(item or ""))
        if status is not None:
            break

    if status == 404 or "model_not_found" in lower or "model does not exist" in lower or "decommissioned" in lower:
        return "unsupported_model"
    if status == 400 or "invalid_request" in lower:
        return "invalid_request"
    if status in (500, 502, 503, 504):
        return "provider_unavailable"
    if "timed out" in lower or "timeout" in lower:
        return "provider_timeout"
    return "provider_unavailable"
