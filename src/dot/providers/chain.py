"""LangChain chat pipeline over DOT's credential-aware, streaming transports."""

from collections.abc import AsyncGenerator, Sequence
from contextlib import aclosing
from dataclasses import dataclass
from typing import cast

from langchain.messages import AIMessage, HumanMessage
from langchain_core.prompt_values import PromptValue
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from langchain_core.runnables import RunnableLambda

from dot.providers import runtime
from dot.providers.client import Chunk, Message, Tool
from dot.providers.profiles import Profile

PROMPT = ChatPromptTemplate.from_messages(
    [MessagesPlaceholder("history"), ("human", "{request}")]
)


@dataclass(frozen=True)
class ProviderDelta:
    source: Profile
    chunk: Chunk


async def stream_model(
    profiles: list[Profile],
    history: Sequence[Message],
    request: str,
    tools: list[Tool] | None = None,
) -> AsyncGenerator[ProviderDelta]:
    """Keep provider-native call fragments intact until the planner validates them."""

    async def transport(prompt: PromptValue) -> AsyncGenerator[ProviderDelta]:
        messages = [
            {
                "role": "user" if isinstance(m, HumanMessage) else "assistant",
                "content": m.text,
            }
            for m in prompt.to_messages()
        ]
        async with aclosing(runtime.conversation(profiles, messages, tools)) as events:
            async for source, chunk in events:
                yield ProviderDelta(source, chunk)

    messages = [
        (HumanMessage if m["role"] == "user" else AIMessage)(content=m["content"])
        for m in history
    ]
    model = RunnableLambda[PromptValue, ProviderDelta](transport, name="dot_provider")
    chain = PROMPT | model
    # RunnableSequence.astream is an async generator, publicly typed as an iterator.
    events = chain.astream({"history": messages, "request": request})
    async with aclosing(cast(AsyncGenerator[ProviderDelta], events)) as stream:
        async for event in stream:
            yield event
