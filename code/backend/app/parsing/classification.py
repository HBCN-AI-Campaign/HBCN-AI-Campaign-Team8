"""Explicit operator routing metadata; never a model classification score."""
import json
from copy import deepcopy

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from .registry import TYPE_LABELS, guess_type


class DocumentTypeSelection(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    type_code: str|None=None
    reason: str=Field(default='',max_length=500)

    @model_validator(mode='after')
    def registered_type_and_reason(self):
        self.reason=self.reason.strip()
        if self.type_code is None:
            if self.reason:raise ValueError('unselected type cannot have reason')
        elif self.type_code not in TYPE_LABELS or len(self.reason)<2:
            raise ValueError('registered type and explicit reason required')
        return self


def parse_selections(raw,count):
    if raw is None:return [DocumentTypeSelection() for _ in range(count)]
    if len(raw)>30000:raise ValueError('文件类别信息过长')
    try:
        values=json.loads(raw)
        if not isinstance(values,list) or len(values)!=count:
            raise ValueError('文件类别必须按上传顺序逐一对应，数量不可缺失')
        return [DocumentTypeSelection.model_validate(value) for value in values]
    except (ValidationError,json.JSONDecodeError,TypeError):
        raise ValueError('文件类别信息格式不正确；请选择支持的类别并填写依据') from None


def routing_metadata(upload, document):
    """Record routing provenance without claiming content classification ran.

    Existing operator_selected keys stay intact. Cached operator identities never
    become the current uploader's declaration. No business type is overwritten.
    """
    record = deepcopy(upload.get("classification") or {})
    requested = upload.get("type_code")
    hint = guess_type(upload.get("filename", ""))
    origin = ("operator_selected" if record.get("method") == "operator_selected" else
              "provided_type_code" if requested else "filename_hint" if hint else "unknown")
    record["routing"] = dict(type_code=document.get("type_code"), origin=origin,
                             requested_type_code=requested, filename_hint=hint)
    prior = (document.get("classification") or {}).get("content_observation")
    # Only content evidence pinned to these same original bytes is reusable;
    # this does not validate its semantic judgement or its reported coordinates.
    if (isinstance(prior, dict) and document.get("source_sha256") and
            prior.get("source_sha256") == document["source_sha256"]):
        record["content_observation"] = deepcopy(prior)
        record["content_status"] = "recorded"
        if (not requested and not hint and prior.get('status')=='classified'
                and prior.get('type_code')==document.get('type_code')):
            record['routing']['origin']='content_model'
    else:
        record["content_observation"] = None
        record["content_status"] = "not_run"
    return record
