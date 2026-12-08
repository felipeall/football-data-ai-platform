"""`ClaudeClient`: the `LLMClient` port on Claude, through the backend configuration picks
(ADR 24, ADR 25)."""

from typing import Literal

import anthropic
from anthropic.lib.bedrock import AsyncAnthropicBedrock
from pydantic import BaseModel

from football_data_ai_platform.agent.llm import LLMRefusal, LLMResult, Usage

type Backend = Literal["anthropic", "bedrock"]


class ClaudeClient:
    """One structured call through `messages.parse`, on the first-party API or on Amazon
    Bedrock (ADR 25). Bedrock goes through `bedrock-runtime`, whose model IDs and inference
    profiles (`eu.anthropic.claude-haiku-5-5`) are the ones Bedrock's catalogue lists; its
    Mantle endpoint answered "does not exist" for them in eu-central-1. The SDK
    retries rate limits and server errors itself; what it still raises is left to the
    caller's retries (a Temporal activity's)."""

    def __init__(
        self,
        model: str,
        api_key: str | None = None,
        effort: str = "low",
        *,
        backend: Backend = "anthropic",
        aws_region: str | None = None,
    ) -> None:
        self._model = model
        self._effort = effort
        # The SDK's own OpenTelemetry span is off: `TracedLLMClient` records the generation,
        # and a second one would count its tokens and cost twice in Langfuse.
        # A None key lets the SDK find credentials itself: ANTHROPIC_API_KEY or an `ant`
        # profile on `anthropic`; AWS_BEARER_TOKEN_BEDROCK or AWS credentials on `bedrock`.
        if backend == "bedrock":
            if aws_region is None:
                raise ValueError("The bedrock backend needs AWS_REGION")
            self._client = AsyncAnthropicBedrock(
                api_key=api_key, aws_region=aws_region, open_telemetry=False
            )
        else:
            self._client = anthropic.AsyncAnthropic(api_key=api_key, open_telemetry=False)

    @property
    def model(self) -> str:
        return self._model

    @property
    def base_url(self) -> str:
        """Where requests go: the first-party API or a Bedrock endpoint."""
        return str(self._client.base_url)

    async def parse[T: BaseModel](
        self, *, system: str, prompt: str, output: type[T], max_tokens: int = 2048
    ) -> LLMResult[T]:
        response = await self._client.messages.parse(
            model=self._model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": prompt}],
            output_config={"effort": self._effort},  # pyright: ignore[reportArgumentType]
            output_format=output,
        )
        if response.stop_reason == "refusal":
            details = response.stop_details
            raise LLMRefusal(f"{self._model} refused: {details}")
        if response.parsed_output is None:
            raise LLMRefusal(f"{self._model} gave no {output.__name__} ({response.stop_reason})")
        return LLMResult(
            response.parsed_output,
            response.model,
            Usage(response.usage.input_tokens, response.usage.output_tokens),
        )
