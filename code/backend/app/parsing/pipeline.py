"""OCR -> field semantics -> targeted pixel verification -> validated evidence DTO."""
from collections import defaultdict
from copy import deepcopy
from dataclasses import replace, asdict
from pathlib import Path
from html.parser import HTMLParser
import hashlib
import json
import math
import re
import time
import unicodedata
import uuid

from .config import ParserSettings, get_settings
from .cache import ResultCache, file_digest, context_version
from .contracts import Block, InlineObject, ParseError
from .field_policy import AUTO_ADOPTION_BASIS, auto_accept, is_auto_field
from .normalization import compact, equivalent, field_equivalent, identifier_source_check, normalize, normalize_source, normalize_choice, selection_label, _source_without_label
from .preprocess import prepare
from .providers import OpenAICompatibleVisionProvider, RoutedOcrProvider
from .registry import FIELDS, SCHEMA_VERSION, TYPE_LABELS, guess_type
from .review_registry import scoped_pipeline, scoped_result, definition_version
from .regional import crop_page,remap_blocks,upscale_page
from .visual_correction import correction_crop,validate_transcription
from .structured import extract_structures
from .terms import extract_terms
from .source_geometry import (block_source, locate_quote, page_sources,
                              transform_geometry, without_character_geometry)


def _chunks(items,size,overlap=0):
    chunks=[]
    for i in range(0,len(items),max(1,size-overlap)):
        chunks.append(items[i:i+size])
        if i+size>=len(items):break
    return chunks


def _visual_observations(raw, pages, source_sha256):
    """Bind visual transcriptions to actual input images, never to OCR blocks."""
    images={page.number:hashlib.sha256(page.image).hexdigest() for page in pages}
    observations=[]
    for item in raw if isinstance(raw,list) else []:
        if (not isinstance(item,dict) or type(item.get('page')) is not int
                or item['page'] not in images or not isinstance(item.get('text'),str)
                or not item['text'].strip()
                or item.get('visual_state') not in {'clear','selected','unselected','deleted','ambiguous'}):
            continue
        observations.append(dict(label=item.get('label') if isinstance(item.get('label'),str) else '',
            text=item['text'],page=item['page'],visual_state=item['visual_state'],
            reason=item.get('reason') if isinstance(item.get('reason'),str) else '',
            source_sha256=source_sha256,image_sha256=images[item['page']],
            method='vision_image',source_kind='model_visual_observation',text_origin='model_transcription',
            block_id=None,bbox=None))
    return observations


def _valid_bbox(box):
    return (isinstance(box,list) and len(box)==4 and
        all(isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) for v in box) and
        0<=box[0]<box[2]<=1 and 0<=box[1]<box[3]<=1)


def page_quality(page):
    bins={'lt_085':0,'085_to_095':0,'ge_095':0}
    valid_boxes=0
    for block in page.blocks:
        valid_boxes+=_valid_bbox(block.bbox)
        if isinstance(block.score,(int,float)) and block.score<.85:bins['lt_085']+=1
        elif isinstance(block.score,(int,float)) and block.score<.95:bins['085_to_095']+=1
        elif isinstance(block.score,(int,float)):bins['ge_095']+=1
    if not page.needs_ocr:status='not_requested'
    elif any(code!='PDF_TEXT_EXTRACTION_FAILED' for code in page.errors):status='failed'
    elif page.blocks:status='completed'
    else:status='empty'
    checkbox_objects=[item for item in page.inline_objects if item.type=='checkbox']
    missing_boxes=sum(b.bbox_issue=='EVIDENCE_BBOX_MISSING' or (b.bbox is None and not b.bbox_issue) for b in page.blocks)
    invalid_boxes=sum(b.bbox_issue=='INVALID_EVIDENCE_COORDINATES' or
        (b.bbox is not None and not _valid_bbox(b.bbox)) for b in page.blocks)
    return dict(page=page.number,width=page.width,height=page.height,ocr_required=page.needs_ocr,
        ocr_status=status,block_count=len(page.blocks),recognized_character_count=sum(len(b.text.strip()) for b in page.blocks),
        valid_box_count=valid_boxes,invalid_box_count=len(page.blocks)-valid_boxes,
        missing_box_count=missing_boxes,invalid_geometry_count=invalid_boxes,score_bins=bins,
        checkbox_object_count=len(checkbox_objects),
        checkbox_object_valid_box_count=sum(_valid_bbox(item.bbox) for item in checkbox_objects),
        inline_object_warning_codes=list(page.inline_object_warnings),
        error_codes=list(page.errors),ocr_provider_attempts=list(page.ocr_provider_attempts))


def field_quality(field,regional_attempts=()):
    candidates=field.get('candidates') or []
    issue_counts=defaultdict(int)
    method_counts=defaultdict(int)
    attempt_status_counts=defaultdict(int)
    attempt_failure_counts=defaultdict(int)
    active_count=0
    key=field.get('key')
    attempts=[a for a in regional_attempts if isinstance(a,dict) and key in (a.get('keys') or [])]
    for candidate in candidates:
        if not isinstance(candidate,dict):continue
        active_count+=not candidate.get('superseded',False)
        method=candidate.get('method')
        if method in {'ocr_semantic','vision','regional_ocr','blind_region_pixels'}:
            method_counts[method]+=1
        for code in set(candidate.get('issues') or []):
            if isinstance(code,str) and code and code==code.upper() and code.replace('_','').isalnum():
                issue_counts[code]+=1
    for attempt in attempts:
        status=attempt.get('status')
        if status in {'started','completed','accepted','needs_review','failed'}:
            attempt_status_counts[status]+=1
        code=attempt.get('code')
        if isinstance(code,str) and code and code==code.upper() and code.replace('_','').isalnum():
            attempt_failure_counts[code]+=1
    source=field.get('source') if isinstance(field.get('source'),dict) else {}
    page=source.get('page')
    return dict(key=key,data_type=field.get('data_type'),status=field.get('status'),
        required=bool(field.get('required')),value_present=field.get('value') not in (None,'',[]),
        candidate_count=len(candidates),active_candidate_count=active_count,
        candidate_method_counts=dict(sorted(method_counts.items())),
        candidate_issue_counts=dict(sorted(issue_counts.items())),
        regional_attempt_count=len(attempts),regional_attempt_status_counts=dict(sorted(attempt_status_counts.items())),
        regional_attempt_failure_counts=dict(sorted(attempt_failure_counts.items())),
        field_issue_codes=sorted(code for code in (field.get('issues') or [])
            if isinstance(code,str) and code and code==code.upper() and code.replace('_','').isalnum()),
        source_page_present=type(page) is int and page>0,source_box_valid=_valid_bbox(source.get('bbox')))


_SEGMENT_SPLIT = re.compile(r"[;；\n]+")

# Repair traces: kept on the candidate for audit, but they describe how the
# pipeline recovered a real quote, not a defect of the value.
_INFO_ONLY_ISSUES = {"EVIDENCE_REBOUND", "GROUNDED_LOOSE", "GROUNDED_SEGMENTS",
                     "VALUE_RECOVERED_FROM_RAW"}


def _loose(value):
    """Compare text ignoring whitespace, punctuation and width (NFKC).

    OCR and a language model rarely agree on semicolons, dashes or spacing, so the
    strict ``compact`` equality alone rejects quotes that are really present.
    """
    text = unicodedata.normalize("NFKC", str(value)).casefold()
    return re.sub(r"[\s\W_]+", "", text)


def _segments(raw):
    return [s.strip() for s in _SEGMENT_SPLIT.split(raw) if len(compact(s)) >= 3]


_LABEL_HINTS = ("请按", "请填写", "如适用", "按以下", "以下第", "请选择", "填列")


def _looks_like_label(value):
    """A printed form prompt is not the field's value.

    Line items on these forms are printed as ``label: (fill here)``; the semantic
    model often quotes the label itself.  Treating that as a value produces a
    confident-looking but useless cell, so it is rejected explicitly.
    """
    if not isinstance(value, str):
        return False
    text = value.strip()
    if not text:
        return False
    if text.endswith((":", "：")):
        return True
    if any(hint in text for hint in _LABEL_HINTS):
        return True
    return False


def _recover_value(raw, spec):
    """Derive a normalisable value from the provider's own source quote.

    Used only when the provider returned ``raw_value`` but no ``value``: the quote
    is still real evidence, so the pipeline extracts the typed value itself instead
    of dropping the field.  Callers must record VALUE_RECOVERED_FROM_RAW so a
    reviewer can tell machine recovery from a provider value.
    """
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    dtype = spec.get("data_type")
    if dtype == "list":
        parts = [p.strip(" .。") for p in _SEGMENT_SPLIT.split(text) if p.strip(" .。")]
        return parts or None
    if dtype in {"money", "decimal"}:
        # Do not guess a number out of a quote containing invoice IDs, totals or
        # a minus sign. Keep the full quote for the existing SDK to interpret.
        try:
            return normalize(text, dtype)
        except (ValueError, TypeError):
            return None
    if dtype == "date":
        dates = re.findall(r"(?<!\d)(?:\d{4}[-/.年]\d{1,2}[-/.月]\d{1,2}日?|"
                           r"\d{1,2}[-/.]\d{1,2}[-/.]\d{4}|"
                           r"\d{1,2}\.?\s+[A-Za-zÄÖÜäöüß]+\.?\s+\d{4}|"
                           r"[A-Za-zÄÖÜäöüß]+\.?\s+\d{1,2},?\s+\d{4})(?!\d)",
                           unicodedata.normalize("NFKC", text))
        # Recover a literal singleton, never choose signing versus maturity or
        # silently ignore another date because its day/month order is ambiguous.
        if len(dates)!=1:return None
        try:return normalize(dates[0], "date")
        except (ValueError,TypeError):return None
    if dtype == "account":
        match = re.search(r"[A-Za-z0-9][A-Za-z0-9 -]{5,}", unicodedata.normalize("NFKC", text))
        if not match:
            return None
        try:
            return normalize(match.group(0), "account")
        except (ValueError, TypeError):
            return None
    if dtype in {"rows"}:
        return None
    if _looks_like_label(text):
        return None
    return text


def _rebind_blocks(raw, pages, spec):
    """Locate the provider's quote inside OCR blocks when it sent no usable ids.

    Only textual evidence is bound: a quote must occur in page text, whole or as
    its own clauses.  Callers record EVIDENCE_REBOUND so the binding stays visible.
    """
    if not isinstance(raw, str) or not raw.strip():
        return []
    target = compact(raw)
    hits = [b.id for p in pages for b in p.blocks if target and target in compact(b.text)]
    if hits:
        return hits[:8]
    loose_target = _loose(raw)
    hits = [b.id for p in pages for b in p.blocks if loose_target and len(loose_target) >= 6
            and loose_target in _loose(b.text)]
    if hits:
        return hits[:8]
    segs = _segments(raw)
    if not segs:
        return []
    matched = []
    for seg in segs:
        seg_compact = compact(seg)
        seg_loose = _loose(seg)
        found = None
        for p in pages:
            for b in p.blocks:
                text_compact, text_loose = compact(b.text), _loose(b.text)
                if seg_compact in text_compact or (len(seg_loose) >= 6 and seg_loose in text_loose):
                    found = b.id
                    break
            if found:
                break
        if found and found not in matched:
            matched.append(found)
    # Require real coverage: one clause of many is not enough evidence.
    if len(segs) <= 2:
        return matched if len(matched) >= 1 else []
    return matched if len(matched) >= max(2, math.ceil(len(segs) * 0.6)) else []


