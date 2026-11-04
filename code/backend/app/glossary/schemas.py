from pydantic import BaseModel, ConfigDict, Field, field_validator


class EditEntry(BaseModel):
    model_config = ConfigDict(extra='forbid')
    revision: int = Field(ge=1)
    user_note: str = Field(default='', max_length=12000)
    aliases: list[str] = Field(default_factory=list, max_length=30)
    reason: str = Field(default='', max_length=2000)

    @field_validator('aliases')
    @classmethod
    def validate_aliases(cls, values):
        values = list(dict.fromkeys(v.strip() for v in values if v.strip()))
        if any(len(v) > 100 for v in values):
            raise ValueError('别名不能超过100字')
        return values
