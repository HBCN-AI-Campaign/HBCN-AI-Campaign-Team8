"""Validate structure and the fixed vocabulary, never business answers."""
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StringConstraints

Text = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=16000)]
Key = Annotated[str, StringConstraints(strict=True, pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$")]


class Dependency(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    document_type: Key
    field_key: Key


class DataDependency(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    document_id: UUID
    library: Literal["personal", "shared"] = "shared"
    owner_id: Annotated[StrictInt, Field(ge=1)] | None = None
    content_sha256: Annotated[str, StringConstraints(strict=True, pattern=r"^[0-9a-f]{64}$")] | None = None
    purpose: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, max_length=1000)] = ""
    applicability: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, max_length=1000)] = ""


class RuleEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: Annotated[StrictInt, Field(ge=1)]
    description: Text
    ai_prompt: Text
    dependencies: Annotated[list[Dependency], Field(max_length=128)]
    data_dependencies: Annotated[list[DataDependency], Field(max_length=20)] = Field(default_factory=list)
    importance: Literal["high", "medium", "low"]
    enabled: StrictBool
    reason: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, max_length=2000)] = ""


class RuleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rule_id: Key
    rule_set_id: Key = "disbursement"
    title: Annotated[Text, Field(max_length=300)]
    description: Text
    ai_prompt: Text
    dependencies: list[Dependency] = Field(default_factory=list, max_length=128)
    importance: Literal["high", "medium", "low"] = "medium"
    enabled: StrictBool = True
    operator: Literal["ai_review", "present", "equal", "minimum", "date_order", "blank", "minimum_ratio"] = "ai_review"
    inputs: list[Key] = Field(default_factory=list, max_length=128)
    applicability: dict | None = None


class RuleSetCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: Key
    name: Annotated[Text, Field(max_length=200)]
    business_stage: Literal["pre_loan", "disbursement", "post_loan", "other"] = "other"
    enabled: StrictBool = True
    definition: dict = Field(default_factory=lambda: {"document_types": [], "rules": [], "sources": []})


class Team9Import(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rule_set_id: Literal["guarantee_corporate", "guarantee_personal"] | None = None