def _grounded(raw, evidence_text):
    """Layered grounding: exact, punctuation-tolerant, then per-clause."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    tight = compact(raw)
    if tight and tight in evidence_text:
        return "exact"
    loose_raw, loose_evidence = _loose(raw), _loose(evidence_text)
    if loose_raw and len(loose_raw) >= 4 and loose_raw in loose_evidence:
        return "loose"
    segs = _segments(raw)
    if segs:
        hits = 0
        for seg in segs:
            seg_compact, seg_loose = compact(seg), _loose(seg)
            if seg_compact in evidence_text or (len(seg_loose) >= 4 and seg_loose in loose_evidence):
                hits += 1
        if hits == len(segs):
            return "segments"
    return None


def validate_candidate(candidate,spec,pages,method):
    """Provider output never supplies source coordinates or a trusted quality score."""
    by_id={b.id:(p,b) for p in pages for b in p.blocks}
    result=dict(candidate)
    result["method"]=method
    result["issues"]=[]
    result["source"]=None
    result["evidence"]=[]
    result.pop('identifier_boundary', None)
    ids=result.get("block_ids",[])
    if not isinstance(ids,list) or not ids or not all(isinstance(i,str) and i in by_id for i in ids):
        # The quote can still be located from page text; bind it instead of dropping
        # the candidate outright. The defect stays on record, so review can still see
        # that the provider cited a block id that does not exist.
        result["issues"].append("EVIDENCE_MISSING_OR_UNKNOWN")
        rebound=_rebind_blocks(result.get("raw_value"),pages,spec)
        if rebound:
            ids=rebound
            result["issues"].append("EVIDENCE_REBOUND")
        else:
            ids=[]
    result["block_ids"]=ids
    source_pages={by_id[i][0].number for i in ids}
    coordinate_issues={by_id[i][1].bbox_issue for i in ids if by_id[i][1].bbox_issue}
    if any(by_id[i][1].bbox_issue=='EVIDENCE_BBOX_MISSING' or
        (by_id[i][1].bbox is None and not by_id[i][1].bbox_issue) for i in ids):
        result["issues"].append("EVIDENCE_BBOX_MISSING")
    if any(by_id[i][1].bbox is not None and not _valid_bbox(by_id[i][1].bbox) for i in ids) or "INVALID_EVIDENCE_COORDINATES" in coordinate_issues:
        result["issues"].append("INVALID_EVIDENCE_COORDINATES")
    invalid_coordinates=any(not _valid_bbox(by_id[i][1].bbox) for i in ids)
    if spec["data_type"]!="rows" and len(source_pages)>1:
        result["issues"].append("EVIDENCE_SPANS_MULTIPLE_PAGES")
    state=result.get("visual_state","not_checked")
    if not isinstance(state,str): state="ambiguous"
    if state not in {"clear","selected","unselected","deleted","ambiguous","not_checked"}:
        state="ambiguous"
    result["visual_state"]=state
    if state in {"ambiguous","unselected","deleted"}:
        result["issues"].append("VISUAL_"+state.upper())
    if spec["visual"] and (method!="vision" or state=="not_checked"):
        result["issues"].append("VISUAL_REVIEW_REQUIRED")
    if spec.get('choices') and state!='selected':
        result['issues'].append('SELECTION_NOT_CONFIRMED')
    supplied=result.get("value")
    recovered=False
    if supplied in (None,"",[]):
        recovered_value=_recover_value(result.get("raw_value"),spec)
        if recovered_value not in (None,"",[]):
            supplied=recovered_value
            result["value"]=recovered_value
            recovered=True
    try:
        value=normalize(supplied,spec["data_type"])
        if value is not None and spec.get('choices'):value=normalize_choice(value,spec)
    except (ValueError,TypeError,OverflowError):
        value=None
        result["issues"].append("INVALID_FIELD_TYPE")
    if recovered and value is not None:
        result["issues"].append("VALUE_RECOVERED_FROM_RAW")
    if value is None:
        result["issues"].append("NO_VALUE")
    if isinstance(value,str) and _looks_like_label(value):
        # Never present a printed prompt as the field value.
        result["issues"].append("LABEL_TEXT_NOT_VALUE")
    result["normalized_value"]=value
    raw=result.get("raw_value")
    if not isinstance(raw,str): result["raw_value"]=None
    evidence=" ".join(by_id[i][1].text for i in ids)
    grounded_kind=_grounded(raw,compact(evidence)) if ids else None
    # 文字类字段用模糊/分段匹配命中也算"原文里有"，但要留痕提醒核对。
    # 视觉类字段的最终依据是像素而非 OCR 文本，横线、勾叉本来就不在文字里，
    # 因此不对它记这类提示，否则会把正常的图像核实结果染成可疑。
    if grounded_kind in {"loose","segments"} and method!='vision':
        result["issues"].append("GROUNDED_"+grounded_kind.upper())
    grounded=grounded_kind is not None
    if not grounded and isinstance(raw,str) and method=='vision' and state=='selected' and spec.get('choices'):
        # The OCR proves the option label; only pixels prove its effective mark.
        label=selection_label(raw)
        grounded=bool(label.strip()) and compact(label) in compact(evidence)
    if not grounded:
        result["issues"].append("RAW_VALUE_NOT_GROUNDED")
    else:
        identifier_check = identifier_source_check(raw, spec, [by_id[i][1].text for i in ids])
        if not identifier_check['complete']:
            result['issues'].append('IDENTIFIER_SOURCE_INCOMPLETE')
            if identifier_check.get('boundary'):
                result['identifier_boundary'] = identifier_check['boundary']
    # This gate checks OCR grounding. A separate, auditable blind pixel pass can
    # support a correction; this function never silently rewrites OCR tokens.
    if grounded and not recovered and spec["data_type"] in {"money","decimal","date","account","currency_code","unit"}:
        try:
            if not field_equivalent(normalize_source(raw,spec),value,spec):
                result["issues"].append("VALUE_SOURCE_MISMATCH")
        except (ValueError,TypeError):
            result["issues"].append("VALUE_SOURCE_MISMATCH")
    if grounded and spec["data_type"]=="text":
        try:
            if compact(value)!=compact(normalize_source(raw,spec)):
                result["issues"].append("VALUE_SOURCE_MISMATCH")
        except (ValueError,TypeError):
            result["issues"].append("VALUE_SOURCE_MISMATCH")
    if value and spec["data_type"]=="list":
        for item in value:
            # Currency aliases may normalize, but every member needs its own token.
            tokens=compact(evidence)
            aliases={"CNY":["CNY","RMB","人民币"],"USD":["USD","美元"]}.get(item,[item])
            if not any(compact(a) in tokens for a in aliases):
                result["issues"].append("LIST_ITEM_NOT_GROUNDED")
    if value and spec["data_type"]=="rows":
        numeric={"amount":"money","quantity":"decimal","unit_price":"decimal","facility_amount":"money","currency":"currency_code"}
        for row in value:
            row_ids=row.get("block_ids",[])
            if not isinstance(row_ids,list) or not row_ids or not all(isinstance(i,str) and i in ids for i in row_ids):
                result["issues"].append("ROW_EVIDENCE_MISSING")
                continue
            row_text=" ".join(by_id[i][1].text for i in row_ids)
            raw_values=row.get("raw_values",{})
            for key,cell in row.items():
                if key in {"block_ids","raw_values"} or cell is None or cell=="": continue
                cell_raw=raw_values.get(key,cell) if isinstance(raw_values,dict) else cell
                if not isinstance(cell_raw,str) or compact(cell_raw) not in compact(row_text):
                    result["issues"].append("ROW_CELL_NOT_GROUNDED")
                    continue
                try:
                    if not equivalent(normalize(cell_raw,numeric.get(key,"text")),normalize(cell,numeric.get(key,"text"))):
                        result["issues"].append("ROW_VALUE_SOURCE_MISMATCH")
                except (ValueError,TypeError): result["issues"].append("ROW_VALUE_SOURCE_MISMATCH")
    scores=[by_id[i][1].score for i in ids if isinstance(by_id[i][1].score,(int,float))]
    if scores and min(scores)<0.85:
        result["issues"].append("LOW_OCR_SCORE")
    result["evidence"]=[dict(block_id=i,page=by_id[i][0].number,bbox=by_id[i][1].bbox,
        text=by_id[i][1].text,score=by_id[i][1].score,method=by_id[i][1].method) for i in ids]
    if ids and not invalid_coordinates and len(source_pages)==1:
        page=by_id[ids[0]][0].number
        boxes=[by_id[i][1].bbox for i in ids if by_id[i][0].number==page]
        result["source"]=dict(page=page,bbox=[min(b[0] for b in boxes),min(b[1] for b in boxes),max(b[2] for b in boxes),max(b[3] for b in boxes)])
        location=locate_quote([block_source(by_id[i][1],page) for i in ids],
                              result.get('raw_value'),page)
        if location:result['source']=location
        elif any(by_id[i][1].source_geometry for i in ids):
            result['source']=dict(page=page,bbox=None)
    if method=="vision" and (not grounded or not ids):
        # A visual reading can supplement missing or incorrect OCR. Record the
        # submitted image, not a fabricated OCR block/box or a verified quote.
        number=result.get("page")
        if "page" not in result and len(pages)==1:
            number=pages[0].number
        image_page=next((p for p in pages if type(number) is int and p.number==number),None)
        if image_page is None:
            result["issues"].append("IMAGE_EVIDENCE_PAGE_MISSING")
        elif isinstance(raw,str) and raw.strip() and image_page.image:
            result["evidence"].append(dict(block_id=None,page=number,bbox=None,
                text=raw,score=None,method="vision_image",text_origin="model_transcription",
                image_sha256=hashlib.sha256(image_page.image).hexdigest()))
            result["issues"].append("IMAGE_TRANSCRIPTION_UNVERIFIED")
            # A mismatched OCR block cannot locate the image reading's value.
            result["source"]=None
        result["location_status"]="unavailable"
    return result


# Why a field ended without an accepted value. Kept apart from the field status
# so "the original does not carry it" is never reported as "we could not read it".
ABSENCE_NOT_PRESENT = "not_present"
ABSENCE_LOW_SCORE = "low_ocr_score"
ABSENCE_OBSCURED = "obscured"
ABSENCE_UNVERIFIED = "visual_unverified"
ABSENCE_UNREADABLE = "ocr_unreadable"
ABSENCE_UNKNOWN = "unknown"

# A page/chunk failure means nothing can be concluded about the original text.
_READ_FAILURE_CODES = {
    "OCR_NOT_CONFIGURED","OCR_REQUEST_FAILED","OCR_NO_TEXT","OCR_INVALID_RESPONSE","OCR_INVALID_BLOCK",
    "TEXTIN_NOT_CONFIGURED","TEXTIN_SDK_UNAVAILABLE","TEXTIN_UPLOAD_NOT_AUTHORIZED","TEXTIN_REQUEST_FAILED",
    "TEXTIN_INVALID_RESPONSE","TEXTIN_INVALID_BLOCK","TEXTIN_INVALID_PAGE",
    "IFC_OCR_HAS_NO_TEXT","VISION_IMAGE_NOT_AUTHORIZED","SEMANTIC_MODEL_NOT_CONFIGURED",
}

# Capability diagnostics: they tell the reader that a channel was unavailable, not
# that the original failed to parse. They never qualify a retry and never block caching.
_NONFATAL_ERROR_CODES = {"VISION_IMAGE_NOT_AUTHORIZED"}


def absence_kind(spec,candidates,page_failed=False):
    """Evidence-based reason a field has no accepted value.

    Missing candidates or located evidence do not establish absence in the
    original. A read failure is reported separately; other gaps stay unknown.
    """
    codes={code for candidate in candidates for code in (candidate.get("issues") or [])}
    located=any(candidate.get("evidence") for candidate in candidates)
    if codes & _READ_FAILURE_CODES or (page_failed and not located):
        return ABSENCE_UNREADABLE
    if "LOW_OCR_SCORE" in codes:
        return ABSENCE_LOW_SCORE
    if "VISUAL_AMBIGUOUS" in codes or any(candidate.get("visual_state")=="ambiguous" for candidate in candidates):
        return ABSENCE_OBSCURED
    return ABSENCE_UNKNOWN


def output_value(spec,candidate,normalized):
    """落在表里、给人看的那个值。

    汇款人账号**保留原件里的分隔符**（如 012-345678-901），业务员照着原件核对
    时一位一位对得上；内部比较仍然用去分隔符的 normalized_value，所以不影响判重
    与冲突检测。其它账号字段维持规范化写法，避免扰动核对侧已有的比对口径。
    """
    if candidate is None or normalized in (None,"",[]) or spec.get("data_type")!="account":
        return normalized
    if spec.get("key")!="payment_account":
        return normalized
    raw=candidate.get("raw_value")
    if not isinstance(raw,str) or not raw.strip():
        return normalized
    text=re.sub(r"\s+","",unicodedata.normalize("NFKC",_source_without_label(raw,spec))).strip()
    if not text or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9\-]*",text):
        return normalized
    if not any(char.isdigit() for char in text):
        return normalized
    if text.replace("-","").casefold()!=str(normalized).replace("-","").casefold():
        return normalized
    return text


def _candidate_matches_value(spec,candidate_value,field_value):
    """候选的归一化值是否就是字段上的那个值（账号按去分隔符比较）。"""
    if candidate_value in (None,"",[]) or field_value in (None,"",[]):
        return False
    if spec and spec.get("data_type")=="account":
        return (compact(candidate_value).replace("-","")==compact(field_value).replace("-",""))
    return candidate_value==field_value


def resolve(spec,candidates,page_failed=False):
    def inactive(c):
        state=c.get('visual_state')
        return bool(spec.get('choices')) and c.get('method')=='vision' and state in {'deleted','unselected'} and set(c['issues']).issubset({'VISUAL_'+state.upper(),'SELECTION_NOT_CONFIRMED'})
    # Keep evidence scope on every candidate. A FACILITY_LETTER may contain
    # independent Purpose clauses (for example revolver p28 and discount p34).
    # The selected field value is only one decision; callers must still see
    # the other real clauses and their page provenance.
    scoped_candidates=[]
    for candidate in candidates:
        candidate=dict(candidate)
        pages=sorted({e.get('page') for e in (candidate.get('evidence') or [])
                      if isinstance(e,dict) and isinstance(e.get('page'),int)})
        if pages:
            candidate.setdefault('scope', {'pages': pages})
        scoped_candidates.append(candidate)
    candidates=scoped_candidates
    meaningful=[c for c in candidates if c.get("normalized_value") is not None
                and not c.get("absence_option") and not inactive(c)]
    # Repair traces stay on the candidate for audit, but they are not defects: the
    # value is still grounded in OCR text that the pipeline located itself.
    def blocking(candidate):
        codes=candidate.get("issues") or []
        rebound="EVIDENCE_REBOUND" in codes
        return [code for code in codes if code not in _INFO_ONLY_ISSUES
                # 引用了不存在的块，但原文里已重新定位到：瑕疵由 EVIDENCE_REBOUND
                # 留痕，不因此丢掉这个值（仍需人工复核）。
                and not (rebound and code=="EVIDENCE_MISSING_OR_UNKNOWN")]
    valid=[c for c in meaningful if not blocking(c)]
    # Suggestions must be stable and evidence-led.  This ranking only chooses
    # which candidate to display as a suggestion; it never clears a conflict.
    method_rank={'blind_region_pixels':4,'vision':3,'regional_ocr':2,'ocr_semantic':1}
    def evidence_score(candidate):
        scores=[]
        for evidence in candidate.get('evidence') or []:
            if not isinstance(evidence,dict):
                continue
            try:
                score=float(evidence.get('score'))
            except (TypeError,ValueError):
                continue
            if math.isfinite(score):
                scores.append(score)
        return min(scores,default=0.0)
    def rank(candidate):
        return (int(not blocking(candidate)), len(candidate.get('evidence') or []),
                method_rank.get(candidate.get('method'),0),
                evidence_score(candidate))
    chosen=max(valid or meaningful, key=rank) if (valid or meaningful) else None

    country_aliases={
        '中国':'china','中华人民共和国':'china','prc':'china','p.r.c.':'china',
        '德国':'germany','deutschland':'germany','联邦德国':'germany',
        '美国':'unitedstates','usa':'unitedstates','u.s.a.':'unitedstates','unitedstates':'unitedstates',
        '英国':'unitedkingdom','uk':'unitedkingdom','u.k.':'unitedkingdom','greatbritain':'unitedkingdom',
        '香港':'hongkong','hongkong':'hongkong',
        'republicofkorea':'republicofkorea','korea,republicof':'republicofkorea',
        'korearepublicof':'republicofkorea',
    }
    def comparable(value):
        if spec.get('key') not in {'country_of_departure','payee_bank_country'}:
            return value
        key=compact(value)
        return country_aliases.get(key,key)
    values=[]
    for c in meaningful:
        value=c["normalized_value"]
        if not any(field_equivalent(comparable(value),comparable(v),spec) for v in values): values.append(value)
    conflict=len(values)>1
    # A deleted option is evidence of a possible old value, never an automatic fact.
    if conflict:
        status="conflict"
    elif chosen is None:
        status="missing"
    elif blocking(chosen):
        # 采信口径（2026-10-28）：只要值本身站得住（原文可核、格式可过、没有互相矛盾）
        # 就直接成为工作值，不再逐个等人点确认；真出错由下游规则和跨单据比对发现。
        status="accepted" if auto_accept(spec,chosen) else "needs_review"
    else:
        status="accepted"
    auto_accepted=status=="accepted" and bool(blocking(chosen))
    # Keep a usable suggestion separate from the effective rule value.  A field
    # with evidence but unresolved issues must remain prefillable without becoming
    # an accepted fact.
    suggested_value=output_value(spec,chosen,chosen["normalized_value"]) if chosen else None
    value=suggested_value if chosen and status=="accepted" else None
    selected_candidate_id=(chosen.get("candidate_id") if chosen else None)
    if selected_candidate_id is None and chosen:
        selected_candidate_id="|".join([
            str(chosen.get("method") or "unknown"),
            ",".join(str(x) for x in (chosen.get("block_ids") or [])),
            str((chosen.get("source") or {}).get("page") or ""),
        ])
    pages=sorted({e.get("page") for e in (chosen.get("evidence") or []) if isinstance(e,dict) and isinstance(e.get("page"),int)}) if chosen else []
    kind={"money":"currency","decimal":"number","list":"list","rows":"json"}.get(spec["data_type"],"text")
    adoption_basis=chosen.get('adoption_basis') if chosen else None
    if auto_accepted:
        # 留痕：这个值是"基础字段自动采信"，不是人工确认过的。
        adoption_basis=AUTO_ADOPTION_BASIS
    return dict(key=spec["key"],label=spec["label"],value=value,
        suggested_value=suggested_value,effective_value=value,
        verification_status=status,value_origin='code' if chosen and chosen.get('method')=='code_mapping' else 'unknown',
        verification_issues=chosen.get('verification_issues',[]) if chosen else [],
        adoption_basis=adoption_basis,
        confidence_source=chosen.get('confidence_source') if chosen else None,
        adoption_threshold=chosen.get('adoption_threshold') if chosen else None,
        location_status=chosen.get('location_status') if chosen else None,
        selected_candidate_id=selected_candidate_id,
        evidence_refs=chosen.get("evidence",[]) if chosen else [],
        scope={"pages":pages} if pages else None,revision=1,kind=kind,
        data_type=spec["data_type"],status=status,required=spec["required"],
        confidence=chosen.get('confidence') if chosen else None,
        source=chosen.get("source") if chosen else None,
        raw_value=chosen.get("raw_value") if chosen else None,
        candidates=candidates,
        candidate_scopes=[c.get('scope') for c in candidates if c.get('scope')],
        issues=[] if status=="accepted" else ((["CONFLICTING_VALUES"] if conflict else list(dict.fromkeys(i for c in candidates for i in c["issues"]))) or ([] if chosen else ["NOT_FOUND"])),
        method=chosen.get("method") if chosen else None,choices=list(spec.get('choices',{})),
        absence_kind=(absence_kind(spec,candidates,page_failed) if status in {"missing","needs_review"} else None))


def apply_facility_applicability(fields):
    """Keep independently evidenced facility facts usable while borrower linkage is pending."""
    borrower=next((f for f in fields if f.get("key")=="borrower"), None)
    if not borrower or borrower.get("status")=="accepted":
        return fields
    for field in fields:
        if field.get("key") in {"facility_amount","allowed_currencies","utilization_currency"} and field.get("status")=="accepted":
            issues=field.setdefault("issues",[])
            if "BORROWER_FACILITY_APPLICABILITY_UNRESOLVED" not in issues:
                issues.append("BORROWER_FACILITY_APPLICABILITY_UNRESOLVED")
    return fields


class _PaymentCurrencyRows(HTMLParser):
    """Read existing OCR table cells without concatenating neighbouring values."""
    def __init__(self):
        super().__init__()
        self.rows=[]
        self.row=None
        self.cell=None

    def handle_starttag(self,tag,attrs):
        if tag=='tr':self.row=[]
        elif tag in {'td','th'} and self.row is not None:self.cell=[]
        elif tag=='br' and self.cell is not None:self.cell.append(' ')

    def handle_data(self,data):
        if self.cell is not None:self.cell.append(data)

    def handle_endtag(self,tag):
        if tag in {'td','th'} and self.cell is not None:
            if self.row is not None:self.row.append(''.join(self.cell).strip())
            self.cell=None
        elif tag=='tr' and self.row is not None:
            self.rows.append(self.row)
            self.row=None


def _payment_currency_candidate(currency,amount):
    """Bind currency to the payment's labelled currency/amount row, not the loan."""
    expected=amount.get('effective_value') or amount.get('value')
    if expected in (None,''):return None
    matches=[]
    for candidate in currency.get('candidates') or []:
        if candidate.get('superseded'):continue
        if set(candidate.get('issues') or [])-{'RAW_VALUE_NOT_GROUNDED','LOW_OCR_SCORE'}:continue
        for evidence in candidate.get('evidence') or []:
            if not isinstance(evidence,dict) or not _valid_bbox(evidence.get('bbox')):continue
            reader=_PaymentCurrencyRows()
            reader.feed(evidence.get('text') or '')
            for row in reader.rows:
                for i,label in enumerate(row):
                    if compact(label) not in {'相应币种及金额currency&amount','相应币种及金额','currency&amount'}:
                        continue
                    if len(row)<=i+2:continue
                    try:
                        code=normalize(row[i+1],'currency_code')
                        matched=normalize(row[i+2],'money')==normalize(expected,'money')
                    except (ValueError,TypeError):continue
                    if not code or not matched:continue
                    source={'page':evidence.get('page'),'bbox':deepcopy(evidence['bbox'])}
                    if type(source['page']) is not int or source['page']<1:continue
                    score=evidence.get('score')
                    issues=['LOW_OCR_SCORE'] if isinstance(score,(int,float)) and 0<score<.85 else []
                    matches.append(dict(key='currency',value=code,normalized_value=code,raw_value=row[i+1],
                                method='code_mapping',issues=issues,source=source,
                                block_ids=[evidence.get('block_id')],evidence=[deepcopy(evidence)],
                                scope={'pages':[source['page']]},
                                derived_from={'field_key':'currency','method':evidence.get('method')},
                                reason='支付指令相应币种及金额行的币种和金额明确匹配；未使用提款币种。'))
    if len({match['normalized_value'] for match in matches})!=1:return None
    return matches[0]


