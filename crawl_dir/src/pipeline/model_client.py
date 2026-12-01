"""Provider-neutral multimodal model access for visual ingestion workflows."""

from __future__ import annotations

import json
import os
import re
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Iterator

from .claude_client import ask_claude, image_block


NOUS_BASE_URL = "https://inference-api.nousresearch.com/v1"
SUPPORTED_PROVIDERS = ("anthropic", "openai", "nous", "openai-compatible")
ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
MODEL_TOKEN_PRICING_USD_PER_MILLION = {
    "google/gemini-4-neon": {
        "input": 3.0,
        "output": 15.0,
        "source": "https://portal.nousresearch.com/",
    },
}


@dataclass(frozen=True)
class ModelProviderConfig:
    provider: str = "anthropic"
    base_url: str | None = None
    api_key_env: str | None = None


_ACTIVE_PROVIDER: ContextVar[ModelProviderConfig] = ContextVar(
    "visual_model_provider",
    default=ModelProviderConfig(),
)
_ACTIVE_USAGE_CALLS: ContextVar[list[dict[str, Any]] | None] = ContextVar(
    "visual_model_usage_calls", default=None
)


@contextmanager
def collect_model_usage() -> Iterator[list[dict[str, Any]]]:
    """Collect request latency, token usage, and estimated cost in this context."""
    calls: list[dict[str, Any]] = []
    token = _ACTIVE_USAGE_CALLS.set(calls)
    try:
        yield calls
    finally:
        _ACTIVE_USAGE_CALLS.reset(token)


def summarize_model_usage(calls: list[dict[str, Any]]) -> dict[str, Any]:
    priced = [call for call in calls if call.get("estimated_cost_usd") is not None]
    return {
        "request_count": len(calls),
        "successful_requests": sum(bool(call.get("success")) for call in calls),
        "failed_requests": sum(not bool(call.get("success")) for call in calls),
        "model_latency_seconds": round(
            sum(float(call.get("duration_seconds", 0.0)) for call in calls), 3
        ),
        "input_tokens": sum(int(call.get("input_tokens") or 0) for call in calls),
        "output_tokens": sum(int(call.get("output_tokens") or 0) for call in calls),
        "total_tokens": sum(int(call.get("total_tokens") or 0) for call in calls),
        "estimated_cost_usd": (
            round(sum(float(call["estimated_cost_usd"]) for call in priced), 6)
            if len(priced) == len(calls) and calls else None
        ),
    }


def _usage_value(value: Any, name: str) -> int | None:
    result = getattr(value, name, None) if value is not None else None
    return int(result) if result is not None else None


def _record_openai_usage(
    *,
    config: ModelProviderConfig,
    model: str,
    response: Any | None,
    duration_seconds: float,
    error: Exception | None,
) -> None:
    sink = _ACTIVE_USAGE_CALLS.get()
    if sink is None:
        return
    usage = getattr(response, "usage", None) if response is not None else None
    input_tokens = _usage_value(usage, "prompt_tokens")
    output_tokens = _usage_value(usage, "completion_tokens")
    total_tokens = _usage_value(usage, "total_tokens")
    pricing = MODEL_TOKEN_PRICING_USD_PER_MILLION.get(model)
    input_cost = (
        input_tokens * float(pricing["input"]) / 1_000_000
        if pricing is not None and input_tokens is not None else None
    )
    output_cost = (
        output_tokens * float(pricing["output"]) / 1_000_000
        if pricing is not None and output_tokens is not None else None
    )
    estimated_cost = (
        input_cost + output_cost
        if input_cost is not None and output_cost is not None else None
    )
    rejected_without_usage = (
        response is None
        and error is not None
        and getattr(error, "status_code", None) == 402
    )
    if rejected_without_usage:
        input_cost = output_cost = estimated_cost = 0.0
    sink.append({
        "provider": config.provider,
        "model": model,
        "success": error is None,
        "duration_seconds": round(duration_seconds, 3),
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": total_tokens,
        "input_cost_usd": round(input_cost, 6) if input_cost is not None else None,
        "output_cost_usd": round(output_cost, 6) if output_cost is not None else None,
        "estimated_cost_usd": (
            round(estimated_cost, 6) if estimated_cost is not None else None
        ),
        "pricing_usd_per_million_tokens": pricing,
        "rejected_without_usage": rejected_without_usage,
        "error": f"{type(error).__name__}: {error}" if error is not None else None,
    })


def validate_provider_config(
    provider: str,
    base_url: str | None = None,
    api_key_env: str | None = None,
) -> ModelProviderConfig:
    if provider not in SUPPORTED_PROVIDERS:
        raise ValueError(
            f"Unsupported provider {provider!r}; choose one of {SUPPORTED_PROVIDERS}"
        )
    if api_key_env is not None and not ENV_NAME.fullmatch(api_key_env):
        raise ValueError(f"Invalid API-key environment variable name: {api_key_env!r}")
    if provider == "nous":
        base_url = base_url or NOUS_BASE_URL
        api_key_env = api_key_env or "NOUS_API_KEY"
    if provider == "openai":
        api_key_env = api_key_env or "OPENAI_API_KEY"
    if provider == "openai-compatible" and not base_url:
        raise ValueError("--base-url is required for --provider openai-compatible")
    return ModelProviderConfig(
        provider=provider,
        base_url=base_url.rstrip("/") if base_url else None,
        api_key_env=api_key_env,
    )


