"""Shared usage-tracking models for graph state and task results."""

from __future__ import annotations

from pydantic import BaseModel, Field


class TaskUsage(BaseModel):
    """LLM usage stats embedded in every agent task result."""

    input_tokens: int = 0
    output_tokens: int = 0
    requests: int = 0
    model_name: str = "unknown"


class ModelUsage(BaseModel):
    model_name: str
    input_tokens: int = 0
    output_tokens: int = 0
    requests: int = 0

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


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
