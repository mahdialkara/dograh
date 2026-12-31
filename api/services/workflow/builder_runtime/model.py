"""The agent-builder model adapter.

The builder calls the organisation's own default text model directly, on the
provider and key configured on the Models page.
"""

import asyncio
import json
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, convert_to_openai_messages
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.utils.function_calling import convert_to_openai_tool

from api.errors import BlockedOutboundDestination
from api.errors.failure import extract_http_status, log_failure
from api.services.configuration.model_destinations import validate_provider_origin
from api.services.configuration.registry import (
    ATLASCLOUD_API_BASE_URL,
    HOPPER_API_BASE_URL,
    ServiceProviders,
)
from api.utils.url_security import validate_user_configured_service_url

from .errors import BuilderModelError, classify_builder_failure
from .tracing import builder_trace_metadata, record_usage

BUILDER_USAGE_CONTEXT = "workflow_builder"
# The endpoint of each text-model provider that serves the OpenAI Chat
# Completions API, used when the configuration names none. The same defaults
# as the call runtime (services/pipecat/service_factory.py). Google, Vertex,
# Azure and Bedrock have their own APIs and are not called from here.
OWN_MODEL_BASE_URLS = {
    ServiceProviders.OPENAI.value: "https://api.openai.com/v1",
    ServiceProviders.ATLASCLOUD.value: ATLASCLOUD_API_BASE_URL,
    ServiceProviders.HOPPER.value: HOPPER_API_BASE_URL,
    ServiceProviders.GROQ.value: "https://api.groq.com/openai/v1",
    ServiceProviders.OPENROUTER.value: "https://openrouter.ai/api/v1",
    ServiceProviders.SPEACHES.value: "http://localhost:11434/v1",
    ServiceProviders.HUGGINGFACE.value: "https://router.huggingface.co/v1",
    ServiceProviders.MINIMAX.value: "https://api.minimax.io/v1",
    ServiceProviders.SARVAM.value: "https://api.sarvam.ai/v1",
}
_OPENAI_HOST = "api.openai.com"


def builder_requires_model_message() -> str:
    return (
        "Agent builder runs on your default text model. "
        "Set a default text model on the Models page to use it."
    )


@dataclass(frozen=True)
class OwnModelTarget:
    """The organisation's default text model, called on its provider's API."""

    provider: str
    model: str
    base_url: str
    api_key: str
    # None omits the parameter, which reasoning models require.
    temperature: float | None


@dataclass(frozen=True)
class BuilderModelTarget:
    # The organisation's own text model, when the builder can use it.
    own_model: OwnModelTarget | None


def _own_model_target(resolved) -> OwnModelTarget | None:
    """The default text model, if the builder can call it; None otherwise.

    Anything unusable (no model, no key, an endpoint the call runtime would
    refuse) leaves the builder unconfigured rather than failing here.
    """
    llm = resolved.effective.llm
    if llm is None:
        return None
    default = OWN_MODEL_BASE_URLS.get(llm.provider)
    if default is None:
        return None
    model = (llm.model or "").strip()
    if not model:
        return None
    keys = llm.get_all_api_keys()
    api_key = next(
        (key.strip() for key in keys if isinstance(key, str) and key.strip()), ""
    )
    if not api_key:
        return None
    base_url = (getattr(llm, "base_url", None) or default).rstrip("/")
    try:
        # The same destination rules the call runtime applies to this URL.
        validate_user_configured_service_url(base_url, field_name="base_url")
        validate_provider_origin(base_url, llm.provider)
    except (ValueError, BlockedOutboundDestination):
        return None
    return OwnModelTarget(
        provider=llm.provider,
        model=model,
        base_url=base_url,
        api_key=api_key,
        temperature=llm.temperature,
    )


async def resolve_builder_model_target(organization_id: int) -> BuilderModelTarget:
    """What the builder runs on for this organisation; never raises.

    Resolved on every call, so configuration changes apply to resumed sessions
    and credentials never enter the model's serialized fields/checkpoints.
    """
    # Imported here because configuration resolution shares these providers.
    from api.services.configuration.ai_model_configuration import (
        get_resolved_ai_model_configuration,
    )

    resolved = await get_resolved_ai_model_configuration(
        organization_id=organization_id
    )
    return BuilderModelTarget(own_model=_own_model_target(resolved))


async def builder_model_target(organization_id: int) -> BuilderModelTarget:
    """The target of a builder run; refused before anything is stored without one."""
    target = await resolve_builder_model_target(organization_id)
    if target.own_model is None:
        raise HTTPException(400, builder_requires_model_message())
    return target


