"""Conservative admission limits for evaluation calls, never application traffic."""

from collections import deque
import json
import math
import threading
import time


class EvaluationBudgetExceeded(RuntimeError):
    pass


class ProviderPacer:
    def __init__(self, tokens_per_minute=6000, batch_tokens=40000, min_interval=3,
                 clock=time.monotonic, sleep=time.sleep):
        self.tokens_per_minute = tokens_per_minute
        self.batch_tokens = batch_tokens
        self.min_interval = min_interval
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
            if estimate > self.tokens_per_minute or self.reserved_tokens + estimate > self.batch_tokens:
                raise EvaluationBudgetExceeded("Evaluation token reservation exceeds its configured budget")
            while True:
                now = self.clock()
                while self.events and now - self.events[0][0] >= 60:
                    self.events.popleft()
                wait = max(0, self.events[-1][0] + self.min_interval - now) if self.events else 0
                if sum(tokens for _, tokens in self.events) + estimate > self.tokens_per_minute:
                    wait = max(wait, self.events[0][0] + 60 - now)
                if not wait:
                    break
                self.sleep(wait)
            self.events.append((self.clock(), estimate))
            self.reserved_tokens += estimate