@contextmanager
def use_model_provider(
    provider: str,
    *,
    base_url: str | None = None,
    api_key_env: str | None = None,
) -> Iterator[ModelProviderConfig]:
    config = validate_provider_config(provider, base_url, api_key_env)
    token = _ACTIVE_PROVIDER.set(config)
    try:
        yield config
    finally:
        _ACTIVE_PROVIDER.reset(token)


def _openai_content(content: list[dict[str, Any]]) -> list[dict[str, Any]]:
    converted: list[dict[str, Any]] = []
    for block in content:
        if block.get("type") == "text":
            converted.append({"type": "text", "text": str(block.get("text", ""))})
            continue
        if block.get("type") != "image":
            raise ValueError(f"Unsupported model content block: {block.get('type')!r}")
        source = block.get("source") or {}
        if source.get("type") != "base64":
            raise ValueError("Only base64 image blocks are supported")
        media_type = str(source.get("media_type", "image/png"))
        data = str(source.get("data", ""))
        converted.append({
            "type": "image_url",
            "image_url": {
                "url": f"data:{media_type};base64,{data}",
                "detail": "high",
            },
        })
    return converted


def _response_text(response: Any) -> str:
    content = response.choices[0].message.content
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            str(item.get("text", "")) if isinstance(item, dict)
            else str(getattr(item, "text", ""))
            for item in content
        )
    raise RuntimeError("OpenAI-compatible provider returned no text content")


def _ask_openai_compatible(
    config: ModelProviderConfig,
    model: str,
    system: str,
    content: list[dict[str, Any]],
    *,
    schema: dict[str, Any] | None,
    max_tokens: int,
    timeout: float,
) -> str:
    from openai import OpenAI

    key_env = config.api_key_env or "OPENAI_API_KEY"
    api_key = os.getenv(key_env)
    local_endpoint = bool(
        config.base_url and re.match(r"^https?://(?:localhost|127\.0\.0\.1)(?::|/|$)",
                                     config.base_url)
    )
    if not api_key and not local_endpoint:
        raise RuntimeError(
            f"{key_env} is not set for openai-compatible provider {config.base_url}"
        )
    client = OpenAI(
        api_key=api_key or "not-required",
        base_url=config.base_url,
        max_retries=2,
        timeout=timeout,
    )
    # GPT-4.1 accepts at most 32,768 completion tokens.  Provider-neutral
    # callers may request more (Claude supports a larger ceiling), so clamp
    # rather than failing an otherwise valid OpenAI visual reconstruction.
    completion_tokens = min(max_tokens, 32_768)
    params: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": _openai_content(content)},
        ],
        "max_tokens": completion_tokens,
    }
    if schema is not None:
        params["response_format"] = {
            "type": "json_schema",
            "json_schema": {
                "name": "visual_pipeline_response",
                "strict": True,
                "schema": schema,
            },
        }
    started = time.perf_counter()
    response = None
    try:
        response = client.chat.completions.create(**params)
        text = _response_text(response)
    except Exception as error:
        _record_openai_usage(
            config=config,
            model=model,
            response=response,
            duration_seconds=time.perf_counter() - started,
            error=error,
        )
        raise
    _record_openai_usage(
        config=config,
        model=model,
        response=response,
        duration_seconds=time.perf_counter() - started,
        error=None,
    )
    return text


def ask_model(
    model: str,
    system: str,
    content: list[dict[str, Any]],
    *,
    schema: dict[str, Any] | None = None,
    max_tokens: int = 64_000,
    timeout: float = 600,
) -> str:
    """Call the provider active for the current visual-ingestion run."""
    config = _ACTIVE_PROVIDER.get()
    if config.provider == "anthropic":
        return ask_claude(
            model,
            system,
            content,
            schema=schema,
            max_tokens=max_tokens,
            timeout=timeout,
        )
    return _ask_openai_compatible(
        config,
        model,
        system,
        content,
        schema=schema,
        max_tokens=max_tokens,
        timeout=timeout,
    )


def _parse_json_object(value: str) -> dict[str, Any]:
    cleaned = re.sub(r"<think>.*?</think>", "", value, flags=re.I | re.S).strip()
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.I).strip()
    try:
        result = json.loads(cleaned)
    except json.JSONDecodeError:
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start < 0 or end <= start:
            raise
        result = json.loads(cleaned[start:end + 1])
    if not isinstance(result, dict):
        raise ValueError("Structured model response must be a JSON object")
    return result


def ask_model_json(
    model: str,
    system: str,
    content: list[dict[str, Any]],
    schema: dict[str, Any],
    **kwargs: Any,
) -> dict[str, Any]:
    return _parse_json_object(ask_model(
        model,
        system,
        content,
        schema=schema,
        max_tokens=kwargs.pop("max_tokens", 16_000),
        **kwargs,
    ))
