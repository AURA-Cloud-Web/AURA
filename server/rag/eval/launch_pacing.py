"""Conservative admission limits for evaluation calls, never application traffic."""

from collections import deque
import json
import math
import threading
import time


class EvaluationBudgetExceeded(RuntimeError):
    def __init__(self, estimated_tokens, limit, reason):
        super().__init__("Evaluation token reservation exceeds its configured budget")
        self.estimated_tokens, self.limit, self.reason = estimated_tokens, limit, reason


class ProviderPacer:
    def __init__(self, tokens_per_minute=6000, batch_tokens=40000, min_interval=3,
                 clock=time.monotonic, sleep=time.sleep, max_request_tokens=7500):
        self.tokens_per_minute = tokens_per_minute
        self.batch_tokens = batch_tokens
        self.min_interval = min_interval
        self.max_request_tokens = max(tokens_per_minute, max_request_tokens)
        self.clock, self.sleep = clock, sleep
        self.events = deque()
        self.reserved_tokens = 0
        self.lock = threading.Lock()

    def before_call(self, kwargs):
        # Reservation includes output/reasoning allowance. It is a heuristic,
        # not a provider tokenizer or a claim about billed tokens.
        prompt = json.dumps(kwargs.get("messages", []), ensure_ascii=False, default=str)
        output = kwargs.get("max_completion_tokens") or kwargs.get("max_tokens") or 1024
        estimate = math.ceil(len(prompt) / 3) + output + 128
        with self.lock:
            if estimate > self.max_request_tokens:
                raise EvaluationBudgetExceeded(estimate, self.max_request_tokens, "request_ceiling")
            if self.reserved_tokens + estimate > self.batch_tokens:
                raise EvaluationBudgetExceeded(estimate, self.batch_tokens - self.reserved_tokens, "batch_budget")
            while True:
                now = self.clock()
                while self.events and now - self.events[0][0] >= 60:
                    self.events.popleft()
                wait = max(0, self.events[-1][0] + self.min_interval - now) if self.events else 0
                # A larger request can use an otherwise empty minute. The next
                # call waits for it to leave the window before normal admission.
                window_budget = max(self.tokens_per_minute, estimate)
                if sum(tokens for _, tokens in self.events) + estimate > window_budget:
                    wait = max(wait, self.events[0][0] + 60 - now)
                if not wait:
                    break
                self.sleep(wait)
            self.events.append((self.clock(), estimate))
            self.reserved_tokens += estimate
            return estimate
