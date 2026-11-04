"""Typed business rows and per-cell provenance; no inferred scalar aggregation."""
from copy import deepcopy
from html.parser import HTMLParser
import hashlib
from typing import Annotated
import math
import re
import unicodedata

from pydantic import BaseModel,BeforeValidator,ConfigDict,Field,ValidationError

from .normalization import compact,equivalent,normalize


class _OcrQuoteText(HTMLParser):
    """Read OCR HTML presentation while keeping cell boundaries distinct."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts=[]

    def handle_starttag(self,tag,attrs):
        if tag in {'table','thead','tbody','tfoot','tr','td','th'}:self.parts.append('\0')
        elif tag in {'br','p','div'}:self.parts.append(' ')
        elif tag not in {'span','b','strong','i','em','u','sup','sub'}:
            self.parts.append(self.get_starttag_text())

    def handle_endtag(self,tag):
        if tag in {'table','thead','tbody','tfoot','tr','td','th'}:self.parts.append('\0')
        elif tag in {'p','div'}:self.parts.append(' ')
        elif tag not in {'br','span','b','strong','i','em','u','sup','sub'}:
            self.parts.append('</'+tag+'>')

    def handle_data(self,data):
        self.parts.append(data)


def ocr_quote_text(text):
    """Comparison view only; never replace stored OCR blocks or literal quotes."""
    if not re.search(r'</?(?:table|thead|tbody|tfoot|tr|td|th|br|p|div|span|b|strong|i|em|u|sup|sub)\b[^>]*>'
                     r'|&(?:#[0-9]+|#x[0-9a-f]+|[a-z]+);',text,re.I):
        return text
    parser=_OcrQuoteText()
    parser.feed(text)
    parser.close()
    return ''.join(parser.parts).strip(' \t\r\n\0')


Money=Annotated[str,BeforeValidator(lambda v:normalize(v,'money'))]
Currency=Annotated[str,BeforeValidator(lambda v:normalize(v,'currency_code'))]
def _text(value):
    if not isinstance(value,str):raise ValueError('text required')
    return value.strip()


def valid_bbox(box):
    return (isinstance(box,list) and len(box)==4 and
        all(isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) for v in box) and
        0<=box[0]<box[2]<=1 and 0<=box[1]<box[3]<=1)


def column_value(value,column):
    if column in ROW_TYPES:return normalize(value,ROW_TYPES[column])
    text=unicodedata.normalize('NFKC',_text(value))
    if column in {'name_local','short_name'}:
        # These columns exclude the printed wrapping label parentheses, but retain
        # parentheses that are part of the legal name or alias itself.
        if text.startswith('(') and text.endswith(')'):
            depth=0;outer=True
            for char in text[:-1]:
                depth+=(char=='(')-(char==')')
                if depth==0:outer=False;break
            if outer:text=text[1:-1].strip()
        elif text.endswith(')') and text.count(')')==text.count('(')+1:text=text[:-1].strip()
        elif text.startswith('(') and text.count('(')==text.count(')')+1:text=text[1:].strip()
    if column=='facility_name':
        text=re.sub(r'^\s*\((?:\d+|[a-zA-Z])\)\s*','',text).rstrip(' :：')
        if compact(text)=='anaggregatefacilityamountof':text='aggregate Facility amount'
    return text


Text=Annotated[str,BeforeValidator(_text),Field(min_length=1,max_length=4000)]
Alias=Annotated[Text,BeforeValidator(lambda v:column_value(v,'short_name'))]
LocalName=Annotated[Text,BeforeValidator(lambda v:column_value(v,'name_local'))]
FacilityName=Annotated[Text,BeforeValidator(lambda v:column_value(v,'facility_name'))]


class BusinessRow(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)


class Borrower(BusinessRow):
    name: Text
    short_name: Alias|None=None
    name_local: LocalName|None=None


class FacilityLimit(BusinessRow):
    facility_name: FacilityName
    amount: Money
    currency: Currency


class BorrowerAllocation(FacilityLimit):
    borrower_name: Text


class FacilityTerm(BusinessRow):
    facility_name: FacilityName
    clause_heading: Text
    clause_text: Annotated[str,BeforeValidator(_text),Field(min_length=1,max_length=16000)]


class InvoiceItem(BusinessRow):
    line_no: Annotated[Text, Field(pattern=r'^[1-9][0-9]{0,3}$')]
    description: Text
    quantity: Annotated[str, BeforeValidator(lambda v:normalize(v,'decimal'))]
    unit: Annotated[str, BeforeValidator(lambda v:normalize(v,'unit'))]
    unit_price: Annotated[str, BeforeValidator(lambda v:normalize(v,'decimal'))]
    amount: Money
    currency: Currency


class GoodsItem(InvoiceItem):
    # A missing printed number is not an invitation to invent one.
    line_no: Annotated[Text, Field(pattern=r'^[1-9][0-9]{0,3}$')] | None = None


ROW_MODELS={'borrowers':Borrower,'facility_limits':FacilityLimit,'borrower_allocations':BorrowerAllocation,
            'facility_terms':FacilityTerm, 'numbered_invoice_items':InvoiceItem, 'goods_items':GoodsItem}
ROW_TYPES={'amount':'money','currency':'currency_code','quantity':'decimal',
           'unit_price':'decimal','unit':'unit'}
ROW_KEYS={'borrowers':('name',),'facility_limits':('facility_name',),
          'borrower_allocations':('facility_name','borrower_name'),
          'facility_terms':('facility_name','clause_heading'), 'numbered_invoice_items':('line_no',),
          'goods_items':('description',)}
PROVENANCE={'block_ids','raw_values','cell_sources'}


def row_schema(key):
    return ROW_MODELS[key].model_json_schema()


def normalize_record(row,key):
    if not isinstance(row,dict):raise ValueError('invalid business row')
    values={k:v for k,v in row.items() if k not in PROVENANCE}
    try:normalized=ROW_MODELS[key].model_validate(values).model_dump(exclude_none=True)
    except ValidationError:raise ValueError('invalid business row') from None
    return {**normalized,**{k:deepcopy(v) for k,v in row.items() if k in PROVENANCE}}


def normalize_records(value,key):
    if not isinstance(value,list) or len(value)>200:raise ValueError('invalid business rows')
    return [normalize_record(row,key) for row in value]


def _image_sources(source, raw, pages):
    """Bind model transcription to submitted images, never model coordinates."""
    if not isinstance(raw,str) or not raw.strip():return [],[]
    by_page={p.number:p for p in pages}
    number=source.get('page')
    if number is None and 'page' not in source and len(pages)==1:number=pages[0].number
    if type(number) is not int or number not in by_page:return [],['CELL_IMAGE_PAGE_INVALID']
    numbers=source.get('image_pages',[number])
    if (not isinstance(numbers,list) or not numbers or number not in numbers or
            not all(type(n) is int and n in by_page for n in numbers)):
        return [],['CELL_IMAGE_PAGE_INVALID']
    if not all(by_page[n].image for n in numbers):return [],['CELL_IMAGE_UNAVAILABLE']
    return [dict(block_id=None,page=n,bbox=None,text=raw,score=None,method='vision_image',
                 text_origin='model_transcription',image_sha256=hashlib.sha256(by_page[n].image).hexdigest())
            for n in dict.fromkeys(numbers)],[]


def validate_record(row,key,pages):
    by_id={b.id:(p,b) for p in pages for b in p.blocks}
    issues=[];values={};evidence={};valid_schema=True
    try:normalized=normalize_record(row,key)
    except ValueError:
        # A malformed amount must not hide the party and its registered source.
        # Partial cells are display-only; the row never obtains a typed value.
        valid_schema=False;issues.append('INVALID_ROW_SCHEMA')
        normalized={k:v for k,v in (row.items() if isinstance(row,dict) else [])
                    if k in ROW_MODELS[key].model_fields and isinstance(v,str)}
    if not isinstance(row,dict):row={}
    cell_sources=row.get('cell_sources',{})
    if not isinstance(cell_sources,dict):cell_sources={}
    for column,value in normalized.items():
        if column in PROVENANCE:continue
        source=cell_sources.get(column)
        if not isinstance(source,dict):source={}
        ids=source.get('block_ids',[]);raw=source.get('raw_value')
        cell_issues=[]
        if not isinstance(ids,list) or not ids or not all(isinstance(i,str) and i in by_id for i in ids):
            cell_issues.append('CELL_EVIDENCE_MISSING');ids=[]
        text=' '.join(ocr_quote_text(by_id[i][1].text) for i in ids)
        quote=ocr_quote_text(raw) if isinstance(raw,str) else None
        grounded=isinstance(quote,str) and bool(quote.strip()) and compact(quote) in compact(text)
        if grounded and (column in {'line_no','quantity','unit_price','amount'}):
            # A quote of "1" inside "14", or "2,000" inside "12,000",
            # cannot establish a numeric cell even when the digits align.
            grounded=bool(re.search(r'(?<![0-9])(?<![0-9][.,])'+re.escape(compact(quote))+r'(?![0-9]|[.,][0-9])',compact(text)))
        if not grounded:
            cell_issues.append('CELL_QUOTE_NOT_GROUNDED')
        # Compare the literal value even for image-only cells; provenance gaps do
        # not justify substituting a different amount or party.
        if isinstance(raw,str) and raw.strip():
            try:
                if not equivalent(column_value(quote,column),value):
                    cell_issues.append('CELL_VALUE_SOURCE_MISMATCH')
            except (ValueError,TypeError):cell_issues.append('CELL_VALUE_SOURCE_MISMATCH')
        source_blocks=[by_id[i][1] for i in ids]
        if any(b.bbox_issue=='EVIDENCE_BBOX_MISSING' or (b.bbox is None and not b.bbox_issue) for b in source_blocks):
            cell_issues.append('CELL_BBOX_MISSING')
        if any(b.bbox_issue=='INVALID_EVIDENCE_COORDINATES' or (b.bbox is not None and not valid_bbox(b.bbox)) for b in source_blocks):
            cell_issues.append('CELL_BBOX_INVALID')
        scores=[by_id[i][1].score for i in ids if isinstance(by_id[i][1].score,(int,float))]
        if scores and min(scores)<.85:cell_issues.append('LOW_OCR_SCORE')
        ocr_sources=[dict(block_id=i,page=by_id[i][0].number,bbox=by_id[i][1].bbox,text=by_id[i][1].text,
                         method=by_id[i][1].method,score=by_id[i][1].score) for i in ids]
        sources=ocr_sources
        if not grounded:
            images,image_issues=_image_sources(source,raw,pages)
            cell_issues.extend(image_issues)
            if images:
                sources=images
                cell_issues.append('IMAGE_TRANSCRIPTION_UNVERIFIED')
        evidence[column]=dict(value=value,raw_value=raw,issues=cell_issues,sources=sources)
        if sources is not ocr_sources and ocr_sources:evidence[column]['ocr_sources']=ocr_sources
        issues.extend(cell_issues);values[column]=value
    if 'amount' in evidence and 'currency' in evidence:
        amount_raw=evidence['amount'].get('raw_value')
        explicit=re.match(r'^\s*(USD|CNY|RMB|EUR|HKD|GBP|JPY|人民币|美元|欧元|港币|英镑|日元)',amount_raw if isinstance(amount_raw,str) else '',re.I)
        if explicit and normalize(explicit.group(1),'currency_code')!=values['currency']:
            issues.append('AMOUNT_CURRENCY_MISMATCH')
    # Keep typed values and their literal source quotes; coordinates are server-owned.
    values['cell_sources']={column:dict(raw_value=cell['raw_value'],
        block_ids=[s['block_id'] for s in cell['sources'] if s.get('block_id') is not None],
        **({'page':cell['sources'][0]['page']} if cell['sources'] else {}),
        **({'image_pages':[s['page'] for s in cell['sources']]} if
           any(s.get('method')=='vision_image' for s in cell['sources']) else {}))
        for column,cell in evidence.items()}
    values['block_ids']=list(dict.fromkeys(s['block_id'] for e in evidence.values() for s in e['sources'] if s.get('block_id') is not None))
    if key=='borrower_allocations':
        names=evidence.get('borrower_name',{}).get('sources',[])
        amounts=evidence.get('amount',{}).get('sources',[])
        # Borrower and its amount must be in the same physical table row; the
        # facility heading may legitimately be on the previous page.
        aligned=bool(names and amounts) and any(
            n['page']==a['page'] and valid_bbox(n.get('bbox')) and valid_bbox(a.get('bbox')) and
            max(n['bbox'][1],a['bbox'][1])<=min(n['bbox'][3],a['bbox'][3])+.003
            for n in names for a in amounts)
        if not aligned:issues.append('ALLOCATION_ROW_ALIGNMENT_UNPROVEN')
    if key in {'numbered_invoice_items','goods_items'}:
        # Description can continue on the next page, and unit/currency can be
        # in the table header. The row number and three numeric cells must align.
        anchor='line_no' if values.get('line_no') else 'description'
        columns=[evidence.get(k,{}).get('sources',[]) for k in (anchor,'quantity','unit_price','amount')]
        anchors=columns[0]
        aligned=bool(anchors) and all(any(
            a['page']==s['page'] and valid_bbox(a.get('bbox')) and valid_bbox(s.get('bbox')) and
            max(a['bbox'][1],s['bbox'][1]) <= min(a['bbox'][3],s['bbox'][3])+.003
            for a in anchors for s in sources) for sources in columns[1:])
        if not aligned:issues.append('INVOICE_ROW_ALIGNMENT_UNPROVEN')
    return dict(value=values if valid_schema else None,status='accepted' if not issues else 'needs_review',issues=list(dict.fromkeys(issues)),
                original=deepcopy(row),cells=evidence)


def merge_records(key,records):
    """Deduplicate exact repeats; different rows append, contradictory cells conflict.

    Two chunks with different sets of rows are not two competing scalar values.
    No missing cell is filled from another row or document.
    """
    merged=[]
    for record in records:
        value=record.get('value')
        identity=tuple(compact(value.get(k,'')) for k in ROW_KEYS[key]) if value else None
        if key=='goods_items' and value:
            # Internal response position identifies physical unnumbered rows;
            # identical business values can legitimately occur more than once.
            identity=(record.get('focus_page'),record.get('row_index'))
        duplicate=next((r for r in merged if value and r.get('value') and
            (key!='goods_items' or r.get('identity')==list(identity)) and
            equivalent({k:v for k,v in value.items() if k not in PROVENANCE},
                       {k:v for k,v in r['value'].items() if k not in PROVENANCE})),None)
        if duplicate:
            if duplicate['status']=='needs_review' and record['status']=='accepted':
                previous=deepcopy(duplicate);duplicate.clear();duplicate.update(deepcopy(record))
                duplicate['identity']=list(identity)
                duplicate['repeated_evidence']=[previous]
            else:duplicate.setdefault('repeated_evidence',[]).append(deepcopy(record))
            continue
        current=deepcopy(record)
        current['identity']=list(identity) if identity else None
        for previous in merged:
            if identity and previous.get('identity')==list(identity):
                for r in (previous,current):
                    r['status']='conflict'
                    if 'CONFLICTING_ROW_VALUES' not in r['issues']:r['issues'].append('CONFLICTING_ROW_VALUES')
        merged.append(current)
    return merged
