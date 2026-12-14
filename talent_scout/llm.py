from langchain_openai import ChatOpenAI

from talent_scout.settings import FAST_MODEL_NAME, MAIN_MODEL_NAME


def get_chat_model(use_fast_model: bool = False) -> ChatOpenAI:
    """Create a plain chat model.

    Args:
        use_fast_model: use the fast model.

    Returns:
        The model.
    """
    name = FAST_MODEL_NAME if use_fast_model else MAIN_MODEL_NAME
    return ChatOpenAI(model=name, temperature=0)


def get_structured_model(schema, use_fast_model: bool = False):
    """Create a model that answers in a set shape, with retries and a fallback.

    Args:
        schema: the Pydantic model to return.
        use_fast_model: try the fast model first.

    Returns:
        The chain.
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
