"""LLM model registry — all models via OpenRouter."""

from __future__ import annotations

import enum
import logging

import tiktoken
from pydantic_ai.models.fallback import FallbackModel
from pydantic_ai.models.openrouter import OpenRouterModel
from pydantic_ai.providers.openrouter import OpenRouterProvider

from app.settings import settings

logger = logging.getLogger(__name__)

_tokenizer = tiktoken.get_encoding("o200k_base")


class ModelEnum(str, enum.Enum):
    GPT_5_2 = "openai/gpt-5.2"
    CLAUDE_OPUS = "anthropic/claude-opus-4-6"
    GEMINI_3_PRO = "google/gemini-3.0-pro"
    DEEPSEEK_V3 = "deepseek/deepseek-chat-v3-0324"
    LLAMA_4_MAVERICK = "meta-llama/llama-4-maverick"
    GPT_5_MINI = "openai/gpt-5-mini"

    @classmethod
    def values(cls) -> list[str]:
        return [m.value for m in cls]


DEFAULT_MODEL = ModelEnum.GPT_5_2

MODEL_MAX_TOKENS: dict[ModelEnum, int] = {
    ModelEnum.GPT_5_2: 400_000,
    ModelEnum.CLAUDE_OPUS: 1_000_000,
    ModelEnum.GEMINI_3_PRO: 1_000_000,
    ModelEnum.DEEPSEEK_V3: 160_000,
    ModelEnum.LLAMA_4_MAVERICK: 1_000_000,
    ModelEnum.GPT_5_MINI: 400_000,
}

MODEL_MAX_OUTPUT_TOKENS: dict[ModelEnum, int] = {
    ModelEnum.GPT_5_2: 100_000,
    ModelEnum.CLAUDE_OPUS: 100_000,
    ModelEnum.GEMINI_3_PRO: 60_000,
    ModelEnum.DEEPSEEK_V3: 16_000,
    ModelEnum.LLAMA_4_MAVERICK: 16_000,
    ModelEnum.GPT_5_MINI: 100_000,
}


def _build_openrouter_provider() -> OpenRouterProvider:
    return OpenRouterProvider(api_key=settings.openrouter_api_key)


def _build_model(model_key: ModelEnum | str) -> OpenRouterModel:
    return OpenRouterModel(
        model_key.value if isinstance(model_key, ModelEnum) else model_key,
        provider=_build_openrouter_provider(),
    )


def build_model(model_keys: list[ModelEnum] | None = None) -> OpenRouterModel | FallbackModel:
    if not model_keys:
        model_keys = [DEFAULT_MODEL]

    models = [_build_model(m) for m in model_keys]

    if len(models) == 1:
        return models[0]
    return FallbackModel(*models)


def count_tokens(text: str) -> int:
    return len(_tokenizer.encode(text))


def truncate_to_tokens(text: str, max_tokens: int) -> str:
    tokens = _tokenizer.encode(text)
    if len(tokens) <= max_tokens:
        return text
    return _tokenizer.decode(tokens[:max_tokens])


def get_max_tokens(model_key: ModelEnum) -> int:
    return MODEL_MAX_TOKENS.get(model_key, 128_000)


def get_max_output_tokens(model_key: ModelEnum) -> int:
    return MODEL_MAX_OUTPUT_TOKENS.get(model_key, 16_000)