def refresh_cached_decisions(document):
    """Re-evaluate legacy cached candidates after confidence handling changes.

    Older receipts encoded missing TextIn confidence as zero and attached only
    ``LOW_OCR_SCORE``.  Remove that synthetic issue only when every cited block
    is TextIn with an unknown/zero score; real OCR scores and all other issues
    remain untouched.
    """
    type_code=document.get("type_code")
    specs={s["key"]:s for s in FIELDS.get(type_code, [])}
    for field in document.get("fields") or []:
        if field.get('value_origin') in {'ai','human'}:
            # A previous SDK value can be sound while its evidence_refs omitted
            # a locator that is still present on an exact same-value parser
            # candidate. Repair only this missing source projection; never
            # revise the selected value or human-authored fields.
            if field.get('value_origin') == 'ai' and not _valid_bbox((field.get('source') or {}).get('bbox')):
                source = _matching_candidate_source(field, {'data_type': field.get('data_type')}, document,
                    field.get('effective_value', field.get('value')))
                if source is not None:
                    field['source'] = source
                    field['location_status'] = 'available'
            continue
        spec=specs.get(field.get("key"))
        candidates=field.get("candidates") or []
        if not spec or not candidates:
            continue
        changed=False
        normalized=[]
        for candidate in candidates:
            candidate=dict(candidate)
            evidence=candidate.get("evidence") or []
            pages=sorted({e.get('page') for e in evidence
                          if isinstance(e,dict) and isinstance(e.get('page'),int)})
            if pages:
                if not candidate.get('scope'):
                    candidate['scope']={'pages': pages}
                    changed=True
            methods={e.get("method") for e in evidence if isinstance(e,dict)}
            scores=[e.get("score") for e in evidence if isinstance(e,dict)]
            synthetic=("textin_sdk" in methods and methods <= {"textin_sdk"} and evidence and
                       all(score in (None,0,0.0) for score in scores) and
                       set(candidate.get("issues") or []) <= {"LOW_OCR_SCORE"})
            if synthetic and candidate.get("issues"):
                candidate["issues"]=[]
                changed=True
            normalized.append(candidate)
        applicability_pending=("BORROWER_FACILITY_APPLICABILITY_UNRESOLVED" in (field.get("issues") or []))
        if not changed and not applicability_pending:
            continue
        active=[c for c in normalized if not c.get("superseded")]
        refreshed=resolve(spec,active)
        refreshed["candidates"]=normalized
        refreshed["candidate_scopes"]=[c.get('scope') for c in normalized if c.get('scope')]
        refreshed["effective_value"]=refreshed.get("value")
        field.update(refreshed)
    by_key={f.get('key'):f for f in document.get('fields') or []}
    # Preserve direct currency/amount row mapping; dates remain separate facts.
    if type_code=='PAYMENT_INSTRUCTION':
        currency=by_key.get('currency')
        amount=by_key.get('amount')
        if currency and amount and currency.get('effective_value') in (None,'') and currency.get('value') in (None,''):
            mapped=_payment_currency_candidate(currency,amount)
            if mapped and not any(c.get('method')=='code_mapping' and
                                  c.get('normalized_value')==mapped['normalized_value'] and
                                  c.get('evidence')==mapped['evidence'] and not c.get('superseded')
                                  for c in currency.get('candidates') or []):
                candidates=[*(currency.get('candidates') or []),mapped]
                currency.update(resolve(specs['currency'],[c for c in candidates if not c.get('superseded')]))
                currency['derived_from']=mapped['derived_from']
    for value_key,unit_key in [('quantity','quantity_unit'),('unit_price','price_unit'),
                               ('net_weight','weight_unit'),('gross_weight','weight_unit'),('package_count','package_unit')]:
        value_field=by_key.get(value_key); unit_field=by_key.get(unit_key)
        if value_field and value_field.get('value_origin') in {'ai','human'}:
            continue
        if value_field and unit_field and value_field.get('status')=='accepted' and unit_field.get('status')!='accepted':
            value_field.update(verification_status='needs_review')
            issues=value_field.setdefault('issues',[])
            if 'MEASUREMENT_UNIT_UNRESOLVED' not in issues:
                issues.append('MEASUREMENT_UNIT_UNRESOLVED')
    apply_facility_applicability(document.get("fields") or [])
    _promote_adoptable_fields(document)
    return document


def _promote_adoptable_fields(document):
    """把"值已从原文取到、只是带轻微瑕疵"的待核实项提升为已采信。

    采信策略变化后，已经解析过的回执不需要重新 OCR 也应该体现新规则：原件没变，
    变的只是"这个值要不要人再点一遍"。这里只做状态提升，不重新挑选候选，
    因此不会改动已选中的值、来源或派生关系（例如扣款日期→付款日期的映射）。
    """
    specs={s["key"]:s for s in FIELDS.get(document.get("type_code"), [])}
    for field in document.get("fields") or []:
        # A cached suggestion does not resolve disagreement between candidates.
        # Keep the conflict for the existing SDK to decide, without discarding
        # any working value already written by AI or a person.
        if field.get("status") in {"accepted","conflict"} or field.get("value_origin") in {"ai","human"}:
            continue
        spec=specs.get(field.get("key"))
        if not spec or not is_auto_field(spec):
            continue
        value=field.get("suggested_value")
        if value in (None,"",[]):
            continue
        matched=next((c for c in (field.get("candidates") or [])
                      if not c.get("superseded") and _candidate_matches_value(spec,c.get("normalized_value"),value)
                      and c.get("source")==field.get("source")), None)
        if matched is None or not auto_accept(spec,matched):
            continue
        field.update(status="accepted",verification_status="accepted",value=value,
                     effective_value=value,adoption_basis=AUTO_ADOPTION_BASIS)


def _rule_field_value(field):
    """规则投影里账号用去分隔符的形态，避免"格式差异"被判成"账号不一致"。"""
    value=field.get("value")
    if field.get("data_type")=="account" and isinstance(value,str):
        return re.sub(r"[\s-]","",value)
    return value


def _project_document_fields(document):
    from .rule_fields import project_rule_fields
    fields=document.get('fields') or []
    raw={f['key']:_rule_field_value(f) for f in fields}
    raw['_parsing']={'fields':{f['key']:{'status':f.get('status'),'machine':f} for f in fields}}
    document['rule_fields']=project_rule_fields(document['type_code'],raw)
    document['unresolved_required']=[f['key'] for f in fields if f.get('required') and f.get('value') in (None,'',[])]
    pending=any(f.get('verification_status',f.get('status')) in {'needs_review','conflict','unreadable'} for f in fields)
    document['status']='needs_review' if document['unresolved_required'] or pending or document.get('issues') else 'ready'
    # Quality facts are diagnostics (consensus 2026-10-26 §二.1): reported in their own
    # structure; the display summary above is unchanged.
    document['quality']=dict(unresolved_required=list(document['unresolved_required']),
                             pending=[f['key'] for f in fields if f.get('verification_status',f.get('status')) in {'needs_review','conflict','unreadable'}],
                             errors=list(document.get('issues') or []))


def _source_evidence_boxes(document):
    """Index only parser-owned source boxes; model-supplied boxes are not provenance."""
    boxes=set()

    def visit(value):
        if isinstance(value,dict):
            if (type(value.get('page')) is int and isinstance(value.get('bbox'),list) and
                    _valid_bbox(value['bbox'])):
                boxes.add((value['page'],tuple(value['bbox'])))
            for key,child in value.items():
                # Original responses are retained for audit, not as registered
                # locations. Typed cell_sources contain model quotes/IDs too.
                if key not in {'evidence_refs','original','cell_sources'}:
                    visit(child)
        elif isinstance(value,list):
            for child in value:visit(child)

    for field in document.get('fields') or []:
        visit(field.get('candidates') or [])
        visit(field.get('row_results') or [])
        if field.get('method')=='code_mapping':
            visit(field.get('source'))
    visit((document.get('source_artifact') or {}).get('fields') or [])
    visit(page_sources(document.get('ocr_text_pages')))
    return boxes


def _citation_quote(text):
    from html import unescape
    from .records import ocr_quote_text
    return ' '.join(unicodedata.normalize('NFKC',ocr_quote_text(unescape(text))).casefold().split())


def _citation_source_spans(document):
    """Read original source text, never SDK answers or image transcriptions."""
    spans=[]

    def add(source, native=False):
        page=source.get('page');text=source.get('text')
        if (type(page) is not int or page<1 or
                (document.get('page_count') and page>document['page_count']) or
                not isinstance(text,str) or not text.strip()):return
        if native:
            if (source.get('method')!='pdf_native_text' or not document.get('source_sha256') or
                    source.get('source_sha256')!=document['source_sha256']):return
        elif (not isinstance(source.get('block_id'),str) or not source['block_id'].strip() or
              source.get('text_origin')=='model_transcription' or
              source.get('method') in {'vision','vision_image','vision_records','llm','sdk_field_resolution'}):return
        quote=_citation_quote(text)
        if quote.replace('\0','').strip():
            spans.append((page,quote,None if native else source.get('bbox')))

    def visit(value):
        if isinstance(value,dict):
            if 'text' in value and 'block_id' in value:add(value)
            for key,child in value.items():
                if key not in {'original','cell_sources','evidence_refs','ai_resolution',
                               'ai_resolution_history','resolution_attempt','value','raw_value',
                               'normalized_value','effective_value','suggested_value'}:
                    visit(child)
        elif isinstance(value,list):
            for child in value:visit(child)

    for field in document.get('fields') or []:
        visit(field.get('candidates') or [])
        visit(field.get('row_results') or [])
    visit((document.get('source_artifact') or {}).get('fields') or [])
    for source in page_sources(document.get('ocr_text_pages'),document):
        add(source)
        for cell in (source.get('source_geometry') or {}).get('cells') or []:
            add({**source,'text':cell.get('text')})
    for page in document.get('source_text_pages') or []:
        if isinstance(page,dict):add(page,native=True)
    return spans


def _bind_evidence_locations(document, evidence_refs, *, reuse=False):
    """Verify a reported page/quote without correcting it or gating working values."""
    spans=_citation_source_spans(document)
    source_boxes=_source_evidence_boxes(document)
    bound=[]
    for ref in evidence_refs:
        item=deepcopy(ref)
        # Fresh SDK metadata is not a check receipt. Only our reuse seam reads
        # the original report retained by a previous binding of this decision.
        rebound=reuse and item.get('citation_check_version')=='source-page-v1'
        page=item.get('reported_page') if rebound else item.get('page')
        box=item.get('reported_bbox') if rebound else item.get('bbox')
        nested=item.get('source') if isinstance(item.get('source'),dict) else {}
        reported_source=(item.get('reported_source_location') or {}) if rebound else {
            key:deepcopy(nested[key]) for key in ('page','bbox') if key in nested}
        item.update(reported_page=deepcopy(page),reported_bbox=deepcopy(box),
                    reported_source_location=deepcopy(reported_source),
                    citation_check_version='source-page-v1')
        text=item.get('text') or item.get('quote')
        quote=_citation_quote(text) if isinstance(text,str) else ''
        matching=[span for span in spans if type(page) is int and page==span[0] and
                  quote.replace('\0','').strip() and quote.replace(' ','') in span[1].replace(' ','')]
        supported=bool(matching) and item.get('doc_code',document.get('doc_code'))==document.get('doc_code')
        if reported_source.get('page') is not None and reported_source['page']!=page:
            supported=False
        item['citation_status']='verified' if supported else 'unverified'
        item['citation_note']=('已匹配原件同页引文；仅核实文字来源，不代表业务结论已核实' if supported else
                               '引文与所报原件页尚未核实；原报位置保留供审计，不据此定位')
        # A real rectangle elsewhere on the same page is not this quote's box.
        box_supported=(supported and _valid_bbox(box) and (page,tuple(box)) in source_boxes and
                       any(source_box==box for _,_,source_box in matching))
        sources=page_sources(document.get('ocr_text_pages'),document)
        selector=(deepcopy(item['reported_geometry_selector'])
                  if rebound and 'reported_geometry_selector' in item else {**nested,**item})
        item['reported_geometry_selector']={key:deepcopy(selector[key]) for key in
            ('block_id','element_id','cell_id','text_range','source_sha256','doc_code','doc_id','pdf_file') if key in selector}
        same_original=all(selector.get(key,document.get(key))==document.get(key)
                          for key in ('source_sha256','doc_code','doc_id','pdf_file'))
        has_sha=isinstance(document.get('source_sha256'),str) and bool(re.fullmatch(r'[0-9a-fA-F]{64}',document['source_sha256']))
        location=(locate_quote(sources,text,page,selector) if same_original and has_sha and
                  (reported_source.get('page') is None or reported_source['page']==page) else None)
        # Original cell characters can establish a quote whose layout whitespace
        # differs from the outer HTML text. This never compares working values.
        supported=same_original and (supported or bool(location))
        item['citation_status']='verified' if supported else 'unverified'
        if supported:
            item['citation_note']='已匹配原件同页引文；仅核实文字来源，不代表业务结论已核实'
        box_supported=box_supported and same_original
        # Locator claims cannot survive as authoritative provenance by themselves.
        location_keys=('block_id','element_id','cell_id','text_range','precision','source_sha256')
        for key in location_keys:
            item.pop(key,None);nested.pop(key,None)
        if location:
            location['source_sha256']=document.get('source_sha256')
            item.update(deepcopy(location))
        else:
            # A new receipt with fine geometry must not fall back to its giant
            # outer table when the quote is repeated or the claimed cell is wrong.
            fine=any(s.get('page')==page and s.get('source_geometry') for s in sources)
            box_supported=box_supported and not fine
            item['bbox']=deepcopy(box) if box_supported else None
        if supported:item['page']=page
        else:item.pop('page',None)
        if isinstance(item.get('source'),dict):
            nested.pop('page',None);nested.pop('bbox',None)
            if supported and 'page' in reported_source:nested['page']=page
            if location:nested.update(deepcopy(location))
            elif box_supported and reported_source.get('bbox')==box:nested['bbox']=deepcopy(box)
        bound.append(item)
    return bound


