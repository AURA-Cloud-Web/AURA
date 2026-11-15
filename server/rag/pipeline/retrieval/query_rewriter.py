import logging
from dotenv import load_dotenv
from pipeline.inference_router import InferenceRouter
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.output_parsers import StrOutputParser
from pipeline.langchain_runtime import AuraChatModel
from pipeline.memory.history_window import history_messages

logger = logging.getLogger(__name__)

# Room for several questions; 120 tokens truncated multi-question rewrites.
_REWRITE_MAX_TOKENS = 300


class QueryRewriter:

    def __init__(self):
        load_dotenv()
        self.model = InferenceRouter.model_name()

    def rewrite(
        self,
        query,
        history=None,
        academic_scope=None,
    ):

        if not history:
            return query

        history_lines = []

        for turn in history_messages(history):
            history_lines.append(f"{turn['role']}: {turn['content']}")
        history_text = "\n".join(history_lines)

        scope_hint = ""
        if academic_scope is not None:
            scope_hint = (
                "Verified student context (use only to resolve references such as "
                "'my curriculum'; do not add it otherwise): "
                f"programme={academic_scope.programme_id}, "
                f"admission_year={academic_scope.admission_year}, "
                f"semester={academic_scope.current_semester}.\n\n"
            )

        prompt = f"""
You are the query rewriting component for AURA, the AI assistant for Dhirubhai Ambani University (DAU).

Rewrite the latest user question so it is fully self-contained.

Rules

- Resolve pronouns and references ("he", "it", "that program", "the second one",
  "what about M.Tech?") using only the conversation history.
- If the latest question starts a new topic, return it unchanged. Do not carry
  programmes, people or years from earlier turns into an unrelated question.
- Preserve the original intent exactly. Do not add, remove, or infer facts.
- Do not answer the question.

Output only the rewritten question, with no quotes, explanations or extra text.

{scope_hint}Conversation History:

{history_text}

Latest Question:

{query}
"""

        try:
            chain = (ChatPromptTemplate.from_template("{prompt}")
                     | AuraChatModel(max_tokens=_REWRITE_MAX_TOKENS) | StrOutputParser())
            rewritten = chain.invoke({"prompt": prompt}).strip().strip('"')
        except Exception as exc:
            from pipeline.query_diagnostics import record_degraded
            record_degraded('retrieval.rewrite_fallback')
            # A rewriter outage must not fail the request; the original
            # question still retrieves reasonably for most follow-ups.
            logger.warning("query rewrite failed; using original question: %s", exc)
            return query

        # Keep every line: a follow-up holding several questions is rewritten
        # as several lines, and taking only the first silently dropped the rest.
        rewritten = " ".join(
            line.strip() for line in rewritten.splitlines() if line.strip()
        )[:1200]
        if not rewritten:
            from pipeline.query_diagnostics import record_degraded
            record_degraded('retrieval.rewrite_empty')
        return rewritten or query
