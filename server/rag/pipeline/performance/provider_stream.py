"""Hold the provider lease through consumption and release it on every exit."""
from pipeline.model_call_budget import remaining_seconds

from .contracts import TokenUsage
from .profiling import current_trace


class MeteredStream:
    def __init__(self, stream, release, settle):
        self._stream = stream
        self._iterator = None
        self._prefix = []
        self._release = release
        self._settle = settle
        self._usage = TokenUsage()
        self._trace = current_trace()
        self._closed = False
        self._usage_callback = None

    def prime(self):
        """Buffer the opening events until usable output, before exposing any text."""
        buffered = []
        for chunk in self:
            buffered.append(chunk)
            for choice in getattr(chunk, "choices", ()) or ():
                delta = getattr(choice, "delta", None)
                if ((getattr(delta, "content", None) or "").strip() or getattr(delta, "tool_calls", None)
                        or getattr(delta, "refusal", None) or getattr(choice, "finish_reason", None) == "content_filter"):
                    self._prefix = buffered[::-1]
                    return True
            if len(buffered) >= 128:
                self.close()
                break
        return False

    def __iter__(self):
        return self

    def __next__(self):
        if self._closed:
            raise StopIteration
        try:
            remaining_seconds()
            if self._prefix:
                return self._prefix.pop()
            if self._iterator is None:
                self._iterator = iter(self._stream)
            chunk = next(self._iterator)
            remaining_seconds()
            if getattr(chunk, "usage", None) is not None:
                parsed = TokenUsage.from_response(chunk)
                if parsed.input_tokens is not None or parsed.output_tokens is not None:
                    self._usage = parsed
            if self._trace is not None and any(
                getattr(getattr(choice, "delta", None), "content", None)
                for choice in getattr(chunk, "choices", ()) or ()
            ):
                self._trace.mark_model()
                self._trace = None
            return chunk
        except BaseException:
            self.close()
            raise

    def on_usage(self, callback):
        self._usage_callback = callback

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            close = getattr(self._stream, "close", None)
            if close is not None:
                close()
        finally:
            try:
                self._settle(self._usage)
            finally:
                self._release()
                if self._usage_callback is not None:
                    self._usage_callback(self._usage)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