def _set_field_evidence_locations(field, refs, document):
    """Project checked locations separately from values and business verification."""
    field['citation_check_version']='source-page-v1'
    field['evidence_refs']=deepcopy(refs)
    located=next((ref for ref in refs if _valid_bbox(ref.get('bbox')) and
                  type(ref.get('page')) is int and ref['page']>=1 and
                  (not document.get('page_count') or ref['page']<=document['page_count'])),None)
    source={k:deepcopy(v) for k,v in (field.get('source') or {}).items() if k not in
        {'page','bbox','block_id','element_id','cell_id','text_range','precision','source_sha256'}}
    if located:source.update({k:deepcopy(located[k]) for k in
        ('page','bbox','block_id','element_id','cell_id','text_range','precision','source_sha256') if k in located})
    else:
        page_ref=next((ref for ref in refs if ref.get('citation_status')=='verified' and
                       type(ref.get('page')) is int and ref['page']>=1 and
                       (not document.get('page_count') or ref['page']<=document['page_count'])),None)
        if page_ref:
            source.update(page=page_ref['page'],bbox=None,precision='page',
                          source_sha256=document.get('source_sha256'))
    field['source']=source or None
    field['location_status']='available' if located else 'unavailable'
    field['scope']={'pages':sorted({ref['page'] for ref in refs
                                   if type(ref.get('page')) is int and ref['page']>=1})}


def _matching_candidate_source(field, definition, document, value):
    """Return an actual same-document candidate locator for the exact working value.

    The SDK may correctly settle a value while returning only an unlocated quote.
    Preserve a locator from the parser receipt only when that receipt contains an
    active candidate with the same normalized value and a valid page/BBox.
    Candidate geometry is copied verbatim; no location is inferred from text.
    """
    if value in (None, '', [], {}):
        return None
    doc_code = document.get('doc_code')
    source_sha = document.get('source_sha256')
    for candidate in field.get('candidates') or []:
        if (not isinstance(candidate, dict) or candidate.get('superseded')
                or candidate.get('issues')
                or not _candidate_matches_value(definition, candidate.get('normalized_value'), value)):
            continue
        source = candidate.get('source')
        if not isinstance(source, dict):
            continue
        if source.get('doc_code') not in (None, doc_code):
            continue
        if source.get('source_sha256') not in (None, source_sha):
            continue
        page = source.get('page')
        if (type(page) is not int or page < 1 or
                (type(document.get('page_count')) is int and page > document['page_count']) or
                not _valid_bbox(source.get('bbox'))):
            continue
        return {**deepcopy(source), 'doc_code': doc_code, 'source_sha256': source_sha,
                'method': candidate.get('method') or source.get('method')}
    return None


def has_field_resolution(field, definition=None, document=None):
    """A completed SDK diagnosis need not own the working candidate value."""
    completed=bool(field.get('ai_resolution') or
                   (field.get('value_origin')=='ai' and field.get('ai_resolution_applied')))
    if not completed or field.get('resolution_error'):return False
    if definition is None:return True
    basis=field.get('ai_resolution_basis')
    # Legacy decisions remain reusable except for an explicitly revised field.
    if not basis:return not definition.get('semantic_revision') and (field.get('selective_visual') or {}).get('status')!='completed'
    return basis==_field_resolution_basis(document or {},field,definition)


def field_resolution_definitions(type_code):
    """The same fixed definitions at both SDK and existing-task reuse seams."""
    from .rule_fields import rule_field_catalog
    catalog=rule_field_catalog(type_code)
    definitions={d['rule_field']:dict(d,key=d['rule_field']) for d in catalog}
    definitions.update({d['key']:deepcopy(d) for d in FIELDS.get(type_code,[])})
    from .review_registry import SYSTEM_FIELDS
    for key in SYSTEM_FIELDS:
        definitions.pop(key, None)
    if type_code=='DRAWDOWN_INSTRUCTION':
        definitions['interest_rate']['semantic_revision']='selection-group-mark-meaning-and-literal-source-20261113-v8'
        definitions['facility']['semantic_revision']='facility-name-with-qualifiers-20261111'
    if type_code=='PAYMENT_INSTRUCTION':
        definitions['payment_account']['semantic_revision']='account-label-and-cross-column-source-20261114-v2'
        definitions['payee_bank_code']['semantic_revision']='source-transcription-and-location-meaning-20261113-v2'
        for key in ('application_date','debit_date'):
            definitions[key]['semantic_revision']='date-order-source-20261104'
    if type_code=='PROFORMA_INVOICE':
        definitions['contract_no']['semantic_revision']='invoice-number-and-independent-date-boundary-20261113'
        definitions['line_items']['semantic_revision']='invoice-description-with-specifications-20261111'
        definitions['payment_terms']['semantic_revision']='invoice-payment-and-trade-roles-20261111'
        definitions['payee_bank_country']['semantic_revision']='invoice-discharge-country-role-20261112'
    if type_code=='FACILITY_LETTER':
        definitions['lender_branch']['semantic_revision']='lender-entity-with-branch-scope-20261111'
        for key in ('allowed_currencies','utilization_currency'):
            definitions[key]['semantic_revision']='utilization-currency-scope-20261104'
        definitions['commitment'].update(label='承诺内容',
            semantic_revision='borrower-conditions-and-obligations-20261105',
            note='识别本件借款人的先决条件、声明与持续义务，结合Conditions Precedent、Representations、Undertakings/Covenants及实际相关条款和续文，分别说明而不互换。'
                 '区分义务主体与适用范围：committed/uncommitted描述银行授信承诺性质，不能替代借款人承诺内容，也不表示借款人没有义务。'
                 '按原条款忠实保留主体、行为、适用条件及附表交叉引用；摘要须与其所引原文相符，不能以主题相近的另一义务替代本条内容。'
                 '只保留输入原文能支持的内容，不将条款名称或附表引用扩写为未提供的详细承诺，不以其他文件或预设标准文本补齐。'
                 '来源仅覆盖部分条款时，保留有依据的片段并说明覆盖缺口；文字来源核实不等于承诺履行或业务合规已核实。')
        definitions['interest_period'].update(label='利息期',
            semantic_revision='interest-period-mechanism-before-product-overrides-20261105',
            note='先定位Interest Period的一般定义及同名条款，说明利息期的确定方式、起止条件与例外，再说明各实际适用品种的条款如何覆盖或引用一般机制，保留初始期间、双方另行约定及附表/申请书的关系。'
                 '区分计息期间、贷款期限或最长展期、付息日；原件明确建立关系时可引用贷款期限，但不得仅罗列各品种最长贷款期限替代利息期条款。'
                 '一并读取相邻编号子项、覆盖一般规则的例外与跨页续文，保留对起止及付息安排有实质影响的条件；来源已有而摘要未覆盖的内容不能称为完整。'
                 '只按输入原文说明适用条件，不将概括性定义冒充本笔已选期间，不计算未确定的起止日。'
                 '来源未覆盖或实际适用关系不明确时保留有依据的工作说明与具体缺口，不猜造固定期间。')
        from .structured import STRUCTURED_FIELDS
        from .records import row_schema
        definitions.update({d['key']:{**deepcopy(d),'data_type':'rows',
                                     'row_schema':row_schema(d['key'])} for d in STRUCTURED_FIELDS})
        definitions['borrowers']['semantic_revision']='column-ownership-20261104'
        definitions['facility_terms']={'key':'facility_terms','data_type':'rows','label':'授信条款',
            'semantic_revision':'original-parent-heading-20261104',
            'row_schema':row_schema('facility_terms'),
            'note':'逐授信附表，以原件每个顶层条款为一行保留完整原文及跨页续文；不以几条摘要替代原条款，'
                   '不把不同授信的条件混合，不将缺失文字补造成原文。'
                   'clause_heading仅取该顶层条款的原件实际标题逐字，不从正文、编号子项或语义概括另造标题。'
                   '全部编号子项、段落及跨页续文留在该行clause_text，保留原编号、顺序和适用关系，不因子项、段落或换页拆行。'
                   '只有完整正文确实超过既定clause_text长度上限时才分行，每行仍沿用同一真实父标题，不为区分行新造标题。'
                   '标题或归属不清时在reason/reminder说明具体疑点并保留来源，不猜造层级。'}
    return definitions


_BORROWERS_SDK_SOURCE_NOTE = (
    'row_results可能保留同一主体的不同OCR/视觉读法，不按数组顺序、首条候选、已有value或来源标签直接取舍。'
    '按原件编号和实体对应逐项比较，逐字符核对完整name及跨行续字，不因合并候选或规范拼写丢字，也不按常见公司后缀补字。'
    '简称或列归属有歧义时，同时查同doc_code其他字段的原件来源，例如cells.sources、ocr_sources或candidates.evidence；'
    '整块OCR引文可能包含其他列，字面命中不证明列归属；按表头、行列及主体关联判断，不把法定名续字拼入简称或丢弃有原文依据的续字。'
    '其他字段的工作值或AI解释不是独立原文，同一原文块重复出现不算多份证据。'
    '简称证据只支持简称，不能据此扩写法定名称。返回前逐项对照所选来源复查name/short_name/name_local；'
    '仍不能消歧时保留最佳有依据的工作读法和needs_review，具体说明不确定字词或列归属并引用相应原文，不丢弃整个主体。')


def _sdk_field_definition(definition):
    """SDK-only reading guidance; preserve shared visual definitions and sources."""
    sdk=deepcopy(definition)
    if sdk.get('key')=='borrowers':
        sdk['note']=(sdk.get('note') or '')+_BORROWERS_SDK_SOURCE_NOTE
    return sdk


def field_definition_hash(definition):
    """Version only the reading definition, without loading source files."""
    return hashlib.sha256(json.dumps(_sdk_field_definition(definition), sort_keys=True,
        ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def field_definition_is_current(field, definition):
    basis = field.get('ai_resolution_basis') or {}
    if not basis:
        return not definition.get('semantic_revision')
    return basis.get('definition_sha256') == field_definition_hash(definition)


def _field_resolution_basis(document,field,definition):
    """Fingerprint the definition and retained source input, never the AI answer."""
    def digest(value):
        return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,
            separators=(',',':'),allow_nan=False).encode()).hexdigest()
    sources={key:field[key] for key in ('candidates','row_results','table_scope') if key in field}
    visual=field.get('selective_visual') or {}
    if visual.get('status')=='completed':
        # Failed reads and attempt/status diagnostics are not new source content.
        sources['selective_visual']={key:visual[key] for key in
            ('input_sha256','source_sha256','focus_pages','images','ocr_sources',
             'ocr_sources_in_visual_request','ocr_scope') if key in visual}
    from .source_context import field_source_context
    try:context=field_source_context(document.get('type_code'))
    except (OSError,ValueError,KeyError,TypeError):context={'references':[]}
    native_pages=document.get('source_text_pages')
    if native_pages is not None and any(isinstance(page,dict) and 'field_keys' in page for page in native_pages):
        # Applicability metadata is not source content. Sharing the same page
        # with another pending field must not invalidate this field's basis.
        native_pages=[{k:v for k,v in page.items() if k!='field_keys'}
                      if isinstance(page,dict) else page for page in native_pages
                      if not isinstance(page,dict) or 'field_keys' not in page
                      or field['key'] in page['field_keys']] or None
    source=dict(source_sha256=document.get('source_sha256'),doc_code=document.get('doc_code'),
                type_code=document.get('type_code'),key=field['key'],
                source_text_pages=native_pages,
                source_context=document.get('source_context'),field_source_context=context,sources=sources)
    if document.get('source_artifact'):
        source['source_artifact']=document['source_artifact']
        source['ocr_text_pages']=without_character_geometry(document.get('ocr_text_pages'))
    return dict(definition_sha256=field_definition_hash(definition),input_sha256=digest(source),
                source_sha256=document.get('source_sha256'))


def _field_source_input(field):
    """Keep parser evidence for re-decision, excluding previous SDK conclusions."""
    source={key:deepcopy(field[key]) for key in ('key','label','kind','data_type','required',
        'candidates','row_results','table_scope','selective_visual','selective_visual_attempt') if key in field}
    visual=field.get('selective_visual') or {}
    if visual.get('status')=='completed':
        refreshed_regions={}
        for attempt in visual.get('attempts') or []:
            if attempt.get('status')!='completed':continue
            for region in attempt.get('regions') or []:
                if isinstance(region,dict) and type(region.get('page')) is int and region.get('image_sha256'):
                    refreshed_regions.setdefault(region['page'],set()).add(region['image_sha256'])
        if refreshed_regions:
            source['candidates']=[candidate for candidate in source.get('candidates') or []
                if candidate.get('method')!='vision' or
                (candidate.get('pixel_evidence') or {}).get('page',candidate.get('page')) not in refreshed_regions or
                (candidate.get('pixel_evidence') or {}).get('image_sha256') in
                    refreshed_regions[(candidate.get('pixel_evidence') or {}).get('page',candidate.get('page'))]]
    # Parser diagnostics describe the old extraction/source checks, not a new
    # verdict on this reading. Keep them available without pre-labelling the
    # field the model is being asked to decide.
    for candidate in source.get('candidates') or []:
        if 'issues' in candidate:
            candidate['parser_diagnostics']=candidate.pop('issues')
    source.update(value=None,effective_value=None,suggested_value=None,
                  value_origin='unknown')
    return source


def _document_from_source(cache, record, filename, pdf_file, type_code, original_path=None):
    """Retain complete source evidence; instantiate only this business's fields later."""
    original=cache.reused(record,filename,pdf_file)
    # Enrich only this returned source copy from the current digest-checked PDF.
    # Archived business values and on-disk receipts remain untouched.
    if original_path is not None and file_digest(original_path) == original.get('source_sha256'):
        from .native_source import restore_native_page
        for page in original.get('ocr_text_pages') or []:
            blocks=page.get('blocks') or []
            if not blocks or any(b.get('method') != 'pdf_text' for b in blocks):
                continue
            native=restore_native_page(original_path,page['page'],
                [{**b,'id':b.get('block_id')} for b in blocks])
            if native:
                for block,restored in zip(blocks,native['blocks']):
                    block['source_geometry']=restored['source_geometry']
    document={key:deepcopy(original[key]) for key in (
        'source_filename','pdf_file','source_sha256','schema_version','page_count',
        'ocr_text_pages','source_text_pages','visual_observations','regional_attempts',
        'structure_attempts','page_diagnostics','page_parallelism','goods_table_scope') if key in original}
    evidence=[_field_source_input(field) for field in original.get('fields') or []
              if isinstance(field,dict) and field.get('value_origin')!='human']
    document.update(doc_code='',type_code=type_code,type_label=TYPE_LABELS[type_code],
        fields=[],issues=[],status='needs_review',
        source_artifact=dict(source_type_code=original.get('type_code'),
            schema_version=record.get('schema_version'),from_run_id=record.get('run_id'),fields=evidence,
            **({'visual_observations':deepcopy(original['visual_observations'])}
               if original.get('visual_observations') else {})),
        cache={**original['cache'],'scope':'source_artifact','business_fields_reused':False})
    return document


