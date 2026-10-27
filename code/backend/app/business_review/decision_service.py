"""Bank-review adapter to an approved Open Inference Protocol V2 deployment.

No model training, unpickling or generic serving framework lives in this module.
Release/report files are trusted deployment inputs, never request parameters.
Reports and business approval must be supplied by the model's acceptance owner.
"""
from __future__ import annotations

from functools import lru_cache
import hashlib
import ipaddress
import json
import math
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .catalog import RULE_TEXT
from .contracts import Snapshot, Finding, RULESET_VERSION
from .decision import ModelCertificate, ModelJudgment, UnavailableDecision, semantic_refs, SEMANTIC_CONTEXT

SCHEMA = "business-review-decision.v1"
LIMIT = 1_000_000


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class ReportFile(StrictModel):
    path: str = Field(min_length=1, max_length=200)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class Release(StrictModel):
    schema_version: Literal[1]
    origin: str
    model_name: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,100}$")
    model_version: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,100}$")
    model_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    input_schema: Literal["business-review-decision.v1"]
    ruleset: str
    business_approved: bool = False
    approved_by: str = Field(min_length=1, max_length=200)
    approval_reference: str = Field(min_length=1, max_length=400)
    approved_rule_ids: list[str] = Field(min_length=1, max_length=40)
    minimum_evaluation_families: int = Field(ge=1)
    calibration: ReportFile
    evaluation: ReportFile

    @field_validator("origin")
    @classmethod
    def private_transport(cls, value):
        parsed=urlsplit(value)
        if not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in ("","/"):
            raise ValueError("A deployment origin cannot contain credentials, paths or queries")
        if parsed.scheme!="https":
            try:loopback=ipaddress.ip_address(parsed.hostname).is_loopback
            except ValueError:loopback=False
            if parsed.scheme!="http" or not loopback:raise ValueError("HTTPS is required outside literal loopback")
        # Validate malformed ports without echoing configuration.
        parsed.port
        return value.rstrip("/")


class CalibrationReport(StrictModel):
    schema_version: Literal[1]
    model_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    ruleset: str
    method: Literal["sigmoid", "isotonic", "temperature"]
    training_families: list[str] = Field(min_length=1, max_length=10000)
    calibration_families: list[str] = Field(min_length=1, max_length=10000)
    training_sample_sha256: list[str] = Field(min_length=1, max_length=10000)
    calibration_sample_sha256: list[str] = Field(min_length=1, max_length=10000)
    reliability_report: ReportFile


class AcceptedClass(StrictModel):
    rule_id: str
    verdict: Literal["pass", "fail"]
    accepted_at_threshold: Literal[0.9]
    accepted_count: int = Field(ge=1)
    correct_count: int = Field(ge=0)


class EvaluationReport(StrictModel):
    schema_version: Literal[1]
    model_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    ruleset: str
    evaluation_families: list[str] = Field(min_length=1, max_length=10000)
    accepted_classes: list[AcceptedClass] = Field(min_length=1, max_length=80)
    prediction_report: ReportFile


class Prediction(StrictModel):
    family: str = Field(min_length=1, max_length=200)
    sample_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    rule_id: str
    expected: Literal["pass", "fail", "pending"]
    probabilities: list[float] = Field(min_length=2, max_length=2)


class Predictions(StrictModel):
    schema_version: Literal[1]
    model_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    ruleset: str
    rows: list[Prediction] = Field(min_length=1, max_length=10000)


def probability_vector(values):
    return (isinstance(values,list) and len(values)==2
        and all(type(p) in (int,float) and math.isfinite(p) and 0<=p<=1 for p in values)
        and math.isclose(sum(values),1,abs_tol=1e-6,rel_tol=0))


def read_file(root, ref):
    path=(root/ref.path).resolve()
    if Path(ref.path).is_absolute() or not path.is_relative_to(root) or not path.is_file() or path.stat().st_size>LIMIT:
        raise ValueError("Release report is unavailable")
    data=path.read_bytes()
    if not data.strip() or hashlib.sha256(data).hexdigest()!=ref.sha256:raise ValueError("Release report digest mismatch")
    return data


def families(values):
    if any(not v.strip() for v in values) or len(set(values))!=len(values):raise ValueError("Family register invalid")
    # Ignore layout/case differences when checking cross-partition leakage.
    result={v.strip().casefold() for v in values}
    if len(result)!=len(values):raise ValueError("Duplicate family register")
    return result


