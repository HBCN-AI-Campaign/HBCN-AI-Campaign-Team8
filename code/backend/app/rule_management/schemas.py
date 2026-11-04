"""Validate structure and the fixed vocabulary, never business answers."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StringConstraints

Text = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=16000)]
Key = Annotated[str, StringConstraints(strict=True, pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$")]


class Dependency(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    document_type: Key
    field_key: Key


class RuleEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: Annotated[StrictInt, Field(ge=1)]
    description: Text
    ai_prompt: Text
    dependencies: Annotated[list[Dependency], Field(max_length=128)]
    importance: Literal["high", "medium", "low"]
    enabled: StrictBool
    reason: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, max_length=2000)] = ""