def _prefill_unresolved_candidates(document, prior_fields=None, field_keys=None):
    """Carry the table forward with the best candidate while keeping it unverified.

    Policy (AGENTS.md 2026-10-26): a usable candidate must not be blocked by a
    conflict, a missing BBox or an unresolved semantic check; AI should write the
    working value whenever it has one.

    在这之上（2026-10-28，肖瑶）：**只要值站得住就落表**——能取到原文值且没有被判成可疑，
    就直接成为已采信的工作值，不再占据人工核实清单；人仍然可以改。取值冲突、值为空、
    勾选未核实等"落表只会污染后续核对"的情况保持 needs_review，记录
    adoption_basis='prefill_unverified' 与 AI_UNRESOLVED_PREFILL，供业务判断退回。
    """
    filled=0
    from .rule_fields import rule_field_catalog
    specs={s['key']:s for s in FIELDS.get(document.get('type_code'),[])}
    for definition in rule_field_catalog(document.get('type_code')):
        specs.setdefault(definition['rule_field'],{**definition,'key':definition['rule_field']})
    for field in document.get('fields') or []:
        if field_keys is not None and field.get('key') not in field_keys:
            continue
        if field.get('resolution_error') and field.get('ai_resolution'):
            continue
        if field.get('value') not in (None,'',[]):
            continue
        if field.get('value_origin')=='human':
            continue
        suggested=field.get('suggested_value')
        if suggested in (None,'',[]):
            continue
        if _looks_like_label(suggested) if isinstance(suggested,str) else False:
            issues=field.setdefault('issues',[])
            if 'LABEL_TEXT_NOT_VALUE' not in issues:
                issues.append('LABEL_TEXT_NOT_VALUE')
            continue
        prior=(prior_fields or {}).get(f"{document['doc_code']}:{field['key']}",field)
        field_spec=specs.get(field.get('key'))
        candidates=[c for c in (field.get('candidates') or [])
                    if not c.get('superseded') and _candidate_matches_value(field_spec,c.get('normalized_value'),suggested)]
        candidate=next((c for c in candidates if c.get('source')==prior.get('source')),
                       candidates[0] if candidates else None)
        # The SDK's null diagnosis is retained separately. Its method, confidence
        # and citations do not describe a value supplied by the parser instead.
        method=(candidate or {}).get('method') or prior.get('method')
        source=deepcopy((candidate or {}).get('source'))
        if not (field.get('candidates') or []) and prior.get('suggested_value')==suggested:
            source=deepcopy(prior.get('source'))
        if source and (source.get('doc_code',document['doc_code'])!=document['doc_code'] or
                       source.get('source_sha256',document.get('source_sha256'))!=document.get('source_sha256')):
            source=None
        field.update(method=method if method!='sdk_field_resolution' else 'candidate_prefill',
                     value_origin='code' if method=='code_mapping' else 'unknown',
                     source=source,raw_value=deepcopy((candidate or {}).get('raw_value')),
                     selected_candidate_id=(candidate or {}).get('candidate_id'),
                     confidence=(candidate or {}).get('confidence',prior.get('confidence')),
                     confidence_source=(candidate or {}).get('confidence_source',prior.get('confidence_source')),
                     evidence_refs=deepcopy((candidate or {}).get('evidence') or []),
                     scope={'pages':[source['page']] if source and source.get('page') else []},
                     location_status='available' if source and _valid_bbox(source.get('bbox')) else 'unavailable',
                     reason=prior.get('reason',''))
        if field.get('ai_resolution'):
            field['ai_resolution_applied']=False
        if prior.get('status')=='conflict':
            field['status']='conflict'
        spec=specs.get(field.get('key'))
        # 值能从原文取到、格式站得住，就直接成为工作值，不必等人工点确认；
        # 有人改过仍以人工为准（上面已跳过）。取值冲突仍交人工判断。
        if spec and field.get('status')!='conflict' and is_auto_field(spec):
            if candidate is not None and auto_accept(spec,candidate):
                field.update(value=suggested,effective_value=suggested,status='accepted',
                             verification_status='accepted',adoption_basis=AUTO_ADOPTION_BASIS,
                             absence_kind=None)
                filled+=1
                continue
        unresolved_status='conflict' if field.get('status')=='conflict' else 'needs_review'
        field.update(value=suggested,effective_value=suggested,status=unresolved_status,
                     verification_status=unresolved_status,adoption_basis='prefill_unverified',
                     absence_kind=None)
        issues=field.setdefault('issues',[])
        if 'AI_UNRESOLVED_PREFILL' not in issues:
            issues.append('AI_UNRESOLVED_PREFILL')
        filled+=1
    if filled:
        _project_document_fields(document)
    return filled


def resolve_parse_fields(result, runner=None, *, progress=None, field_keys=None,
                          force_field_keys=None, allow_visual=True):
    """Resolve independent document field groups in one four-worker phase.

    Each existing request contains one complete document and unchanged field
    definitions/evidence. Calls use independent SDK sessions; only the parent
    merges results, traces and progress after each worker returns.
    """
    documents=(result or {}).get('documents') or []
    selected_keys=None if field_keys is None else set(field_keys)
    forced_keys=set(force_field_keys or ())
    if len(documents)<2:
        return _resolve_parse_fields_serial(result,runner,field_keys=selected_keys,
            force_field_keys=forced_keys,allow_visual=allow_visual)
    from .parallel import run_phase
    base=deepcopy(result)
    prior_trace=deepcopy((base.get('field_resolution') or {}).get('model_trace') or [])
    active={};completed=0

    def work(index,document,emit):
        payload={**base,'documents':[deepcopy(document)]}
        payload.pop('field_resolution',None)
        calls=[]
        def execute(operation,request):
            started=time.perf_counter()
            callback=runner
            if callback is None:
                from ..assistant_business import run_business_analysis
                callback=run_business_analysis
            try:return callback(operation,request)
            finally:calls.append(dict(items=len(request.get('items') or []),seconds=round(time.perf_counter()-started,6)))
        try:
            part=_resolve_parse_fields_serial(payload,execute,field_keys=selected_keys,
                force_field_keys=forced_keys,allow_visual=allow_visual)
        except Exception as exc:
            # A document-local preparation/projection failure must not discard
            # the other groups or replace this file's original working values.
            part={**payload,'field_resolution':{'model_trace':[],'visual_decision_ids':[],
                'errors':[{'doc_code':document['doc_code'],'code':'FIELD_RESOLUTION_UNAVAILABLE',
                           'exception_type':type(exc).__name__}]}}
        part['_field_group_timing']=calls
        return part

    def on_event(index,kind,event):
        nonlocal completed
        document=documents[index]
        item=dict(id=str(index),label='正在核对并整理识别字段',
                  materials=[document.get('source_filename') or document['doc_code']])
        if kind=='started':active[index]=item
        elif kind=='finished':
            active.pop(index,None)
            completed+=1
        if progress:
            progress(stage='field_resolution',total_groups=len(documents),completed_groups=completed,
                     active_documents=list(active.values()),
                     **({'last_completed_group':{**item,'label':'字段核对处理结束'}} if kind=='finished' else {}))

    parts,timing=run_phase(deepcopy(documents),work,progress=on_event)
    summary={'model_trace':prior_trace,'errors':[],'visual_decision_ids':[],'execution':timing}
    base['documents']=[]
    for index,part in enumerate(parts):
        base['documents'].extend(part['documents'])
        timing['groups'][index].update(doc_code=documents[index]['doc_code'],
            filename=documents[index].get('source_filename'),calls=part.pop('_field_group_timing'))
        details=part['field_resolution']
        for key in ('model_trace','errors','visual_decision_ids'):
            summary[key].extend(details.get(key) or [])
    base['field_resolution']=summary
    return base


@scoped_result
def _resolve_parse_fields_serial(result, runner=None, *, field_keys=None,
                                 force_field_keys=None, allow_visual=True):
    """Resolve pending fixed fields through the shared SDK adapter, without DB writes.

    Inject runner for offline contract tests. The default lazily uses the shared
    assistant_business adapter; never falls back to direct model HTTP. Errors are
    isolated per document/item and preserve previous values/candidates.
    """
    from .contracts import validate_field_resolution
    from .rule_fields import rule_field_catalog
    from .source_context import field_source_context
    output=deepcopy(result or {})
    forced_keys=set(force_field_keys or ())
    traces=deepcopy((output.get('field_resolution') or {}).get('model_trace') or []);errors=[];visual_decisions=[]
    prior_fields={}
    for document in output.get('documents') or []:
        catalog=rule_field_catalog(document['type_code'])
        definitions=field_resolution_definitions(document['type_code'])
        if document.get('fields') is None:
            document['fields']=[]
        existing_keys={field['key'] for field in document['fields']}
        for entry in catalog:
            key=entry['rule_field']
            if key in existing_keys:
                continue
            definition=definitions[key]
            # Only instantiate already-frozen keys. An empty extraction task
            # says nothing about whether the original document has the value.
            document['fields'].append(dict(
                key=key,label=definition.get('label',key),data_type=definition['data_type'],
                required=definition['required'],value=None,effective_value=None,suggested_value=None,
                value_origin='unknown',status='needs_review',verification_status='needs_review',
                absence_kind=ABSENCE_UNKNOWN,confidence=None,source=None,raw_value=None,
                candidates=[],evidence_refs=[],method=None,
                kind={'money':'currency','decimal':'number','list':'list','rows':'json'}.get(definition['data_type'],'text'),
                issues=['RULE_FIELD_NOT_INSTANTIATED']))
            existing_keys.add(key)
        pending={};redeciding=set()
        for field in document.get('fields') or []:
            key=field['key']
            if field_keys is not None and key not in field_keys:continue
            if field.get('value_origin')=='human':continue
            identity=f"{document['doc_code']}:{key}"
            if key not in forced_keys and has_field_resolution(field,definitions.get(key),document):
                decision=field.get('ai_resolution')
                refs=(decision if isinstance(decision,dict) else field).get('evidence_refs') or []
                if (not refs and not (field.get('scope') or {}).get('pages') and
                        all((field.get('source') or {}).get(k) is None for k in ('page','bbox'))):
                    continue
                refs=_bind_evidence_locations(document,refs,reuse=True)
                _set_field_evidence_locations(field,refs,document)
                if isinstance(decision,dict):decision['evidence_refs']=deepcopy(refs)
                continue
            if key not in forced_keys and (field.get('value') is not None and field.get('status')=='accepted' and
                    field.get('method')=='code_mapping' and field.get('adoption_basis')!='high_score_literal'
                    and not field.get('selective_visual')):
                field.setdefault('value_origin','code' if field.get('method')=='code_mapping' else 'unknown')
                continue
            if key in definitions:
                identity=f"{document['doc_code']}:{key}"
                pending[identity]=(field,definitions[key])
                if key in forced_keys or field.get('ai_resolution') or field.get('ai_resolution_applied'):
                    redeciding.add(identity)
        if not pending:
            _project_document_fields(document)
            continue
        try:
            source_context=field_source_context(document['type_code'])
        except (OSError,ValueError,KeyError,TypeError) as exc:
            source_context={'references':[]}
            errors.append({'doc_code':document['doc_code'],'code':'FIELD_SOURCE_CONTEXT_UNAVAILABLE',
                           'exception_type':type(exc).__name__})
        request_document=deepcopy(document)
        request_document.pop('review_definition',None)
        request_document=without_character_geometry(request_document)
        from .source_geometry import cell_source_catalog
        request_document['ocr_cell_sources']=cell_source_catalog(document)
        # Non-field visual facts belong to later document review, not a changed
        # fixed-field SDK request or its retained decision basis.
        request_document.pop('visual_observations',None)
        if redeciding:
            # Old SDK values/reasons, including projected rule values and failed
            # attempts, are history. Only original parser evidence enters anew.
            request_document.pop('rule_fields',None)
            request_document.pop('field_diagnostics',None)
            request_document['fields']=[_field_source_input(f) if f.get('value_origin')!='human' and
                (f.get('ai_resolution') or f.get('ai_resolution_applied') or f.get('resolution_error'))
                else f for f in request_document.get('fields') or []]
        bases={identity:_field_resolution_basis(document,field,definition)
               for identity,(field,definition) in pending.items()}
        payload={**{k:output[k] for k in ('task_id','task_version','privacy_enabled','rule_set_id') if k in output},
                 'parse_run_id':output.get('parse_run_id'),
                 'source_scope':{'doc_code':document['doc_code'],'source_sha256':document.get('source_sha256')},
                 'field_source_context':source_context,
                 'field_evidence_instruction':'Resolve selection marks from visual evidence, never from missing OCR brackets or a fixed option number. Preserve the selected clause, tenor and spread with their actual source association. Payment date and debit date are separate facts: use an explicitly documented mapping only with an explanation of its basis, never infer equivalence from a missing value. Treat repaired amount words and numeric agreement as hypotheses, not independent verification. Preserve original legal names, source numbering, facility identities and allocation rows; explain conflicts rather than hiding them. Read each item\'s complete field, candidates and evidence from documents[].fields with the same definition.key; use source_scope.doc_code to select the document. Evidence with method=vision_image is a visual transcription that may support the field reading; missing OCR block IDs or BBoxes do not negate the reading. OCR and vision reports from the same source are not independent votes; assess the actual observations. Never fabricate a block ID, BBox, or human confirmation.',
                 'items':[{'id':identity,'definition':_sdk_field_definition(definition),
                           'current_value':None if identity in redeciding else field.get('value'),
                           'gaps':([] if identity in redeciding else deepcopy(field.get('issues') or []))
                               + [issue['code'] for issue in (field.get('selective_visual_attempt') or {}).get('issues') or []]}
                          for identity,(field,definition) in pending.items()],
                 'documents':[request_document]}
        if document.get('source_artifact'):
            payload['field_evidence_instruction'] += (
                ' documents[].source_artifact retains source extractions from the same original under another '
                'business definition. Read its full candidates/rows/clauses/visual observations together with '
                'ocr_text_pages for the current items[].definition; its field names are source labels, '
                'not current business field values or decisions. Do not copy former field meanings or '
                'infer absence because the former extraction did not request a current field. Candidates '
                'and visual transcriptions remain unverified extraction reports, not confirmed original facts.')
        def failed(identity,field,code):
            error={'id':identity,'code':code}
            errors.append(error)
            field['resolution_error']=deepcopy(error)
        visual_items=[];visual_ids=set()
        try:
            execute=runner
            if execute is None:
                from ..assistant_business import run_business_analysis
                execute=run_business_analysis
            for identity,(field,definition) in pending.items():
                visual=field.get('selective_visual') or {}
                decision=field.get('visual_field_resolution') or {}
                if (allow_visual and definition.get('visual_context')=='selection_group' and visual.get('status')=='completed'
                    and decision.get('input_sha256')==visual.get('input_sha256')
                    and decision.get('source_sha256')==document.get('source_sha256')
                    and (decision.get('item') or {}).get('id')==identity):
                    visual_items.append(deepcopy(decision['item']))
                    traces.append(dict(operation='field_resolution',route='vision',
                        model=decision.get('model'),usage=deepcopy(decision.get('usage')),
                        source_sha256=decision['source_sha256'],input_sha256=decision['input_sha256']))
            visual_ids={item['id'] for item in visual_items}
            visual_decisions.extend(visual_ids)
            payload['items']=[item for item in payload['items'] if item['id'] not in visual_ids]
            response=execute('field_resolution',payload) if payload['items'] else {'items':[],'model_trace':[]}
            response={**response,'items':[*response.get('items',[]),*visual_items]}
            if not isinstance(response,dict) or not isinstance(response.get('items'),list):
                raise ValueError('INVALID_FIELD_RESOLUTION_RESPONSE')
            if not isinstance(response.get('model_trace') or [], list):
                raise ValueError('INVALID_MODEL_TRACE')
            traces.extend(response.get('model_trace') or [])
            if response.get('error'):errors.append({'doc_code':document['doc_code'],'code':'SDK_FIELD_RESOLUTION_PARTIAL_ERROR'})
        except Exception as exc:
            errors.append({'doc_code':document['doc_code'],'code':'SDK_FIELD_RESOLUTION_UNAVAILABLE',
                           'failure_kind':'dependency_missing' if isinstance(exc,ImportError) else 'execution_failed',
                           'exception_type':type(exc).__name__})
            for identity,(field,_) in pending.items():
                if identity not in visual_ids:
                    failed(identity,field,'SDK_FIELD_RESOLUTION_UNAVAILABLE')
            if visual_items:
                response={'items':visual_items}
            else:
                _project_document_fields(document)
                continue
        ids=[item.get('id') for item in response['items'] if isinstance(item,dict)]
        if any(not isinstance(item,dict) or not isinstance(item.get('id'),str) or
               item['id'] not in pending for item in response['items']):
            errors.append({'doc_code':document['doc_code'],'code':'AI_FIELD_UNREQUESTED_ID'})
        for identity,(field,definition) in pending.items():
            if ids.count(identity)!=1:
                failed(identity,field,'AI_FIELD_MISSING_OR_DUPLICATE_ID')
                continue
            item=next(item for item in response['items'] if isinstance(item,dict) and item.get('id')==identity)
            if item.get('error'):
                # Adapter errors can echo the previous AI-origin working value.
                # Such an echo is not a new successful resolution.
                failed(identity,field,'SDK_FIELD_RESOLUTION_ITEM_ERROR')
                field['verification_status']='needs_review'
                issues=field.setdefault('issues',[])
                if 'SDK_FIELD_RESOLUTION_ITEM_ERROR' not in issues:
                    issues.append('SDK_FIELD_RESOLUTION_ITEM_ERROR')
                continue
            try:decision=validate_field_resolution(item,definition,document['doc_code'])
            except (ValueError,TypeError,OverflowError):
                failed(identity,field,'INVALID_AI_FIELD_DTO')
                continue
            decision['evidence_refs']=_bind_evidence_locations(document,decision['evidence_refs'])
            if identity in redeciding:
                history=field.setdefault('ai_resolution_history',[])
                history.append(dict(decision=deepcopy(field.get('ai_resolution')),
                    basis=deepcopy(field.get('ai_resolution_basis')),
                    source_scope=dict(doc_code=document['doc_code'],
                        source_sha256=(field.get('ai_resolution_basis') or {}).get(
                            'source_sha256',document.get('source_sha256')),
                        parse_run_id=output.get('parse_run_id')),
                    value=deepcopy(field.get('effective_value',field.get('value'))),
                    error=deepcopy(field.get('resolution_error'))))
                field['suggested_value']=None
            if decision['value'] is None:
                prior_fields[identity]=deepcopy(field)
            field.update(value=decision['value'],effective_value=decision['value'],value_origin='ai',
                         verification_status=decision['verification_status'],confidence=decision['confidence'],
                         confidence_source='sdk_ai',reason=decision['reason'],reminder=deepcopy(decision['reminder']),
                         evidence_refs=deepcopy(decision['evidence_refs']),ai_resolution_applied=True,
                         selected_candidate_id=None,raw_value=None,
                         method='sdk_field_resolution',status='accepted' if decision['value'] is not None else 'needs_review')
            field['ai_resolution']=deepcopy(decision)
            field['ai_resolution_basis']=deepcopy(bases[identity])
            field.pop('resolution_error',None)
            field.pop('resolution_attempt',None)
            field['issues']=[issue for issue in field.get('issues') or []
                             if issue!='SDK_FIELD_RESOLUTION_ITEM_ERROR']
            if decision['value'] is not None:
                field['absence_kind']=None
            _set_field_evidence_locations(field,decision['evidence_refs'],document)
            # SDK value resolution and source selection are separate outputs.
            # When the returned quote has no verified geometry, retain a
            # same-value source already recorded in this exact parse receipt.
            # This does not alter the SDK decision or human verification state.
            if (decision['value'] is not None and
                    not _valid_bbox((field.get('source') or {}).get('bbox'))):
                candidate_source = _matching_candidate_source(
                    field, definition, document, decision['value'])
                if candidate_source is not None:
                    field['source'] = candidate_source
                    field['location_status'] = 'available'
        _project_document_fields(document)
    # Final pass: whatever AI could not confirm but still has a usable candidate is
    # prefilled as an unverified working value so review can continue downstream.
    for document in output.get('documents') or []:
        _prefill_unresolved_candidates(document,prior_fields,field_keys)
    output['field_resolution']={'model_trace':traces,'errors':errors,'visual_decision_ids':visual_decisions}
    return output


