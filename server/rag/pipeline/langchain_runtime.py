"""LangChain interfaces backed by AURA's provider and key failover policy."""
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, convert_to_openai_messages
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableLambda


class AuraChatModel(BaseChatModel):
    max_tokens: int = 400
    temperature: float = 0.0

    @property
    def _llm_type(self):
        return "aura-routed-chat"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        from pipeline.inference_router import InferenceRouter

        def call(client):
            params = dict(
                model=InferenceRouter.model_name(),
                messages=convert_to_openai_messages(messages),
                temperature=self.temperature,
                max_tokens=self.max_tokens,
                extra_body=InferenceRouter.minimal_reasoning(),
            )
            if stop:
                params["stop"] = stop
            return client.chat.completions.create(**params)

        response = InferenceRouter.call_with_rotation(call, max_retries=2, utility=True)
        usage = getattr(response, "usage", None)
        usage_metadata = None
        if usage and isinstance(getattr(usage, "total_tokens", None), int):
            usage_metadata = dict(input_tokens=usage.prompt_tokens,
                                  output_tokens=usage.completion_tokens,
                                  total_tokens=usage.total_tokens)
        message = AIMessage(content=response.choices[0].message.content or "",
                            usage_metadata=usage_metadata)
        reason = getattr(response.choices[0], "finish_reason", None)
        return ChatResult(generations=[ChatGeneration(
            message=message, generation_info={"finish_reason": reason} if isinstance(reason, str) else None,
        )])


def invoke_provider(fn, client):
    """Adapt existing tool/stream SDK call sites without changing their contracts.

    The client (which holds credentials) is closed over, never a runnable input.
    New text chains use AuraChatModel; existing tool agents share this runnable.
    """
    chain = RunnableLambda(lambda _: {"response": fn(client)}, name="aura_provider_dispatch")
    return chain.invoke({})["response"]