class V2Decision:
    def __init__(self, release, certificate, fingerprint, supported_classes, *, api_key="", transport=None):
        self.release=release
        self.certificate=certificate
        self.fingerprint=fingerprint
        self.supported_classes=frozenset(supported_classes)
        self._api_key=api_key
        self._transport=transport

    async def judge(self, snapshot: Snapshot, finding: Finding):
        if snapshot.allow_gold or snapshot.decision_release_sha256!=self.fingerprint or snapshot.ruleset!=self.release.ruleset:
            return None
        if finding.status!="pending" or finding.route!="semantic" or finding.rule_id not in self.certificate.approved_rule_ids:
            return None
        refs=semantic_refs(snapshot,finding.rule_id)
        if not refs:return None
        facts=[]
        for doc in snapshot.documents:
            for source in doc.sources.values():
                if source.ref not in refs:continue
                if not doc.file_sha256 or source.value!=doc.fields.get(source.field) or not source.usable():return None
                facts.append(dict(ref=source.ref,value=source.value,quote=source.quote,page=source.page,
                                  doc_code=doc.doc_code,file_sha256=doc.file_sha256))
        if len(facts)!=len(refs):return None
        context=dict(schema=SCHEMA,input_digest=snapshot.digest,finding_id=finding.id,rule_id=finding.rule_id,
                     ruleset=snapshot.ruleset,rule_text=RULE_TEXT[finding.rule_id],facts=sorted(facts,key=lambda f:f['ref']))
        data=json.dumps(context,ensure_ascii=False,allow_nan=False,separators=(",",":"))
        if len(data.encode())>64000:return None  # Never truncate complete facts.
        request_id=hashlib.sha256((self.fingerprint+data).encode()).hexdigest()
        payload=dict(id=request_id,parameters={"input_schema":SCHEMA,"model_sha256":self.release.model_sha256},
            inputs=[dict(name="review_context",shape=[1],datatype="BYTES",data=[data])],
            outputs=[dict(name="probabilities")])
        url=f"{self.release.origin}/v2/models/{self.release.model_name}/versions/{self.release.model_version}/infer"
        headers={"Authorization":"Bearer "+self._api_key} if self._api_key else {}
        async with httpx.AsyncClient(timeout=8,trust_env=False,follow_redirects=False,transport=self._transport) as client:
            async with client.stream("POST",url,json=payload,headers=headers) as response:
                response.raise_for_status()
                body=bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body)>64000:return None
        result=json.loads(body)
        if result.get('id')!=request_id or result.get('model_name')!=self.release.model_name or result.get('model_version')!=self.release.model_version:
            return None
        if (result.get('parameters') or {}).get('model_sha256')!=self.release.model_sha256:return None
        outputs=result.get('outputs')
        if not isinstance(outputs,list) or len(outputs)!=1:return None
        out=outputs[0]
        shape=out.get('shape')
        if out.get('name')!='probabilities' or shape!=[1,2] or any(type(n) is not int for n in shape) or out.get('datatype') not in ('FP32','FP64'):return None
        probabilities=out.get('data')
        if not probability_vector(probabilities):return None
        winner=0 if probabilities[0]>probabilities[1] else 1
        status=('pass','fail')[winner]
        if (finding.rule_id,status) not in self.supported_classes:return None
        probability=probabilities[winner]
        return ModelJudgment(status=status,probability=probability,model_version=self.release.model_version,
            evidence_refs=sorted(refs),reason=f"获准决策模型对本项完整证据分类为{'通过' if status=='pass' else '存在差异'}，"
                f"校准概率{probability:.2%}；模型版本{self.release.model_version}。原始依据及适用范围见本项证据，终审仍需人工复核。")