@scoped_result
def refresh_parse_result(result, *, resolve_with_ai=False, runner=None):
    """Return an offline decision-refresh DTO for an existing parse receipt.

    The input receipt is never mutated or persisted.  Callers can apply the
    returned ``documents`` to an existing task after their normal ownership and
    audit checks, without uploading or invoking OCR again. Model resolution is
    explicitly opt-in via resolve_with_ai; its diagnostics are separate from
    the offline decision_refresh counts.
    """
    refreshed=deepcopy(result or {})
    before=[]
    after=[]
    for document in refreshed.get("documents") or []:
        before.extend((document.get("doc_code"),deepcopy(field)) for field in document.get("fields") or [])
        refresh_cached_decisions(document)
        after.extend((document.get("doc_code"),deepcopy(field)) for field in document.get("fields") or [])
    def counts(fields):
        return dict(total=len(fields),effective=sum(f.get("effective_value") not in (None,"",[]) for _,f in fields),
                    suggested=sum(f.get("suggested_value") not in (None,"",[]) for _,f in fields),
                    accepted=sum(f.get("status")=="accepted" for _,f in fields),
                    needs_review=sum(f.get("status")=="needs_review" for _,f in fields),
                    conflict=sum(f.get("status")=="conflict" for _,f in fields),
                    missing=sum(f.get("status")=="missing" for _,f in fields))
    adopted=[]; categories={"prefill_pending":[],"true_missing":[],"conflict":[],"uncertain_without_value":[]}
    for (old_doc,old),(new_doc,new) in zip(before,after):
        identity=dict(key=new.get("key"),doc_code=new_doc)
        if old.get("effective_value") in (None,"",[]) and new.get("effective_value") not in (None,"",[]):
            adopted.append({**identity,"value":new.get("effective_value"),"status":new.get("status"),
                            "source":new.get("source"),"verification_status":new.get("verification_status")})
        if new.get("status")=="conflict": categories["conflict"].append({**identity,"suggested_value":new.get("suggested_value"),"issues":new.get("issues")})
        elif new.get("status")=="missing": categories["true_missing"].append({**identity,"issues":new.get("issues")})
        elif new.get("effective_value") in (None,"",[]) and new.get("suggested_value") not in (None,"",[]):
            categories["prefill_pending"].append({**identity,"suggested_value":new.get("suggested_value"),"issues":new.get("issues")})
        elif new.get("status")=="needs_review":
            categories["uncertain_without_value"].append({**identity,"issues":new.get("issues")})
    refreshed["decision_refresh"]={"before":counts(before),"after":counts(after),"adopted":adopted,"pending":categories}
    if resolve_with_ai:
        refreshed=resolve_parse_fields(refreshed,runner=runner)
    return refreshed


def _settled(spec,candidates):
    """是否已经"看清"这个字段，不需要再做区域重读/像素盲读。

    不能拿 ``resolve()['status']=='accepted'`` 判断：采信口径已放宽成"只要值站得住
    就先落表"，accepted 表示"可以先落到表里给人改"，不表示"已经核实清楚"。混用会
    让只有 LOW_OCR_SCORE 的勾选类字段跳过整页重读，把没看清的勾直接落成事实。
    这里的口径是：已采信，且至少有一个候选本身没有留下任何瑕疵。
    """
    return (resolve(spec,candidates)['status']=='accepted'
            and any(not c.get('issues') and c.get('normalized_value') is not None for c in candidates))


def extract_pixel_candidates(semantic,views,tcode,specs,ocr_pages):
    """Existing independent read, reusable without fabricating unsettled candidates."""
    views=[replace(view,blocks=[],inline_objects=[]) for view in views]
    numbers={view.number for view in views}
    ocr_sources=[dict(block_id=b.id,page=p.number,bbox=deepcopy(b.bbox),text=b.text,
                      method=b.method,score=b.score) for p in ocr_pages if p.number in numbers for b in p.blocks]
    results=[]
    for candidate in semantic.extract(views,tcode,specs,visual=True):
        if not isinstance(candidate,dict):continue
        spec=next((s for s in specs if s['key']==candidate.get('key')),None)
        if spec is None:continue
        result=validate_candidate(candidate,spec,views,'vision')
        result.update(ocr_sources=deepcopy(ocr_sources),ocr_sources_in_visual_request=False,
                      verification='pixels_without_regional_ocr')
        results.append(result)
    return results