async def _own_model_completion(
    *,
    target: OwnModelTarget,
    messages: list[dict],
    max_tokens: int,
    tools: list[dict] | None = None,
    tool_choice: str | dict | None = None,
) -> dict:
    """One Chat Completions call to the organisation's own provider.

    A provider is not known to accept null fields or Anthropic
    cache markers, so neither is sent. Returns the full response, preserving
    provider reasoning and tool metadata.
    """
    body: dict = {"model": target.model, "messages": messages, "stream": False}
    # OpenAI rejects ``max_tokens`` on its reasoning models, and takes
    # ``max_completion_tokens`` for all of its chat models.
    if urlsplit(target.base_url).hostname == _OPENAI_HOST:
        body["max_completion_tokens"] = max_tokens
    else:
        body["max_tokens"] = max_tokens
    if target.temperature is not None:
        body["temperature"] = target.temperature
    if tools:
        body["tools"] = tools
        if tool_choice is not None:
            body["tool_choice"] = tool_choice
    async with httpx.AsyncClient(timeout=httpx.Timeout(290, connect=10)) as client:
        response = await client.post(
            f"{target.base_url}/chat/completions",
            headers={"Authorization": f"Bearer {target.api_key}"},
            json=body,
        )
        response.raise_for_status()
        return response.json()


async def _completion_with_retry(request, **kwargs):
    # Only inference is retried here; tool mutations have separate durable receipts.
    for attempt in range(3):
        try:
            return await request(**kwargs)
        except httpx.HTTPError as exc:
            status = extract_http_status(exc)
            transient = isinstance(exc, httpx.TransportError) or status in {
                408,
                429,
                500,
                502,
                503,
                504,
            }
            if not transient or attempt == 2:
                raise
            await asyncio.sleep(0.5 * (2**attempt))


class BuilderChatModel(BaseChatModel):
    # A tracing label. The organisation's own provider owns model selection.
    model_name: str = BUILDER_USAGE_CONTEXT
    max_output_tokens: int = 32000
    organization_id: int
    user_id: str

    @property
    def _llm_type(self) -> str:
        return "dograh_builder"

    def _get_ls_params(self, **kwargs):
        return {**super()._get_ls_params(**kwargs), "ls_provider": "dograh_builder"}

    def bind_tools(self, tools, **kwargs):
        return self.bind(
            tools=[convert_to_openai_tool(tool) for tool in tools], **kwargs
        )

    def _generate(self, *args, **kwargs):
        raise NotImplementedError("The builder uses async model calls")

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        # Resolve on inference, so configuration changes apply to resumed sessions
        # and credentials never enter the model's serialized fields/checkpoints.
        target = await builder_model_target(self.organization_id)
        wire = convert_to_openai_messages(messages)
        for original, converted in zip(messages, wire):
            if original.type == "ai":
                # Preserve provider reasoning/tool metadata across tool turns.
                # ``mps_message`` is the key conversations saved before this
                # installation stopped using Dograh's model service.
                converted.update(
                    original.additional_kwargs.get("provider_message")
                    or original.additional_kwargs.get("mps_message")
                    or {}
                )
        try:
            response = await _completion_with_retry(
                _own_model_completion,
                target=target.own_model,
                messages=wire,
                max_tokens=self.max_output_tokens,
                tools=kwargs.get("tools"),
                tool_choice=kwargs.get("tool_choice"),
            )
        except httpx.HTTPError as exc:
            failure = classify_builder_failure(exc, provider=target.own_model.provider)
            log_failure(
                failure,
                organization_id=self.organization_id,
                operation="workflow_builder.create_agent_builder_completion",
                **builder_trace_metadata(),
            )
            # Keep the shared code/status, but never expose upstream response
            # bodies, which can contain prompts or provider credentials.
            raise BuilderModelError(
                failure,
                upstream_status_code=extract_http_status(exc),
            ) from exc
        record_usage(response.get("usage"))
        choice = response["choices"][0]
        raw = choice["message"]
        if choice.get("finish_reason") == "length":
            return ChatResult(
                generations=[
                    ChatGeneration(
                        message=AIMessage(
                            content="",
                            additional_kwargs={
                                "builder_repair": "The response reached its output limit. No tools from that response executed. Use smaller exact edits instead of resending full source, and reissue complete tool arguments."
                            },
                        )
                    )
                ],
                llm_output={"usage": response.get("usage", {})},
            )
        calls = []
        for call in raw.get("tool_calls") or []:
            try:
                arguments = json.loads(call["function"]["arguments"])
                if not isinstance(arguments, dict):
                    raise TypeError("Tool arguments must be an object")
            except (ValueError, TypeError):
                return ChatResult(
                    generations=[
                        ChatGeneration(
                            message=AIMessage(
                                content="",
                                additional_kwargs={
                                    "builder_repair": "The previous tool arguments were not a valid JSON object. No tools from that response executed. Reissue the call with complete JSON arguments."
                                },
                            )
                        )
                    ],
                    llm_output={"usage": response.get("usage", {})},
                )
            calls.append(
                {
                    "id": call["id"],
                    "name": call["function"]["name"],
                    "args": arguments,
                    "type": "tool_call",
                }
            )
        extras = {
            k: v
            for k, v in raw.items()
            if k not in ("role", "content") and v is not None
        }
        message = AIMessage(
            content=raw.get("content") or "",
            tool_calls=calls,
            additional_kwargs={"provider_message": extras},
            response_metadata={"model_name": response.get("model", self.model_name)},
        )
        return ChatResult(
            generations=[ChatGeneration(message=message)],
            llm_output={"usage": response.get("usage", {})},
        )
