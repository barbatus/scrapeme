"""Shared usage-tracking models for graph state and task results."""

from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel, Field


class TaskUsage(BaseModel):
    """LLM usage stats embedded in every agent task result."""

    input_tokens: int = 0
    output_tokens: int = 0
    requests: int = 0
    model_name: str = "unknown"
    vendor_cost: Decimal = Decimal(0)


class ModelPricing(BaseModel):
    """Per-1M-token pricing for a model."""

    input: Decimal = Decimal(0)
    output: Decimal = Decimal(0)


# Prices in USD per 1 million tokens (OpenRouter pricing).
MODEL_PRICING: dict[str, ModelPricing] = {
    "openai/gpt-5.2": ModelPricing(input=Decimal("2.50"), output=Decimal("10.00")),
    "anthropic/claude-opus-4-6": ModelPricing(input=Decimal("5.00"), output=Decimal("25.00")),
    "google/gemini-3.0-pro": ModelPricing(input=Decimal("1.25"), output=Decimal("5.00")),
    "deepseek/deepseek-chat-v3-0324": ModelPricing(input=Decimal("0.27"), output=Decimal("1.10")),
    "meta-llama/llama-4-maverick": ModelPricing(input=Decimal("0.50"), output=Decimal("0.70")),
    "openai/gpt-5-mini": ModelPricing(input=Decimal("0.30"), output=Decimal("1.20")),
}

DEFAULT_PRICING = ModelPricing(input=Decimal("2.50"), output=Decimal("10.00"))


def _get_pricing(model_name: str | None) -> ModelPricing:
    if model_name is None:
        return DEFAULT_PRICING
    normalised = model_name.lower().strip()
    if normalised in MODEL_PRICING:
        return MODEL_PRICING[normalised]
    for key, pricing in MODEL_PRICING.items():
        if key in normalised:
            return pricing
    return DEFAULT_PRICING


class ModelUsage(BaseModel):
    model_name: str
    input_tokens: int = 0
    output_tokens: int = 0
    requests: int = 0
    vendor_cost: Decimal = Decimal(0)

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def estimate_cost(self) -> Decimal:
        """Actual vendor cost when available, otherwise pricing-table estimate."""
        if self.vendor_cost > 0:
            return self.vendor_cost
        pricing = _get_pricing(self.model_name)
        input_cost = (Decimal(self.input_tokens) / Decimal(1_000_000)) * pricing.input
        output_cost = (Decimal(self.output_tokens) / Decimal(1_000_000)) * pricing.output
        return input_cost + output_cost


class AIUsageStats(BaseModel):
    """Accumulated LLM token usage across tasks in a graph run, broken down by model."""

    by_model: dict[str, ModelUsage] = Field(default_factory=dict)

    def add(self, usage: TaskUsage) -> None:
        """Accumulate usage from a task result."""
        if usage.input_tokens == 0 and usage.output_tokens == 0 and usage.requests == 0:
            return

        model = usage.model_name
        if model not in self.by_model:
            self.by_model[model] = ModelUsage(model_name=model)

        entry = self.by_model[model]
        entry.input_tokens += usage.input_tokens
        entry.output_tokens += usage.output_tokens
        entry.vendor_cost += usage.vendor_cost
        entry.requests += usage.requests

    @property
    def input_tokens(self) -> int:
        return sum(m.input_tokens for m in self.by_model.values())

    @property
    def output_tokens(self) -> int:
        return sum(m.output_tokens for m in self.by_model.values())

    @property
    def requests(self) -> int:
        return sum(m.requests for m in self.by_model.values())

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def estimate_cost(self) -> Decimal:
        return sum((m.estimate_cost() for m in self.by_model.values()), Decimal(0))