def load_release(path, *, api_key="", transport=None):
    path=Path(path).resolve()
    if not path.is_file() or path.stat().st_size>LIMIT:raise ValueError("Release unavailable")
    raw=path.read_bytes()
    release=Release.model_validate_json(raw)
    if not release.business_approved or not release.approved_by.strip() or not release.approval_reference.strip():
        raise ValueError("Business approval required")
    rules=set(release.approved_rule_ids)
    if len(rules)!=len(release.approved_rule_ids) or not rules<=set(SEMANTIC_CONTEXT)|{'T04','T12','T13','A14'}:
        raise ValueError("Approval scope invalid")
    if release.ruleset!=RULESET_VERSION:raise ValueError("Release approved for another ruleset")
    calibration_raw=read_file(path.parent,release.calibration)
    evaluation_raw=read_file(path.parent,release.evaluation)
    calibration=CalibrationReport.model_validate_json(calibration_raw)
    evaluation=EvaluationReport.model_validate_json(evaluation_raw)
    if calibration.model_sha256!=release.model_sha256 or evaluation.model_sha256!=release.model_sha256:
        raise ValueError("Reports belong to another model")
    if calibration.ruleset!=release.ruleset or evaluation.ruleset!=release.ruleset:raise ValueError("Report ruleset mismatch")
    training=families(calibration.training_families);calibrating=families(calibration.calibration_families)
    evaluating=families(evaluation.evaluation_families)
    if training&calibrating or training&evaluating or calibrating&evaluating:raise ValueError("Cross-family leakage")
    if len(evaluating)<release.minimum_evaluation_families:raise ValueError("Insufficient independent families")
    # Retain actual reliability/prediction reports, not just non-empty report IDs.
    reliability=read_file(path.parent,calibration.reliability_report)
    predictions=read_file(path.parent,evaluation.prediction_report)
    predicted=Predictions.model_validate_json(predictions)
    if predicted.model_sha256!=release.model_sha256 or predicted.ruleset!=release.ruleset:raise ValueError("Predictions belong to another model or ruleset")
    training_samples=families(calibration.training_sample_sha256)
    calibration_samples=families(calibration.calibration_sample_sha256)
    if any(len(s)!=64 or any(c not in '0123456789abcdef' for c in s) for s in training_samples|calibration_samples):
        raise ValueError("Invalid partition sample digest")
    if training_samples&calibration_samples:raise ValueError("Calibration sample leakage")
    observed=set();counts={};seen=set();class_families={}
    for prediction in predicted.rows:
        if not probability_vector(prediction.probabilities):raise ValueError("Invalid evaluation probabilities")
        family=prediction.family.strip().casefold();observed.add(family)
        key=(prediction.sample_sha256,prediction.rule_id)
        if key in seen or prediction.sample_sha256 in training_samples|calibration_samples:
            raise ValueError("Evaluation sample leakage")
        seen.add(key)
        if prediction.rule_id not in rules:raise ValueError("Unexpected prediction scope")
        winner=0 if prediction.probabilities[0]>prediction.probabilities[1] else 1
        verdict=('pass','fail')[winner]
        if prediction.probabilities[winner]<.90:continue
        counter=counts.setdefault((prediction.rule_id,verdict),[0,0])
        counter[0]+=1;counter[1]+=prediction.expected==verdict
        class_families.setdefault((prediction.rule_id,verdict),set()).add(family)
    if observed!=evaluating:raise ValueError("Evaluation family register does not match predictions")
    classes={};precisions=[]
    for row in evaluation.accepted_classes:
        key=(row.rule_id,row.verdict)
        if key in classes or row.rule_id not in rules or row.correct_count>row.accepted_count:raise ValueError("Evaluation scope invalid")
        if counts.get(key)!=[row.accepted_count,row.correct_count]:raise ValueError("Evaluation summary contradicts predictions")
        if len(class_families.get(key,set()))<release.minimum_evaluation_families:raise ValueError("Approved label has insufficient independent families")
        precision=row.correct_count/row.accepted_count
        if precision<.90:raise ValueError("Accepted-label precision below 90 percent")
        classes[key]=True;precisions.append(precision)
    if {r for r,_ in classes}!=rules:raise ValueError("Unevaluated approved rules")
    fingerprint=hashlib.sha256(raw+calibration_raw+evaluation_raw+reliability+predictions).hexdigest()
    certificate=ModelCertificate(model_version=release.model_version,calibration_report=release.calibration.sha256,
        evaluation_report=release.evaluation.sha256,approved_rule_ids=rules,accepted_precision=min(precisions),
        independent_sample_families=len(evaluating),business_approved=True,release_digest=fingerprint)
    return V2Decision(release,certificate,fingerprint,classes,api_key=api_key,transport=transport)


@lru_cache(maxsize=1)
def configured_decision():
    from ..config import settings
    configured=settings.BUSINESS_REVIEW_DECISION_RELEASE.strip()
    if not configured:return UnavailableDecision()
    try:
        return load_release(configured,api_key=settings.BUSINESS_REVIEW_DECISION_API_KEY.get_secret_value())
    except Exception:
        # No paths, tokens, report contents or provider responses in public errors.
        return UnavailableDecision(fingerprint=hashlib.sha256(('invalid:'+configured).encode()).hexdigest(),
            unavailable_reason="决策模型部署未通过报告、范围或业务审批核验，转交语言模型")
