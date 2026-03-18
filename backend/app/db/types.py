from __future__ import annotations

from typing import Generic, TypeVar, cast, get_origin

from pydantic import BaseModel, TypeAdapter
from sqlalchemy import Dialect, TypeDecorator
from sqlalchemy.dialects.postgresql import JSONB

T = TypeVar("T", bound=BaseModel)


class PydanticType(TypeDecorator[T], Generic[T]):
    """SQLAlchemy column type that auto-serialises/deserialises Pydantic models."""

    impl = JSONB
    cache_ok = True

    def __init__(self, pydantic_model: type[T], *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)
        self.pydantic_model = pydantic_model
        origin = get_origin(pydantic_model)
        if origin is list:
            self.is_list = True
            self.type_adapter: TypeAdapter[list[T]] | None = TypeAdapter(pydantic_model)
        else:
            self.is_list = False
            self.type_adapter = None

    def process_bind_param(
        self,
        value: T | list[T] | dict[str, object] | list[dict[str, object]] | None,
        dialect: Dialect,
    ) -> dict[str, object] | list[dict[str, object]] | None:
        if value is None:
            return None
        if self.is_list and self.type_adapter:
            validated = self.type_adapter.validate_python(value)
            return cast(list[dict[str, object]], self.type_adapter.dump_python(validated, mode="json"))
        if isinstance(value, dict):
            value = self.pydantic_model.model_validate(value)
        if isinstance(value, BaseModel):
            return value.model_dump(mode="json")
        return cast("dict[str, object]", value)

    def process_result_value(
        self,
        value: dict[str, object] | list[dict[str, object]] | None,
        dialect: Dialect,
    ) -> T | None:
        if value is None:
            return None
        if self.is_list and self.type_adapter:
            return cast("T", self.type_adapter.validate_python(value))
        return self.pydantic_model.model_validate(value)
