"""Builds the LLM chains. Every structured call in the graph goes through get_structured_model()."""

from langchain_openai import ChatOpenAI

from talent_scout.settings import FAST_MODEL_NAME, MAIN_MODEL_NAME


def get_chat_model(use_fast_model: bool = False) -> ChatOpenAI:
    """A plain chat model (used directly for tool calling)."""
    name = FAST_MODEL_NAME if use_fast_model else MAIN_MODEL_NAME
    return ChatOpenAI(model=name, temperature=0)


def get_structured_model(schema, use_fast_model: bool = False):
    """Chain that returns an instance of `schema`.

    The first model answers in OpenAI strict JSON-schema mode; a failure
    (API error, or output that fails Pydantic validation) is retried up to
    3 attempts, then the other model gets a try, built the same way.
    """
    first = get_chat_model(use_fast_model)
    other = get_chat_model(not use_fast_model)
    first_chain = first.with_structured_output(schema, method="json_schema", strict=True).with_retry(
        stop_after_attempt=3
    )
    other_chain = other.with_structured_output(schema, method="json_schema", strict=True).with_retry(
        stop_after_attempt=3
    )
    return first_chain.with_fallbacks([other_chain])
