"""Business goods rows and independent reviewer evidence; never an OCR receipt."""
from copy import deepcopy
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from ..parsing.normalization import normalize
from ..parsing.records import PROVENANCE
from .contracts import Evidence

KINDS={'quantity':'decimal','unit':'unit','unit_price':'decimal','amount':'money','currency':'currency_code'}


def column_value(value, column):
    if not isinstance(value,str) or not value.strip():raise ValueError('货物单元格须为原件中的非空文本')
    return normalize(value,KINDS[column]) if column in KINDS else value.strip()


class GoodsValues(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    description:str=Field(min_length=1,max_length=4000)
    quantity:str=Field(min_length=1,max_length=100)
    unit:str=Field(min_length=1,max_length=80)
    # A waybill need not print invoice prices, currency, amount or a row number.
    line_no:str|None=Field(default=None,max_length=80)
    unit_price:str|None=Field(default=None,max_length=100)
    amount:str|None=Field(default=None,max_length=100)
    currency:str|None=Field(default=None,max_length=80)

    @field_validator('*',mode='before')
    @classmethod
    def actual_text(cls,value,info):
        if value is None:return value
        return column_value(value,info.field_name)


def normalize_goods_row(value):
    if not isinstance(value,dict):raise ValueError('货物行格式无效')
    clean={k:v for k,v in value.items() if k not in PROVENANCE}
    try:return GoodsValues.model_validate(clean).model_dump(exclude_none=True)
    except ValidationError:raise ValueError('货物行字段、类型或明确数量单位不符') from None


class GoodsCellSource(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True,allow_inf_nan=False)
    page:int=Field(ge=1,le=10000)
    quote:str=Field(min_length=1,max_length=4000)
    bbox:list[float]|None=None

    @field_validator('quote')
    @classmethod
    def nonblank(cls,value):
        if not value.strip():raise ValueError('请填写原件单元格文字')
        return value.strip()

    @field_validator('bbox')
    @classmethod
    def located(cls,value):
        return Evidence.normalized_box(value)


class GoodsReadRow(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    value:GoodsValues
    cells:dict[str,list[GoodsCellSource]]=Field(min_length=3,max_length=8)

    @model_validator(mode='after')
    def all_cells(self):
        values=self.value.model_dump(exclude_none=True)
        if set(self.cells)!=set(values):raise ValueError('每个已填写单元格均须有原件出处；不得新增未知列')
        for column,value in values.items():
            parts=self.cells[column]
            if not 1<=len(parts)<=8:raise ValueError('单元格出处须为1至8段')
            # Description can continue on another page. Numeric and identifier
            # cells cannot be fabricated by concatenating disconnected tokens.
            raw=' '.join(p.quote for p in parts) if column=='description' else parts[0].quote
            if column!='description' and len(parts)!=1:raise ValueError('数值、单位及行号须引用一个明确原文值')
            source=column_value(raw,column)
            equal=Decimal(source)==Decimal(value) if column in {'quantity','unit_price','amount'} else source==value
            if column=='description':equal=' '.join(normalize(source,'text').split())==' '.join(normalize(value,'text').split())
            if not equal:raise ValueError('单元格内容与所引原文不一致')
        return self


class GoodsReviewInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    input_digest:str=Field(pattern=r'^[0-9a-f]{64}$')
    doc_code:str=Field(min_length=1,max_length=80)
    file_sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    page_count:int=Field(ge=1,le=10000)
    all_pages_checked:bool
    references:Literal['none','included','missing']
    expected_rows:int=Field(ge=1,le=200)
    rows:list[GoodsReadRow]=Field(min_length=1,max_length=200)
    reason:str=Field(min_length=10,max_length=4000)

    @model_validator(mode='after')
    def complete(self):
        if not self.all_pages_checked or self.references=='missing':raise ValueError('请核读全部页面；商品附件缺失须先补件')
        if len(self.rows)!=self.expected_rows:raise ValueError('实际商品行数与核读行数不符')
        if len(self.reason.strip())<10:raise ValueError('核读范围及理由至少10个非空白字符')
        for row in self.rows:
            if any(s.page>self.page_count for parts in row.cells.values() for s in parts):
                raise ValueError('单元格出处超出当前原件页数')
        return self

    @property
    def values(self):
        return [row.value.model_dump(exclude_none=True) for row in self.rows]


def validate_for_document(payload,doc):
    from .trade_goods import GOODS_DOCUMENTS
    if (doc.type_code not in GOODS_DOCUMENTS or not doc.file_sha256 or not doc.page_count
        or payload.doc_code!=doc.doc_code or payload.file_sha256!=doc.file_sha256 or payload.page_count!=doc.page_count):
        raise ValueError('核读记录须绑定当前可读取货物原件及实际页数')


def project_reviewed_goods(doc,record):
    """Publish only an active, server-audited whole-table reviewer correction."""
    from .trade_goods import META
    try:
        payload=GoodsReviewInput.model_validate(record['review'])
        validate_for_document(payload,doc)
        proof=doc.sources.get('line_items')
        if (not proof or proof.verification!='reviewer' or not proof.usable()
            or record.get('after')!=payload.values or doc.fields.get('line_items')!=payload.values
            or proof.value!=payload.values or record.get('file_sha256')!=doc.file_sha256):
            raise ValueError('人工整表核读与当前原件、字段或具名记录不一致')
        published=[];sources=[]
        for index,row in enumerate(payload.rows):
            refs={}
            for column,value in row.value.model_dump(exclude_none=True).items():
                refs[column]=[]
                for part,source in enumerate(row.cells[column]):
                    key=f'_records.line_items[{index}].{column}:{part}'
                    evidence=Evidence(ref=f'{doc.doc_code}.{key}',doc_code=doc.doc_code,field=key,value=value,
                        file=proof.file,page=source.page,bbox=source.bbox,quote=source.quote,verification='reviewer')
                    sources.append(evidence);refs[column].append(evidence.ref)
            published.append(dict(value=row.value.model_dump(exclude_none=True),refs=refs))
        for evidence in sources:
            doc.fields[evidence.field]=evidence.value;doc.sources[evidence.field]=evidence
        doc.fields[META]=dict(status='ready',issues=[],rows=published,collection=deepcopy(payload.values),
                             verification='reviewer',audit_id=record['audit_id'])
    except (ValueError,TypeError,KeyError):
        doc.fields[META]=dict(status='needs_review',issues=['人工整表核读与当前原件、字段或完整逐格出处不符，请重新核实'],rows=[])