class ParsingPipeline:
    def __init__(self,cfg:ParserSettings|None=None,ocr=None,semantic=None,progress=None,business_runner=None,review_definition=None):
        self.review_definition=deepcopy(review_definition)
        self.cfg=cfg or get_settings()
        self.ocr=ocr or RoutedOcrProvider(self.cfg)
        self.semantic=semantic or OpenAICompatibleVisionProvider(self.cfg)
        self.progress=progress or (lambda **kwargs:None)
        self.business_runner=business_runner
        # Explicit injected providers may own mutable test/session state. The
        # normal path creates an independent provider pair for every file.
        self._parallel_documents=ocr is None and semantic is None
        self._parallel_semantic=semantic is None
        self._page_timings=[]
        self._cached_ocr_only=False

    def _provider_factory(self):
        return OpenAICompatibleVisionProvider(self.cfg.model_copy(deep=True))

    def _execute_page_jobs(self,jobs,call,*,max_workers=None):
        """Providers run independently; only the caller publishes progress/results."""
        from .parallel import run_phase
        completed=0;active={}
        def on_event(index,kind,event):
            nonlocal completed
            job=jobs[index]
            if kind=='started':active[index]=job.get('pages') or [p.number for p in job.get('context',[])]
            elif kind=='finished':
                active.pop(index,None);completed+=1
            self.progress(**job['progress_event'],total_chunks=len(jobs),completed_chunks=completed,
                          active_pages=sorted({n for numbers in active.values() for n in numbers}))
        outcomes,timing=run_phase(jobs,lambda index,job,emit:call(job),progress=on_event,
                                  max_workers=max_workers or min(8,self.cfg.ai_request_concurrency))
        timing['stage']=jobs[0]['progress_event']['stage'] if jobs else 'empty'
        for job,outcome,receipt in zip(jobs,outcomes,timing['groups']):
            receipt['pages']=job.get('pages') or [p.number for p in job.get('context',[])]
            if isinstance(outcome,dict):
                receipt['usage']=outcome.get('usage')
                if outcome.get('error') is not None:receipt['exception_type']=type(outcome['error']).__name__
                if outcome.get('cleanup_error'):receipt['cleanup_error']=outcome['cleanup_error']
            elif getattr(outcome,'cleanup_error',None):receipt['cleanup_error']=outcome.cleanup_error
        self._page_timings.append(timing)
        return outcomes

    def _candidate_batches(self,chunks,tcode,specs,*,visual,filename,total_pages):
        """Replay in source order, including original truncation splits and retries."""
        stage='vision' if visual else 'mapping'
        jobs=[dict(context=chunk,pages=[p.number for p in chunk],
                   progress_event=dict(stage=stage,filename=filename,page=chunk[0].number,total_pages=total_pages))
              for chunk in chunks if chunk]
        def call(job):
            provider=None;outcome={}
            try:
                provider=self._provider_factory() if self._parallel_semantic else self.semantic
                if visual and callable(getattr(provider,'extract_with_observations',None)):
                    envelope=provider.extract_with_observations(job['context'],tcode,deepcopy(specs))
                    outcome['raw']=envelope['fields']
                    outcome['observations']=envelope.get('observations')
                else:
                    outcome['raw']=provider.extract(job['context'],tcode,deepcopy(specs),visual=visual)
            except Exception as exc:outcome['error']=exc
            finally:
                if provider is not None:
                    outcome['usage']=deepcopy(getattr(provider,'last_usage',None))
                    if self._parallel_semantic:
                        try:provider.close()
                        except Exception as exc:outcome['cleanup_error']=type(exc).__name__
            return outcome
        if self._parallel_semantic:
            workers=self.cfg.ai_request_concurrency if visual else min(self.cfg.mapping_concurrency,self.cfg.ai_request_concurrency)
            outcomes=self._execute_page_jobs(jobs,call,max_workers=workers)
            pairs=zip(jobs,outcomes)
        else:
            def serial_calls():
                for job in jobs:
                    self.progress(**job['progress_event'])
                    yield job,call(job)
            pairs=serial_calls()
        for job,outcome in pairs:
            chunk=job['context'];error=outcome.get('error')
            if isinstance(error,ParseError) and str(error)=='SEMANTIC_OUTPUT_TRUNCATED' and len(chunk)>1:
                # Each retry still uses full original pages; neighbours survive
                # visual boundaries when literal continuation was requested.
                overlap=int(visual and any(s.get('visual_context')=='continuation' for s in specs))
                middle=(len(chunk)+1)//2 if visual else len(chunk)//2
                parts=_chunks(chunk,middle,overlap) if visual else [chunk[:middle],chunk[middle:]]
                self._page_timings.append(dict(stage=stage+'_retry',reason='SEMANTIC_OUTPUT_TRUNCATED',
                    source_pages=job['pages'],retry_pages=[[p.number for p in part] for part in parts],
                    context_complete=False))
                yield from self._candidate_batches(parts,tcode,specs,visual=visual,filename=filename,total_pages=total_pages)
                continue
            yield chunk,outcome

    def close(self):
        for provider in (self.ocr,self.semantic):
            close=getattr(provider,"close",None)
            if close: close()

    def _retry_regions(self,pages,tcode,specs,candidates):
        regions={};attempts=[]
        for spec in specs:
            choices=bool(spec.get('choices'))
            context_review=spec.get('visual_context') in {'selection_group','deleted_text','continuation'}
            if spec['data_type'] not in {'money','decimal','unit','date','account'} and not choices and not context_review:continue
            active=[c for c in candidates[spec['key']] if not c.get('superseded')]
            if _settled(spec,active):continue
            if context_review:
                # A text field can contain selection marks or deleted words.
                # Keep the entire page, including every alternative and label;
                # do not repeat OCR or infer a crop around a presumed answer.
                for c in active:
                    if c.get('method')!='vision' or not (c.get('evidence') or c.get('raw_value')):continue
                    numbers={e.get('page') for e in c.get('evidence',[])}
                    if type(c.get('page')) is int:numbers.add(c['page'])
                    for number in sorted(n for n in numbers if type(n) is int and any(p.number==n for p in pages)):
                        region=regions.setdefault(number,{'boxes':[],'specs':[]})
                        region['full_page_choices']=True
                        region['pixels_only']=True
                        if spec not in region['specs']:region['specs'].append(spec)
                continue
            for c in reversed(active):
                if choices and not (c.get('method')=='vision' and c.get('visual_state')=='selected'
                    and set(c['issues'])=={'LOW_OCR_SCORE'}):continue
                if c.get('source') and set(c['issues']) & {'VALUE_SOURCE_MISMATCH','RAW_VALUE_NOT_GROUNDED','LOW_OCR_SCORE'}:
                    source=c['source'];region=regions.setdefault(source['page'],{'boxes':[],'specs':[]})
                    if choices:region['full_page_choices']=True
                    region['boxes'].append(source['bbox'])
                    if spec not in region['specs']:region['specs'].append(spec)
                    break
        for number,region in list(regions.items())[:self.cfg.regional_retry_pages]:
            page=next(p for p in pages if p.number==number)
            boxes=region['boxes']
            bbox=([min(b[0] for b in boxes),min(b[1] for b in boxes),max(b[2] for b in boxes),max(b[3] for b in boxes)]
                  if boxes else [0,0,1,1])
            prepared=upscale_page(page,self.cfg.max_pixels) if region.get('full_page_choices') else crop_page(page,bbox,self.cfg.max_pixels)
            adjacent=[p for p in pages if abs(p.number-number)==1] if region.get('pixels_only') else []
            if self.cfg.max_vision_pages_per_call==2:
                adjacent=sorted(adjacent,key=lambda p:p.number<number)
            adjacent=adjacent[:self.cfg.max_vision_pages_per_call-1]
            if prepared is None and region.get('pixels_only'):
                # Removing OCR is new input even without enlargement or neighbours.
                prepared=(deepcopy(page),(0,0,page.width,page.height))
            if prepared is None:continue
            crop,box=prepared
            attempt=dict(page=number,bbox=[box[0]/page.width,box[1]/page.height,box[2]/page.width,box[3]/page.height],
                         keys=[s['key'] for s in region['specs']],status='started')
            if region.get('full_page_choices'):attempt['context']='full_page_choices'
            attempts.append(attempt)
            new_blocks=[]
            try:
                if not region.get('pixels_only') and not self._cached_ocr_only:
                    self.progress(stage='ocr_region',page=number,total_pages=len(pages))
                    new_blocks=remap_blocks(self.ocr.analyze(crop),page,box,len(attempts))
                    page.blocks.extend(new_blocks)
            except Exception as exc:
                code=str(exc) if isinstance(exc,ParseError) else 'REGIONAL_OCR_FAILED'
                attempt.update(ocr_error=code,code=code,exception_type=type(exc).__name__)
            try:
                self.progress(stage='vision_region',page=number,total_pages=len(pages))
                # Blocks sent with the crop use crop-local normalized geometry.
                # Only wholly contained blocks can locate a crop reading.
                x0,y0,x1,y1=box
                crop.blocks=[Block(b.id,b.text,
                    [(b.bbox[0]*page.width-x0)/(x1-x0),(b.bbox[1]*page.height-y0)/(y1-y0),
                     (b.bbox[2]*page.width-x0)/(x1-x0),(b.bbox[3]*page.height-y0)/(y1-y0)],
                    b.score,b.method,b.bbox_issue,
                    transform_geometry(b.source_geometry,lambda x,y:
                        ((x*page.width-x0)/(x1-x0),(y*page.height-y0)/(y1-y0)))) for b in page.blocks
                    if _valid_bbox(b.bbox) and x0<=b.bbox[0]*page.width and y0<=b.bbox[1]*page.height
                    and b.bbox[2]*page.width<=x1 and b.bbox[3]*page.height<=y1]
                if box==(0,0,page.width,page.height):crop.inline_objects=deepcopy(page.inline_objects)
                views=[crop]
                if region.get('pixels_only'):
                    # Keep image context, but hide OCR from this independent read.
                    # Validate against exactly these views, not the original blocks.
                    views=[replace(view,blocks=[],inline_objects=[]) for view in [crop,*adjacent]]
                attempt.update(image_sha256=hashlib.sha256(crop.image).hexdigest(),
                               image_width=crop.width,image_height=crop.height,
                               context_pages=[p.number for p in views],ocr_attempted=not region.get('pixels_only',False) and not self._cached_ocr_only)
                raw=(extract_pixel_candidates(self.semantic,views,tcode,region['specs'],pages)
                     if region.get('pixels_only') else self.semantic.extract(views,tcode,region['specs'],visual=True))
                for candidate in raw:
                    if not isinstance(candidate,dict):continue
                    spec=next((s for s in region['specs'] if s['key']==candidate.get('key')),None)
                    if spec is None:continue
                    c=candidate if region.get('pixels_only') else validate_candidate(candidate,spec,views,'vision')
                    # Only server-owned crop/OCR geometry is mapped back; model
                    # coordinates never become evidence. Image-only BBox stays null.
                    locations=[c.get('source'),*c.get('evidence',[])]
                    for location in locations:
                        if not location or location.get('page')!=number or not _valid_bbox(location.get('bbox')):continue
                        b=location['bbox']
                        location['bbox']=[(x0+b[0]*(x1-x0))/page.width,(y0+b[1]*(y1-y0))/page.height,
                                          (x0+b[2]*(x1-x0))/page.width,(y0+b[3]*(y1-y0))/page.height]
                    c['pixel_evidence']=dict(page=number,bbox=attempt['bbox'],
                        image_sha256=attempt['image_sha256'],page_image_sha256=hashlib.sha256(page.image).hexdigest())
                    c['verification']='regional_ocr_and_pixels' if new_blocks else 'pixels_without_regional_ocr'
                    # A successful retry must actually cite the new regional OCR.
                    if new_blocks and not any(i in {b.id for b in new_blocks} for i in c['block_ids']):
                        c['issues'].append('REGIONAL_EVIDENCE_NOT_USED')
                    # Revalidation adds evidence; it does not discard an
                    # existing same-value candidate with a possibly better scope.
                    candidates[spec['key']].append(c)
                attempt.update(status='completed',blocks=len(new_blocks))
            except ParseError as exc:
                # An optional rescue failure cannot invalidate unrelated, verified fields.
                attempt.update(status='failed',code=str(exc))
        return attempts

    def _correct_from_pixels(self,pages,specs,candidates):
        attempts=[]
        transcribe=getattr(self.semantic,'transcribe_region',None)
        if not callable(transcribe):return attempts
        for spec in specs:
            if len(attempts)>=self.cfg.visual_correction_fields:break
            active=[c for c in candidates[spec['key']] if not c.get('superseded')]
            if spec['data_type'] not in {'money','decimal','unit'} and not any(
                c.get('identifier_boundary', {}).get('kind') == 'possible_following_field_merge' for c in active):continue
            if _settled(spec,active) or resolve(spec,active)['status']=='conflict':continue
            for original in reversed(active):
                prepared=correction_crop(original,spec,pages,self.cfg.max_pixels)
                if prepared is None:continue
                crop,source=prepared
                attempt=dict(source,keys=[spec['key']],stage='blind_pixel_transcription',status='started')
                attempts.append(attempt)
                try:
                    self.progress(stage='vision_correction',page=crop.number,total_pages=len(pages))
                    transcription=transcribe(crop,spec)
                    c=validate_transcription(original,spec,transcription,source)
                    # Keep the original candidate and append the independent
                    # pixel reading for an auditable comparison.
                    candidates[spec['key']].append(c)
                    attempt.update(status='accepted' if not c['issues'] else 'needs_review',issues=c['issues'])
                except ParseError as exc:attempt.update(status='failed',code=str(exc))
                break
        return attempts

    @scoped_pipeline
    def parse_document(self,path:Path,filename:str,pdf_url:str|None=None,*,type_code=None):
        start=time.monotonic()
        self._page_timings=[]
        pages=prepare(path,self.cfg)
        ocr_cache=ResultCache(root_dir=self.cfg.result_cache_dir or None)
        digest=file_digest(path)
        cached=ocr_cache.load_ocr_pages(digest,len(pages))
        if self._cached_ocr_only and cached is None:
            raise ParseError('OCR_CACHE_REQUIRED_MISSING_OR_INCOMPLETE')
        if cached:
            for page,stored in zip(pages,cached['pages']):
                page.blocks=[Block(**deepcopy(b)) for b in stored['blocks']]
                page.inline_objects=[InlineObject(**deepcopy(b)) for b in stored.get('inline_objects') or []]
                page.inline_object_warnings=deepcopy(stored.get('inline_object_warnings') or [])
                page.needs_ocr=False
            self.progress(stage='ocr_cache',filename=filename,total_pages=len(pages))
        tcode=type_code or guess_type(filename)
        classification=None
        candidates=defaultdict(list)
        errors=[]
        ocr_pages=[page for page in pages if page.needs_ocr]
        if ocr_pages:
            # 先报一页"开工"，之后的真实页码由 on_page 逐页推进。
            self.progress(stage="ocr",filename=filename,page=ocr_pages[0].number,total_pages=len(pages))
        if cached:
            pass
        elif hasattr(self.ocr,"analyze_pages"):
            on_page=None
            if getattr(self.ocr,"supports_page_progress",False):
                def on_page(done,total,number,_filename=filename,_total=len(pages)):
                    self.progress(stage="ocr",filename=_filename,page=number,total_pages=_total)
            outcomes=(self.ocr.analyze_pages(path,pages,on_page=on_page) if on_page
                else self.ocr.analyze_pages(path,pages))
            for page in pages:
                if not page.needs_ocr:continue
                outcome=outcomes.get(page.number,ParseError("OCR_RESULT_MISSING"))
                if isinstance(outcome,ParseError):
                    page.errors.append(str(outcome));errors.append(dict(page=page.number,code=str(outcome)))
                else:
                    page.blocks=outcome
        else:
            for page in pages:
                if page.needs_ocr:
                    try: page.blocks=self.ocr.analyze(page)
                    except ParseError as exc:
                        page.errors.append(str(exc)); errors.append(dict(page=page.number,code=str(exc)))
        if not cached and all(p.blocks and not p.errors for p in pages):
            try:
                ocr_cache.store_ocr_pages(dict(schema='normalized-ocr-pages/1',source_sha256=digest,
                    page_map={str(p.number):p.number for p in pages},pages=[dict(number=p.number,
                    width=p.width,height=p.height,blocks=[asdict(b) for b in p.blocks],errors=[],
                    inline_objects=[asdict(b) for b in p.inline_objects],
                    inline_object_warnings=p.inline_object_warnings) for p in pages]),
                    provenance={'kind':'pipeline_ocr_or_native','ocr_provider':self.cfg.ocr_provider})
            except (OSError,ValueError):pass
        self._ocr_cache_audit=dict(reused=bool(cached),source_sha256=digest,page_count=len(pages),
            **({'cache_sha256':cached['cache_sha256'],'provenance':cached['provenance']} if cached else {}))
        # Retain the original text before regional/model work. Later task chat
        # must also be able to read clauses that no extracted field referenced.
        ocr_text_pages=[dict(page=page.number,text='\n'.join(block.text for block in page.blocks),
            blocks=[block_source(block,page.number) for block in page.blocks],
            method='stored_ocr' if cached or page.needs_ocr else 'native_text',
            issues=list(page.errors)) for page in pages]
        if tcode not in FIELDS and not type_code:
            # Native text / the ordinary OCR pass runs first, even for an unknown
            # filename. Classification and extraction share these same pages.
            classify=getattr(self.semantic,'classify_document',None)
            if callable(classify):
                self.progress(stage='classification',filename=filename,total_pages=len(pages))
                digest=hashlib.sha256(path.read_bytes()).hexdigest()
                try:
                    observation=classify(pages)
                    tcode=observation.get('type_code')
                    observation=dict(observation,source_sha256=digest,status='classified' if tcode in FIELDS else 'unresolved')
                except Exception as exc:
                    observation=dict(source_sha256=digest,status='failed',
                        code=str(exc) if isinstance(exc,ParseError) else 'DOCUMENT_CLASSIFICATION_FAILED')
                classification=dict(content_observation=observation)
        if tcode not in FIELDS:
            return dict(doc_code="",type_code="UNKNOWN",type_label="未识别类型，请核实文件类别",source_filename=filename,
                pdf_file=pdf_url,fields=[],status="needs_review",issues=["UNKNOWN_DOCUMENT_TYPE",*errors],page_count=len(pages),
                ocr_text_pages=ocr_text_pages,
                **({'classification':classification} if classification is not None else {}),
                source_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),schema_version=SCHEMA_VERSION)
        numbered_invoice = tcode=='PROFORMA_INVOICE' and len(pages)>1
        goods_scope=None
        commercial_goods=tcode in {'COMMERCIAL_CONTRACT','COMMERCIAL_ORDER'}
        if commercial_goods:
            from .goods_tables import native_goods_scope
            # Native geometry is an optional helper. Its failure must not
            # prevent the image-backed row extractor from seeing the original.
            try:goods_scope=native_goods_scope(path,pages)
            except Exception:
                goods_scope=dict(status='unavailable',method='pdfplumber_native_table',
                    regions=[],rows=[],description_sources=[],issues=['NATIVE_TABLE_SCOPE_UNAVAILABLE'])
        numbered_goods=bool(goods_scope and goods_scope['status']=='detected')
        specs=[s for s in FIELDS[tcode] if not ((numbered_invoice or commercial_goods) and s['key']=='line_items')]
        if numbered_goods:
            specs=[dict(s,note=s.get('note','')+' 提取本文件完整合同编号（包括所有后缀），不要截短编号，也不要用正文引用的发票号替代合同号。')
                   if s['key']=='contract_no' else s for s in specs]
        # Review every prepared page, including native-text pages where the text
        # mapper produced no candidate. OCR success is not an image-call gate.
        visual_pages={p.number for p in pages}
        semantic_plan=None
        if tcode=='FACILITY_LETTER':
            from .semantic_chunks import semantic_chunks
            planned,semantic_plan=semantic_chunks(pages,
                ordinary_page_limit=min(self.cfg.max_vision_pages_per_call,self.cfg.semantic_context_pages),
                semantic_page_limit=self.cfg.semantic_context_pages)
            mapping_chunks=[part.pages for part in planned]
        else:mapping_chunks=_chunks(pages,self.cfg.max_vision_pages_per_call)
        for chunk,outcome in self._candidate_batches(mapping_chunks,tcode,specs,visual=False,filename=filename,total_pages=len(pages)):
            try:
                if outcome.get('error') is not None:raise outcome['error']
                raw=outcome['raw']
                for candidate in raw:
                    if not isinstance(candidate,dict):
                        errors.append(dict(page=chunk[0].number,code='SEMANTIC_INVALID_FIELD'))
                        continue
                    spec=next((s for s in specs if s["key"]==candidate.get("key")),None)
                    if spec is None:
                        errors.append(dict(page=chunk[0].number,code='SEMANTIC_UNKNOWN_FIELD_KEY'))
                        continue
                    c=validate_candidate(candidate,spec,chunk,"ocr_semantic")
                    candidates[spec["key"]].append(c)
                    # Pixel verification of every page supporting a business field. This catches
                    # high-score OCR beneath a strike-through, even on text-layer PDFs.
                    visual_pages.update(e["page"] for e in c["evidence"])
            except ParseError as exc:
                errors.append(dict(page=chunk[0].number,code=str(exc)))
            visual_pages.update(p.number for p in chunk if p.needs_ocr or p.errors)
        # Long literal fields need the pages on either side of a batch boundary
        # in one request. Reuse one boundary page, not OCR or a new agent.
        overlap=int(any(s.get('visual_context')=='continuation' for s in specs))
        vision_chunks=(mapping_chunks if semantic_plan is not None else
                       _chunks([p for p in pages if p.number in visual_pages],self.cfg.max_vision_pages_per_call,overlap))
        source_sha256=hashlib.sha256(path.read_bytes()).hexdigest()
        visual_observations=[]
        for chunk,outcome in self._candidate_batches(vision_chunks,tcode,specs,visual=True,filename=filename,total_pages=len(pages)):
            try:
                if outcome.get('error') is not None:raise outcome['error']
                raw=outcome['raw']
                for observation in _visual_observations(outcome.get('observations'),chunk,source_sha256):
                    if observation not in visual_observations:
                        visual_observations.append(observation)
                visual_by_key=defaultdict(list)
                for candidate in raw:
                    if not isinstance(candidate,dict):
                        errors.append(dict(page=chunk[0].number,code='SEMANTIC_INVALID_FIELD'))
                        continue
                    spec=next((s for s in specs if s["key"]==candidate.get("key")),None)
                    if spec is None:
                        errors.append(dict(page=chunk[0].number,code='SEMANTIC_UNKNOWN_FIELD_KEY'))
                        continue
                    visual_by_key[spec["key"]].append(validate_candidate(candidate,spec,chunk,"vision"))
                for key,items in visual_by_key.items():
                    key_spec=next(s for s in specs if s['key']==key)
                    # Keep same-value hypotheses from both channels. A later visual
                    # response must not erase an earlier, better-grounded candidate;
                    # resolve() can choose the clean candidate while retaining both
                    # evidence trails for review.
                    candidates[key].extend(items)
            except ParseError as exc:
                errors.append(dict(page=chunk[0].number,code=str(exc)))
        regional_attempts=self._retry_regions(pages,tcode,specs,candidates)
        regional_attempts.extend(self._correct_from_pixels(pages,specs,candidates))
        fields=[]
        error_pages={e.get('page') for e in errors if isinstance(e,dict) and isinstance(e.get('page'),int)}
        nonfatal_error_codes=_NONFATAL_ERROR_CODES
        for spec in specs:
            all_candidates=candidates[spec["key"]]
            active=[c for c in all_candidates if not c.get("superseded")]
            f=resolve(spec,active,page_failed=bool(errors))
            f["candidates"]=all_candidates
            # Pixel verification is a separate quality state, not a value gate.
            if f["status"]=="accepted" and not any(c["method"]=="vision" and not c["issues"] for c in active):
                f.update(verification_status="needs_review",absence_kind=ABSENCE_UNVERIFIED)
                f["issues"].append("PIXEL_VERIFICATION_REQUIRED")
            affected_by_error=(not error_pages or any(
                e.get('page') in error_pages
                for c in active for e in (c.get('evidence') or [])
                if isinstance(e,dict)
            ))
            blocking_errors=[e for e in errors if e.get('code') not in nonfatal_error_codes]
            if blocking_errors and f["status"]=="accepted" and affected_by_error:
                # Missing pages/chunks may contain a conflicting or limiting clause;
                # do not spread a page-local failure to unrelated evidence.
                f.update(verification_status="needs_review",absence_kind=ABSENCE_UNREADABLE)
                f["issues"].append("DOCUMENT_INCOMPLETE")
            fields.append(f)
        for f in fields:
            # Every unresolved field states why, so a reader never sees a bare empty value.
            if f["status"] in {"missing","needs_review"} and f.get("absence_kind") is None:
                f["absence_kind"]=ABSENCE_UNKNOWN
        by_key={f['key']:f for f in fields}
        for value_key,unit_key in [('quantity','quantity_unit'),('unit_price','price_unit'),
                                   ('net_weight','weight_unit'),('gross_weight','weight_unit'),('package_count','package_unit')]:
            value_field=by_key.get(value_key);unit_field=by_key.get(unit_key)
            if value_field and unit_field and value_field['status']=='accepted' and unit_field['status']!='accepted':
                value_field.update(verification_status='needs_review')
                value_field['issues'].append('MEASUREMENT_UNIT_UNRESOLVED')
        if tcode=="FACILITY_LETTER":
            apply_facility_applicability(fields)
        structure_attempts=[]
        if numbered_invoice:
            from .invoice_items import extract_invoice_items
            items,structure_attempts=extract_invoice_items(pages,self.semantic,self.cfg,self.progress,document_errors=errors)
            fields.insert(next(i for i,s in enumerate(FIELDS[tcode]) if s['key']=='line_items'),items)
        if numbered_goods:
            from .goods_tables import scope_pages
            from .invoice_items import extract_invoice_items
            items,structure_attempts=extract_invoice_items(scope_pages(pages,goods_scope),self.semantic,self.cfg,self.progress,
                document_errors=errors,expected_rows=goods_scope['rows'],scope_issues=goods_scope['issues'],
                expected_description_sources=goods_scope['description_sources'],document_total_pages=len(pages),
                context_note='当前文件为商业合同或订单，仅抽取已提供块范围的编号商品表，不将正文条款编号作为商品行。图像中范围之外的正文不进入记录。必须完整引用描述列的全部文字；下一页表头下、首个行号上方的无编号描述可能续接本页末行，应回看并保留，不能只读本页已有的描述开头。')
            items['table_scope']=goods_scope
            fields.insert(next(i for i,s in enumerate(FIELDS[tcode]) if s['key']=='line_items'),items)
        elif commercial_goods:
            from .invoice_items import extract_invoice_items
            items,structure_attempts=extract_invoice_items(pages,self.semantic,self.cfg,self.progress,
                document_errors=errors,scope_issues=[*(goods_scope or {}).get('issues',[]),'NATIVE_TABLE_SCOPE_NOT_CONFIRMED'],
                document_total_pages=len(pages),numbered=False,
                context_note='当前文件为商业合同或订单。原生表格范围未确认，仅作为定位缺口；请直接检查原图商品表。不得将正文条款当商品行，也不得推算缺失单元格。')
            items['table_scope']=goods_scope
            fields.insert(next(i for i,s in enumerate(FIELDS[tcode]) if s['key']=='line_items'),items)
        if tcode=='FACILITY_LETTER':
            parallel_records=(dict(execute_requests=self._execute_page_jobs,provider_factory=self._provider_factory)
                              if self._parallel_semantic else {})
            structured,structure_attempts=extract_structures(pages,self.semantic,self.cfg,self.progress,**parallel_records)
            terms,terms_attempts=extract_terms(pages,self.semantic,self.cfg,self.progress,**parallel_records)
            structured.append(terms)
            structure_attempts.extend(terms_attempts)
            if errors:
                for f in structured:
                    if f['status']=='accepted':
                        f.update(verification_status='needs_review')
                        f['issues'].append('DOCUMENT_INCOMPLETE')
            from .term_facts import derive_term_facts
            terms['term_facts']=derive_term_facts(terms['row_results'],terms['status'],errors)
            fields.extend(structured)
        # Keep the compatibility `value` as the effective value, while ensuring
        # the explicit decision fields reflect every later gate (pixel review,
        # document completeness, unit coupling and facility applicability).
        for f in fields:
            f["effective_value"] = f.get("value")
            f.setdefault("verification_status", f.get('status'))
            f.setdefault("suggested_value", None)
        unresolved=[f["key"] for f in fields if f["required"] and f["status"]!="accepted"]
        pending=[f["key"] for f in fields if f["status"] in {"conflict","needs_review"}]
        # Keep non-fatal capability diagnostics in the receipt for the UI; field
        # scoping above prevents them from erasing unrelated candidates.
        report_errors=errors
        # Regional OCR adds genuine source blocks later. Keep its geometry too,
        # without replacing the original whole-page text with repeated crops.
        for original_page in ocr_text_pages:
            page=next(p for p in pages if p.number==original_page['page'])
            original_page['blocks']=[block_source(block,page.number) for block in page.blocks]
        return dict(doc_code="",type_code=tcode,type_label=TYPE_LABELS[tcode],source_filename=filename,
            pdf_file=pdf_url,fields=fields,status="needs_review" if unresolved or pending or report_errors else "ready",
            issues=report_errors,unresolved_required=unresolved,page_count=len(pages),
            source_sha256=source_sha256,schema_version=SCHEMA_VERSION,
            **({'classification':classification} if classification is not None else {}),
            **({'visual_observations':visual_observations} if visual_observations else {}),
            regional_attempts=regional_attempts,
            structure_attempts=structure_attempts,
            page_parallelism=dict(phases=self._page_timings,semantic_plan=semantic_plan),
            page_diagnostics=[page_quality(page) for page in pages],
            ocr_text_pages=ocr_text_pages,
            field_diagnostics=[field_quality(field,regional_attempts) for field in fields],
            **({'goods_table_scope':goods_scope} if goods_scope is not None else {}),
            seconds=round(time.monotonic()-start,3))

    @staticmethod
    def _failed_upload(item,exc,digest=None):
        selected=item.get('type_code') or guess_type(item['filename'])
        code=str(exc) if isinstance(exc,ParseError) else 'DOCUMENT_PARSE_FAILED'
        return dict(doc_code='',type_code=selected if selected in FIELDS else 'UNKNOWN',
            type_label='文件解析未完成',source_filename=item['filename'],pdf_file=item.get('pdf_url'),
            fields=[],status='needs_review',issues=[code],source_sha256=digest,
            schema_version=SCHEMA_VERSION,page_count=0,page_diagnostics=[],
            parse_error={'code':code,'exception_type':type(exc).__name__})

    @scoped_pipeline
    def _parse_upload(self,item,run_id):
        cache=ResultCache(self.cfg.result_cache_enabled,self.cfg.result_cache_dir or None)
        digest=None
        # Cache keys and reuse semantics remain identical under concurrency.
        try:
            path=Path(item['path'])
            digest=file_digest(path)
            from .rule_fields import RULE_FIELD_SCHEMA_VERSION
            cache_version=context_version(self.cfg,SCHEMA_VERSION+':'+RULE_FIELD_SCHEMA_VERSION+definition_version(self.review_definition),
                item.get('type_code') or guess_type(item['filename']))
            options=item.get('parsing_options') or {}
            self._cached_ocr_only=bool(options.get('require_cached_ocr'))
            fresh_ai=bool(options.get('fresh_ai') or self._cached_ocr_only)
            record=None if fresh_ai else cache.load(digest,self.cfg.ocr_provider,self.cfg.vision_model,cache_version)
            # Older/imported incomplete receipts must not lock out the new
            # fallback; valid document caches retain their original keys.
            if record is not None and record.get('document',{}).get('type_code') not in FIELDS:
                record=None
            if record is not None:
                doc=cache.reused(record,item['filename'],item.get('pdf_url'))
                refresh_cached_decisions(doc)
                _project_document_fields(doc)
            else:
                selected=item.get('type_code') or guess_type(item['filename'])
                source=(cache.load_source(digest,self.cfg.ocr_provider,self.cfg.vision_model,
                    SCHEMA_VERSION+':'+RULE_FIELD_SCHEMA_VERSION,self.cfg)
                    if not fresh_ai and selected in FIELDS else None)
                if source is not None:
                    return _document_from_source(cache,source,item['filename'],item.get('pdf_url'),selected,original_path=path)
                doc=self.parse_document(path,item['filename'],item.get('pdf_url'),type_code=item.get('type_code'))
                doc['ocr_cache']=deepcopy(getattr(self,'_ocr_cache_audit',{}))
                doc['ai_cache_policy']='fresh' if fresh_ai else 'normal'
                blocking=[issue for issue in (doc.get('issues') or [])
                          if not (isinstance(issue,dict) and issue.get('code') in _NONFATAL_ERROR_CODES)]
                if not blocking:
                    try:cache.store(digest,self.cfg.ocr_provider,self.cfg.vision_model,cache_version,doc,run_id)
                    except OSError:pass
        except Exception as exc:
            doc=self._failed_upload(item,exc,digest)
        return doc

    def _refresh_cached_upload_visual(self,item,document):
        """Enrich cached source evidence with current targeted vision before SDK resolution.

        Keep the content/OCR cache valid. The existing visual source basis, not
        the age of a receipt, decides whether an image needs reading again.
        Store only parser evidence here, before this upload's SDK decisions.
        """
        targets={'DRAWDOWN_INSTRUCTION':{'interest_rate'},
                 'PAYMENT_INSTRUCTION':{'payment_account','amount_in_words','payee_bank_code'}}
        keys=targets.get(document.get('type_code'))
        if (document.get('cache') or {}).get('scope')=='source_artifact':return
        if not keys or not (document.get('cache') or {}).get('reused'):return
        from types import SimpleNamespace
        from .selective_visual import refresh_visual_sources
        # The same immutable parser fields used to create an import receipt
        # supply registered OCR blocks. Current model answers never pick pages.
        receipt=dict(source_sha256=document.get('source_sha256'),fields={
            field['key']:dict(machine=deepcopy(field)) for field in document.get('fields') or []})
        bound=SimpleNamespace(pdf_file=document.get('pdf_file'),fields={'_parsing':receipt})
        before={f['key']:deepcopy(f.get('selective_visual')) for f in document.get('fields') or []}
        try:
            refresh_visual_sources(bound,document,field_resolution_definitions(document['type_code']),
                set(),cfg=self.cfg,semantic=self.semantic,target_keys=keys)
            updated=any((field.get('selective_visual') or {}).get('status')=='completed' and
                        field.get('selective_visual')!=before.get(field['key'])
                        for field in document.get('fields') or [])
            if updated:
                from .rule_fields import RULE_FIELD_SCHEMA_VERSION
                version=context_version(self.cfg,SCHEMA_VERSION+':'+RULE_FIELD_SCHEMA_VERSION+definition_version(self.review_definition),
                    item.get('type_code') or guess_type(item['filename']))
                cached=deepcopy(document)
                origin=cached.pop('cache',{}).get('from_run_id')
                ResultCache(self.cfg.result_cache_enabled,self.cfg.result_cache_dir or None).store(
                    document['source_sha256'],self.cfg.ocr_provider,self.cfg.vision_model,version,cached,origin)
        except Exception as exc:
            # A local source/render/cache problem must not discard the original
            # fields or prevent the ordinary SDK from resolving independent work.
            document.setdefault('cleanup_diagnostics',[]).append(
                dict(code='CACHED_VISUAL_REFRESH_FAILED',exception_type=type(exc).__name__))

    @scoped_pipeline
    def parse(self,uploads:list[dict],run_id=None):
        for item in uploads:
            if (item.get('parsing_options') or {}).get('require_cached_ocr'):
                ResultCache(root_dir=self.cfg.result_cache_dir or None).require_ocr_pages(item['path'])
        documents=[];type_seq=defaultdict(int)
        timing=None
        if self._parallel_documents and len(uploads)>1:
            from .parallel import run_phase
            from threading import Lock
            active={};completed=0
            # Identical uploads must observe the first file's actual cache
            # receipt before deciding whether OCR is needed again.
            cache_locks={}
            for item in uploads:
                identity=(item.get('source_sha256') or str(Path(item['path']).resolve()),
                          item.get('type_code') or guess_type(item['filename']))
                cache_locks.setdefault(identity,Lock())
            def work(index,item,emit):
                child=None
                try:
                    child=ParsingPipeline(self.cfg.model_copy(deep=True),progress=emit,
                                          business_runner=self.business_runner,review_definition=self.review_definition)
                    identity=(item.get('source_sha256') or str(Path(item['path']).resolve()),
                              item.get('type_code') or guess_type(item['filename']))
                    with cache_locks[identity]:
                        document=child._parse_upload(item,run_id)
                except Exception as exc:
                    document=self._failed_upload(item,exc,item.get('source_sha256'))
                finally:
                    if child is not None:
                        try:child.close()
                        except Exception as exc:
                            document.setdefault('cleanup_diagnostics',[]).append(
                                {'code':'PARSER_CLOSE_FAILED','exception_type':type(exc).__name__})
                return document
            def on_event(index,kind,event):
                nonlocal completed
                item=dict(id=str(index),label='正在识别材料',materials=[uploads[index]['filename']])
                if kind=='started':active[index]=item
                elif kind=='finished':
                    active.pop(index,None)
                    completed+=1
                elif index in active:
                    active[index]={**{key:value for key,value in active[index].items()
                                      if key not in {'total_chunks','completed_chunks','active_pages'}},
                                   'label':event.get('stage','document'),
                                   **{key:event[key] for key in ('total_chunks','completed_chunks','active_pages') if key in event}}
                self.progress(**{**event,'stage':event.get('stage') or ('document_done' if kind=='finished' else 'document'),
                    'filename':uploads[index]['filename'],'total_documents':len(uploads),
                    'completed_documents':completed,'active_documents':list(active.values())})
            documents,timing=run_phase(deepcopy(uploads),work,progress=on_event)
            for receipt,document in zip(timing['groups'],documents):
                receipt.update(filename=document['source_filename'],cache_reused=bool((document.get('cache') or {}).get('reused')))
        else:
            for item in uploads:
                self.progress(stage='document',filename=item['filename'],total_documents=len(uploads),
                              completed_documents=len(documents))
                documents.append(self._parse_upload(item,run_id))
                self.progress(stage='document_done',filename=item['filename'],total_documents=len(uploads),
                              completed_documents=len(documents))
        # Identity is assigned in upload order, independently of completion order.
        for item,doc in zip(uploads,documents):
            type_seq[doc["type_code"]]+=1
            doc["doc_code"]=f"{doc['type_code']}-{type_seq[doc['type_code']]:02d}"
            from .classification import routing_metadata
            if self.review_definition:
                doc['review_definition'] = deepcopy(self.review_definition)
            doc['classification']=routing_metadata(item, doc)
            self._refresh_cached_upload_visual(item,doc)
        self.progress(stage='field_resolution',total_documents=len(uploads),completed_documents=len(documents))
        review_config=(uploads[0].get('review_config') or {}) if uploads else {}
        resolved=resolve_parse_fields({'documents':documents,'parse_run_id':run_id,
                                      **{k:review_config[k] for k in ('privacy_enabled','rule_set_id') if k in review_config}},runner=self.business_runner,
                                      progress=self.progress)
        documents=resolved['documents']
        def find(tcode,key):
            docs=[d for d in documents if d["type_code"]==tcode]
            if len(docs)!=1: return None
            return next((f["value"] for f in docs[0]["fields"] if f["key"]==key),None)
        from .facility import analyze_facility
        context=analyze_facility(documents)
        association_pending=any(d['type_code']=='FACILITY_LETTER' for d in documents) and context['status']!='ready'
        from .borrower import borrower_suggestion
        borrower_value,borrower_source=borrower_suggestion(documents,context)
        return dict(suggested_task_code="OCR-"+uuid.uuid4().hex[:12].upper(),
            suggested_borrower=borrower_value,suggested_borrower_source=borrower_source,
            suggested_currency=find("DRAWDOWN_INSTRUCTION","currency") or "",
            suggested_amount=find("DRAWDOWN_INSTRUCTION","amount"),documents=documents,
            facility_context=context,
            field_resolution=resolved['field_resolution'],
            **({'parsing_execution':timing} if timing is not None else {}),
            schema_version=SCHEMA_VERSION,status="needs_review" if association_pending or any(d.get("status")!="ready" for d in documents) else "ready")
