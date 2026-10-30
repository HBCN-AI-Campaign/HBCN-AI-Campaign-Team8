"""OCR -> field semantics -> targeted pixel verification -> validated evidence DTO."""
from collections import defaultdict
from copy import deepcopy
from pathlib import Path
from html.parser import HTMLParser
import hashlib
import math
import re
import time
import unicodedata
import uuid

from .config import ParserSettings, get_settings
from .amount_words import amount_matches, correct_amount_words_text, parse_amount_in_words
from .cache import ResultCache, file_digest, context_version
from .contracts import ParseError
from .field_policy import AUTO_ADOPTION_BASIS, auto_accept, is_auto_field
from .normalization import compact, equivalent, field_equivalent, identifier_source_check, normalize, normalize_source, normalize_choice, selection_label, _source_without_label
from .preprocess import prepare
from .providers import OpenAICompatibleVisionProvider, RoutedOcrProvider
from .registry import FIELDS, SCHEMA_VERSION, TYPE_LABELS, guess_type
from .regional import crop_page,remap_blocks,upscale_page
from .visual_correction import correction_crop,validate_transcription
from .structured import extract_structures
from .terms import extract_terms


def _chunks(items,size):
    return [items[i:i+size] for i in range(0,len(items),size)]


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
        iso = re.findall(r"\d{4}[-/.年]\d{1,2}[-/.月]\d{1,2}日?", unicodedata.normalize("NFKC", text))
        for chunk in iso:
            try:
                value = normalize(chunk, "date")
            except (ValueError, TypeError):
                continue
            if value:
                return value
        return None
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
    # The shared field mapping names Debit Date as the payment date used for
    # comparison. Preserve the source decision (including ambiguous dates)
    # rather than asking for a second manual entry or substituting Application Date.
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
    # 业务口径（大写金额核对 / 付款日期复用扣款日期 / 空值候选）放在采信之后，
    # 已解析过的回执刷新判定时同样生效。
    apply_derived_field_rules(document)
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


# ---------------------------------------------------------------------------
# 业务口径后处理（肖瑶 2026-10-29，支付指令）
#
# 这一段只做"落表口径"的收口，不负责从原件里读值：读值仍然是 OCR + 模型 +
# 候选核验那条链路。放在采信之后执行，因此不改变任何候选的证据状态。
# ---------------------------------------------------------------------------
EMPTY_OPTION_VALUE=None
EMPTY_OPTION_REASON="原件该栏为空（未填写）"
# 原件确实可能没有这一栏的字段：给一个"空"候选，避免业务员以为漏抓。
EMPTY_OPTION_KEYS={"PAYMENT_INSTRUCTION":("purpose",),
                   # 提款指令的"拟使用的授信段"本来就允许不填（"如适用"）。
                   "DRAWDOWN_INSTRUCTION":("tranche",)}
AMOUNT_WORDS_MATCHED="AMOUNT_IN_WORDS_MATCHES"
AMOUNT_WORDS_MISMATCH="AMOUNT_IN_WORDS_MISMATCH"
AMOUNT_WORDS_CORRECTED="AMOUNT_IN_WORDS_OCR_CORRECTED"
AMOUNT_WORDS_UNPARSED="AMOUNT_IN_WORDS_UNPARSED"
PAYMENT_DATE_DERIVED="PAYMENT_DATE_DERIVED_FROM_DEBIT"


def _add_issue(field,code):
    issues=field.setdefault("issues",[])
    if code not in issues:issues.append(code)


def _drop_issue(field,code):
    field["issues"]=[item for item in (field.get("issues") or []) if item!=code]


def _reconcile_amount_in_words(fields,specs):
    """金额大写：折算成数字后与小写金额核对，一致就直接采信。

    OCR 会把 three 读成 tnree；只要按语义折算出来的金额和小写金额一致，
    这个值就是站得住的，不必再让人逐字核对——把纠正过的词回写、留一条
    提醒即可。折算不出来或对不上时才交人工，绝不按小写金额反推大写文本。
    """
    by_key={field.get("key"):field for field in fields}
    words=by_key.get("amount_in_words")
    amount=by_key.get("amount")
    if words is None or amount is None or words.get("value_origin")=="human":
        return
    text=words.get("effective_value") or words.get("value") or words.get("suggested_value")
    parsed=parse_amount_in_words(text) if isinstance(text,str) and text.strip() else {"value":None,"corrections":[]}
    if parsed["value"] is None:
        # 工作值为空时，退一步在候选里找一段能折出数字的大写文本。
        for candidate in words.get("candidates") or []:
            if candidate.get("superseded") or candidate.get("absence_option"):
                continue
            candidate_text=candidate.get("normalized_value") or candidate.get("raw_value")
            if not isinstance(candidate_text,str) or not candidate_text.strip():
                continue
            attempt=parse_amount_in_words(candidate_text)
            if attempt["value"] is not None:
                text,parsed=candidate_text,attempt
                break
    if parsed["value"] is None:
        if isinstance(text,str) and text.strip():
            _add_issue(words,AMOUNT_WORDS_UNPARSED)
        return
    amount_value=amount.get("effective_value") or amount.get("value") or amount.get("suggested_value")
    matched=amount_matches(parsed["value"],amount_value)
    if matched is None:
        return
    if not matched:
        _drop_issue(words,AMOUNT_WORDS_MATCHED)
        _add_issue(words,AMOUNT_WORDS_MISMATCH)
        words.update(value=text,effective_value=text,suggested_value=text,
                     status="needs_review",verification_status="needs_review",
                     reason="大写金额折合 %s，与小写金额 %s 不一致，需人工核对。"%(parsed["value"],amount_value))
        return
    corrected=correct_amount_words_text(text,parsed["corrections"])
    _drop_issue(words,AMOUNT_WORDS_MISMATCH)
    # 两个候选只差一个 OCR 错字（tnree/three）时，折算结果已经说明谁对，不再报冲突。
    _drop_issue(words,"CONFLICTING_VALUES")
    _add_issue(words,AMOUNT_WORDS_MATCHED)
    if corrected!=text:
        # 原文（OCR 结果）留在 raw_value，落表值用纠正后的写法。
        _add_issue(words,AMOUNT_WORDS_CORRECTED)
        if not words.get("raw_value"):words["raw_value"]=text
    note="".join("（已按语义纠正 OCR 误识：%s）"%("、".join("%s→%s"%pair for pair in parsed["corrections"]))
                 if parsed["corrections"] else "")
    words.update(value=corrected,effective_value=corrected,suggested_value=corrected,
                 status="accepted",verification_status="accepted",
                 adoption_basis="amount_in_words_reconciled",absence_kind=None,
                 reason="大写金额折合 %s，与小写金额一致%s。"%(parsed["value"],note))


def _map_payment_date_from_debit(fields,specs):
    """付款日期：**没取到**付款日期时，复用扣款日期的值。

    业务口径（肖瑶 2026-10-29）：「没有找到付款日期，那么付款日期可以复用扣款日期」。
    所以只在付款日期没有值的时候补；原件/AI 已经给出付款日期的，一律不动。
    补出来的值带 derived_from 标记，扣款日期后续改判时才会跟着重算——这样既能跟上
    扣款日期，又不会覆盖任何"本来就有"的付款日期。人工改过的一律不动。
    """
    by_key={field.get("key"):field for field in fields}
    payment=by_key.get("payment_date")
    debit=by_key.get("debit_date")
    if payment is None or debit is None or payment.get("value_origin")=="human":
        return
    already_derived=bool(payment.get("derived_from"))
    payment_value=payment.get("effective_value") or payment.get("value") or payment.get("suggested_value")
    if payment_value not in (None,"",[]) and not already_derived:
        # 原件/模型自己找到了付款日期，就不拿扣款日期去盖它。
        return
    debit_value=debit.get("effective_value") or debit.get("value") or debit.get("suggested_value")
    if debit_value in (None,"",[]):
        return
    origin=next((candidate for candidate in debit.get("candidates") or []
                 if not candidate.get("superseded") and not candidate.get("absence_option")
                 and candidate.get("normalized_value")==debit_value and candidate.get("evidence")),None)
    mapped=deepcopy(origin) if origin else dict(block_ids=[],evidence=[],issues=[])
    mapped.update(key="payment_date",method="code_mapping",
                  value=debit_value,normalized_value=debit_value,
                  derived_from={"field_key":"debit_date","method":(origin or {}).get("method")},
                  reason="业务口径：付款日期即扣款日期，直接复用扣款日期的值。")
    settled=_debit_settled(debit)
    if not settled:
        mapped["issues"]=list(dict.fromkeys([*(mapped.get("issues") or []),"SOURCE_FIELD_UNVERIFIED"]))
    resolved=resolve(specs["payment_date"],[mapped])
    # 上一轮派生出来的候选要替换掉，否则会留下一个和扣款日期不一致的旧值。
    resolved["candidates"]=[candidate for candidate in (payment.get("candidates") or [])
                            if not candidate.get("derived_from")]+[mapped]
    resolved["derived_from"]=mapped["derived_from"]
    # 付款日期是借来的值：扣款日期还没核实完，付款日期当然也待核实——值先填上，
    # 状态跟着扣款日期走，不能出现"来源待核实、派生值却已采信"。
    status="accepted" if settled else "needs_review"
    issues=[PAYMENT_DATE_DERIVED]
    if not settled:
        issues.append("SOURCE_FIELD_UNVERIFIED")
    resolved.update(status=status,verification_status=status,value=debit_value,
                    effective_value=debit_value,suggested_value=debit_value,
                    adoption_basis="payment_date_from_debit",absence_kind=None,issues=issues)
    payment.clear()
    payment.update(resolved)


# 这些痕迹说明扣款日期本身还没核实完（冲突、来源未核实、只是预填），
# 派生出来的付款日期必须跟着一起待核实。
DEBIT_UNSETTLED_ISSUES=frozenset({"CONFLICTING_VALUES","SOURCE_FIELD_UNVERIFIED",
                                  "AI_UNRESOLVED_PREFILL","VALUE_SOURCE_MISMATCH",
                                  "VISUAL_REVIEW_REQUIRED","DOCUMENT_INCOMPLETE"})


def _debit_settled(debit):
    """扣款日期是否已经核实清楚：状态、核实状态、以及遗留痕迹都要干净。"""
    if debit.get("status")!="accepted":
        return False
    if (debit.get("verification_status") or "accepted")!="accepted":
        return False
    return not (set(debit.get("issues") or []) & DEBIT_UNSETTLED_ISSUES)


# ---------------------------------------------------------------------------
# 提款指令：借款主体 + 利率口径（肖瑶 2026-10-30）
#
# 同样只做"落表口径"收口：值仍然来自 OCR / 视觉 / 候选核验那条链路，这里只负责
# 把业务口径认的那句话找出来、把写法统一，并把"定不下来"的情况如实降级。
# ---------------------------------------------------------------------------
BORROWER_FROM_SEAL="BORROWER_FROM_SIGNATURE_SEAL"
BORROWER_PENDING_SIGNATURE="BORROWER_PENDING_SIGNATURE"
# 借款人＝客户（我司）一方，认的是签章页的盖章主体。文首那句
# 「致：XXXX（"贷款人"）」写的是**贷款人**，方向相反，绝不能拿来当借款人。
_COMPANY_TAIL=re.compile(r"([\u4e00-\u9fa5A-Za-z0-9()（）·]{2,40}?(?:股份有限公司|有限责任公司|有限公司|集团公司|公司))$")
INTEREST_OPTION_RESOLVED="INTEREST_RATE_OPTION_RESOLVED"
INTEREST_TENOR_UNDETERMINED="INTEREST_RATE_TENOR_UNDETERMINED"
INTEREST_SPANS_PAGES="INTEREST_RATE_SPANS_PAGES"
_OPTION_RE=re.compile(r"第\s*[（(]?\s*(i{1,3}|iv|v)\s*[）)]?\s*项",re.I)
_TENOR_VALUES=frozenset({1,2,3,5,6,7,10,12})
_BOX_OPEN="[【（(〔"
_BOX_CLOSE="]】）)〕"
_MARK_SELECT="☑√✓■●⊙◉▣"
_MARK_CLEAR="□☐✗✕×"
_STRIKE_ORDS={0x338,0x335,0x336,0x20E0}
_SEAL_MARKERS=("盖章","公章","签章","印章")


def _iter_source_texts(fields):
    """把所有字段的候选原文、证据文本按页序摊平，供只读的文本口径使用。

    第四项标记这段文本是不是**OCR 直读**的：视觉模型的转写会把勾选框"补全"成
    标准写法（把 1[5]年 写成 [1]/[5]年），恰好抹掉"哪个方框被手写盖掉"这个信号，
    所以判断勾选状态时只能信 OCR 直读的那一份。
    """
    items=[]
    for field in fields:
        for candidate in field.get("candidates") or []:
            page=candidate.get("page") or (candidate.get("source") or {}).get("page") or 0
            for key in ("raw_value","value","normalized_value"):
                text=candidate.get(key)
                if isinstance(text,str) and text.strip():
                    items.append((page if isinstance(page,int) else 0,text,candidate,False))
            for evidence in candidate.get("evidence") or []:
                if isinstance(evidence,dict) and isinstance(evidence.get("text"),str):
                    page=evidence.get("page")
                    machine_read=(evidence.get("text_origin")!="model_transcription"
                                  and evidence.get("method")!="vision_image")
                    items.append((page if isinstance(page,int) else 0,evidence["text"],candidate,machine_read))
    items.sort(key=lambda item:item[0])
    return items


def _signature_borrower_name(texts):
    """在签章处找盖章主体：认「XXXX有限公司（盖章）」这类写法。"""
    for text in texts:
        for marker in _SEAL_MARKERS:
            for match in re.finditer(marker,text):
                window=text[max(0,match.start()-60):match.start()]
                line=re.split(r"[\n\r，,。；;：:]",window)[-1]
                line=re.sub(r"[（(]\s*$","",line).strip("　 _")
                hit=_COMPANY_TAIL.search(line)
                if hit:
                    name=hit.group(1).strip("　 _")
                    if len(compact(name))>3:
                        return name
    return None


def _settle_borrower(fields,specs):
    """借款人：认签章页的盖章主体；看不到就挂"待核实"，绝不拿抬头里的银行顶上。

    业务口径（肖瑶 2026-10-30）：这张纸是客户写给银行的，文首
    「致：XXXX（"贷款人"）」括号前写的是**贷款人**（放款银行），方向和"借款人"相反，
    不能取。借款人就是客户自己（正文里称"我司"），一般凭文末签章认定；本件没看到
    盖章主体名称，就如实置为待核实，不猜、不用代词当值、也不跨文件补齐。
    """
    spec=specs.get("borrower")
    field=next((item for item in fields if item.get("key")=="borrower"),None)
    if spec is None or field is None or field.get("value_origin")=="human":
        return
    current=field.get("value")
    if isinstance(current,str) and compact(current) in {"我司","本公司","我公司","我方","甲方"}:
        # "我司"是代词，不是主体名称，不能当值落表。
        field.update(value=None,effective_value=None,status="needs_review",
                     verification_status="needs_review")
        current=None
    if current not in (None,"",[]) and not field.get("derived_from"):
        # 原件/模型已经给出主体名称（例如签章页直接读到了全称），不覆盖。
        return
    corpus=[text for _page,text,_candidate,_ocr in _iter_source_texts(fields)]
    name=_signature_borrower_name(corpus)
    if name is None:
        if field.get("value") in (None,"",[]):
            field.update(status="needs_review",verification_status="needs_review",
                         absence_kind="unknown",
                         reason="正文只称\"我司\"，抬头「致：…（\"贷款人\"）」写的是贷款人；"
                                "借款人须凭签章页盖章主体认定，原件未见可读的盖章主体名称，待核实。")
            _add_issue(field,BORROWER_PENDING_SIGNATURE)
        return
    try:
        normalized=normalize(name,"text")
    except (ValueError,TypeError):
        normalized=name
    if not normalized:
        return
    page,text,candidate=next((page,text,candidate) for page,text,candidate,_ocr in _iter_source_texts(fields)
                             if any(marker in text for marker in _SEAL_MARKERS))
    mapped=dict(key="borrower",value=name,normalized_value=normalized,raw_value=text,
                method="code_mapping",issues=[],
                block_ids=list(candidate.get("block_ids") or []),
                evidence=[deepcopy(item) for item in (candidate.get("evidence") or [])
                          if isinstance(item,dict)][:2],
                source=deepcopy(candidate.get("source")),
                derived_from={"field_key":"borrower","method":"signature_seal"},
                reason="业务口径：借款人取签章处的盖章主体「%s」。"%name)
    resolved=resolve(spec,[mapped])
    resolved["candidates"]=[item for item in (field.get("candidates") or [])
                            if not item.get("derived_from")]+[mapped]
    resolved["derived_from"]=mapped["derived_from"]
    resolved["issues"]=list(dict.fromkeys([*(resolved.get("issues") or []),BORROWER_FROM_SEAL]))
    _drop_issue(resolved,BORROWER_PENDING_SIGNATURE)
    if resolved.get("status")=="accepted":
        resolved["reason"]=mapped["reason"]
    field.clear()
    field.update(resolved)


def _tenor_clause(text):
    """只取"期限品种：X年"这一小段，别把后面的"另减年利率3%"当成第三个选项。"""
    index=text.find("期限品种")
    if index<0:
        index=text.find("LPR")
        if index<0:
            index=text.find("lpr")
    window=text[max(0,index):][:40]
    match=re.search(r"年(?:期)?",window)
    if match is None:
        # 没有"年"就没有期限品种信息（例如单独一句"另减年利率3%"）。
        return "" if index>=0 else text
    return window[:match.end()]


def _tenor_marks(text):
    """扫出期限品种里每个候选年数的标记状态：带框、明确勾选、被划掉。

    这张表把两个期限品种都印成方框（[1] / [5]），业务员用手写勾号（√）点在被选的
    那个框上。勾的上升笔画会盖掉框的右括号，OCR 就把它读成裸数字——「1[5]年」其实
    是勾了 1，「[1]5年」才是勾了 5。所以"带框"和"被勾"必须分开记，不能像删除线那样
    一律当成"没选"。
    """
    boxed,checked,cleared,appeared=set(),set(),set(),set()
    for match in re.finditer(r"(?<!\d)(\d{1,2})(?!\d)",text):
        value=int(match.group(1))
        if value not in _TENOR_VALUES:
            continue
        appeared.add(value)
        left=text[match.start()-1:match.start()]
        right=text[match.end():match.end()+1]
        before=text[max(0,match.start()-2):match.start()]
        after=text[match.end():match.end()+2]
        struck=any(ord(char) in _STRIKE_ORDS for char in left+after)
        if struck or any(char in _MARK_CLEAR for char in before+left):
            cleared.add(value)
        elif any(char in _MARK_SELECT for char in before+left+right):
            checked.add(value)
        elif left in _BOX_OPEN and right in _BOX_CLOSE:
            boxed.add(value)
    return boxed,checked,cleared,appeared


def _interest_rate_tenor(texts):
    """确定 LPR 后面的期限品种，并说明是靠什么定下来的。

    优先级：明确勾号 > 「同组一个带框一个裸」（裸的那个框被手写勾号压掉了）> 组内唯一值。
    这几种都成立不了就返回 None——按业务口径，期限品种没定下来宁可空着交人工。
    """
    boxed,checked,cleared,appeared=set(),set(),set(),set()
    for text in texts:
        one,two,three,four=_tenor_marks(_tenor_clause(text))
        boxed|=one
        checked|=two
        cleared|=three
        appeared|=four
    explicit=sorted(checked-cleared)
    if len(explicit)==1:
        return explicit[0],"checked"
    marked=sorted((boxed|checked)-cleared)
    bare=sorted(appeared-set(marked)-cleared)
    if len(marked)==1 and len(bare)==1:
        # 模板把两个选项都印了方框；只剩一个带框，说明另一个的方框被勾号笔画盖掉了，
        # 被盖掉的才是真正勾选的那一个。
        return bare[0],"mark_overwrote_box"
    if len(marked)==1 and not bare:
        return marked[0],"boxed"
    if not marked and len(appeared)==1:
        # 原文只写了一个年数（例如"LPR 5年期"），没有勾选歧义。
        return next(iter(appeared)),"sole_value"
    return None,None


def _interest_rate_spread(texts):
    """加减点：另减年利率3% → ("减","3")。"""
    pattern=re.compile(r"另?\s*([加减+\-＋－])\s*(?:年)?利率\s*(\d+(?:\.\d+)?)\s*[%％]")
    for text in texts:
        match=pattern.search(text)
        if match:
            operator="加" if match.group(1) in "+＋加" else "减"
            return operator,match.group(2).rstrip("0").rstrip(".") or match.group(2)
    return None,None


def _interest_rate_option(fields):
    """(g)项写的是"按以下第（X）项计算"，先确定选的是哪一项，并记下它落在哪几页。"""
    pages=set()
    for page,text,_candidate,_ocr in _iter_source_texts(fields):
        match=_OPTION_RE.search(text)
        if match:
            if isinstance(page,int) and page:
                pages.add(page)
            return match.group(1).lower(),sorted(pages)
    return None,[]


def _reformat_interest_rate(fields,specs):
    """贷款利率：按 (g)→(h) 收口成「[5]年期LPR 减年利率3%」。

    客户先写 i/ii/iii/iv，(g) 只说选了第几项，真正的条款要从 (g) 一路读到 (h)，
    而 (iii)(iv) 常常翻到下一页——所以不能只看 (g) 那一行。选了 LPR 就必须把
    [1]/[5] 期限品种定下来，定不下来宁可空着交人工，也不落一个猜的值。
    """
    spec=specs.get("interest_rate")
    field=next((item for item in fields if item.get("key")=="interest_rate"),None)
    if spec is None or field is None or field.get("value_origin")=="human":
        return
    current=field.get("value") or field.get("suggested_value") or field.get("effective_value")
    source_items=_iter_source_texts(fields)
    lpr_entries=[(page,text) for page,text,_candidate,_ocr in source_items
                 if "lpr" in compact(text) or "期限品种" in text]
    if not lpr_entries and "lpr" not in compact(current or ""):
        return
    option,option_pages=_interest_rate_option(fields)
    if option is not None and option!="iii":
        # 选的是固定利率或其它项，不套 LPR 口径。
        return
    if option is None and "lpr" not in compact(current or ""):
        return
    lpr_texts=[text for _page,text in lpr_entries]
    if isinstance(current,str) and current.strip():
        lpr_texts.append(current)
    # 勾选状态只认 OCR 直读：视觉模型的转写会把 1[5]年 补成 [1]/[5]年，正好把
    # "哪个方框被手写笔迹盖掉"这个唯一线索抹平。OCR 读不到再看模型给的写法。
    ocr_lpr_texts=[text for _page,text,_candidate,ocr in source_items
                   if ocr and ("lpr" in compact(text) or "期限品种" in text)]
    tenor,tenor_basis=_interest_rate_tenor(ocr_lpr_texts)
    if tenor is None:
        tenor,tenor_basis=_interest_rate_tenor(lpr_texts)
    # 加减点常单独占一行（"另减年利率3%"），本身不含 LPR 字样，所以退到全文找，
    # 但把利率条款附近的文本排在前面优先命中。
    all_texts=[text for _page,text,_candidate,_ocr in _iter_source_texts(fields)]
    operator,spread=_interest_rate_spread(lpr_texts+all_texts)
    if tenor is None:
        # 期限品种定不下来就不落表，原来的写法退成建议值留着。
        _add_issue(field,INTEREST_TENOR_UNDETERMINED)
        if field.get("value") not in (None,"",[]):
            field["suggested_value"]=field.get("value")
        field.update(value=None,effective_value=None,status="needs_review",
                     verification_status="needs_review",
                     reason="LPR 后面的期限品种（[1] / [5]）没能确定，按业务口径不落表，请人工确认。")
        return
    composed="[%d]年期LPR"%tenor
    if operator and spread:
        composed+=" %s年利率%s%%"%(operator,spread)
    pages=sorted({page for page,_text in lpr_entries if isinstance(page,int) and page}|set(option_pages))
    issues=list(field.get("issues") or [])
    if INTEREST_OPTION_RESOLVED not in issues:
        issues.append(INTEREST_OPTION_RESOLVED)
    if len(pages)>1 and INTEREST_SPANS_PAGES not in issues:
        issues.append(INTEREST_SPANS_PAGES)
    # 已经有确定写法了：这几条"没取到值 / 选不出来"的痕迹不再成立，
    # 但值和它是不是模型转写仍留着原来的提醒，不抹掉。
    settled_codes={"NO_VALUE","VISUAL_AMBIGUOUS",INTEREST_TENOR_UNDETERMINED}
    issues=[code for code in issues if code not in settled_codes]
    note="利率按第（%s）项计算，"%(option or "iii")
    if len(pages)>1:
        note+="跨第%s页读取，"%("、".join(str(page) for page in pages))
    note+="期限品种为 %d 年期 LPR"%tenor
    if tenor_basis=="mark_overwrote_box":
        note+="（手写勾号压在 %d 上、把方框笔画带掉，OCR 读成了裸数字，不是删除线）"%tenor
    note+=("，%s年利率%s%%。"%(operator,spread) if operator and spread else "。")
    field.update(value=composed,effective_value=composed,suggested_value=composed,
                 issues=issues,reason=note)
    # 值与状态必须一致：既然期限品种有明确依据定下来了，就不能再挂着"缺值"的状态。
    if field.get("status") in {None,"missing","needs_review"} and field.get("value_origin")!="human":
        field.update(status="accepted",verification_status="accepted")


def _offer_empty_option(fields,specs,keys):
    """原件没填的栏位给一个"空"候选（**值是 null，不是字符串"空"**）。

    业务口径（肖瑶 2026-10-29）：空就用 null 表示，不要造一个叫"空"的文本值——
    那会被下游当成真的填了内容。这条候选带 absence_option 标记，只说明"原件此处
    为空"，永远不参与取值竞争，也不会被预填成工作值。
    """
    for field in fields:
        if field.get("key") not in keys:
            continue
        if field.get("value") not in (None,"",[]) or field.get("effective_value") not in (None,"",[]):
            continue
        candidates=field.setdefault("candidates",[])
        if any(candidate.get("absence_option") for candidate in candidates):
            continue
        candidates.append(dict(candidate_id="absence:%s"%field["key"],key=field["key"],
            method="absence_option",value=EMPTY_OPTION_VALUE,normalized_value=EMPTY_OPTION_VALUE,
            raw_value=None,reason=EMPTY_OPTION_REASON,issues=["NOT_FOUND"],
            block_ids=[],evidence=[],absence_option=True))


# ---------------------------------------------------------------------------
# 授信函 / 贷款合同：多主体名单、授信段与组额度（肖瑶 2026-10-30）
#
# 这类文本是"序号 + 名称"的排比清单，而原件把一行折断得乱七八糟（CO.,LT|D、
# (QPS|S、同一份里出现两个 (5)）。业务要的是**按序号重新归纳**的清单，不是把 OCR
# 行原样搬过去：借款人统一成"(n) 英文名（原文简称）/ 中文法定名称"，授信段统一成
# "(n) 品种：金额"。
# ---------------------------------------------------------------------------
BORROWER_REGISTER_SUMMARY="BORROWER_REGISTER_SUMMARIZED"
BORROWER_REGISTER_ROWS="BORROWER_REGISTER_ROWS_SUMMARIZED"
BORROWER_NAME_TRUNCATED="BORROWER_NAME_TRUNCATED_IN_SOURCE"
FOL_FURNITURE=re.compile(r"^(?:INTERNAL|CONFIDENTIAL|RESTRICTED\b.*|\d{1,3})$",re.I)
FOL_ITEM=re.compile(r"^[（(]\s*(\d{1,2})\s*[）)]\s*(.*)$")
FOL_SUBITEM=re.compile(r"^[（(]\s*([a-hA-H])\s*[）)]\s*(.*)$")
FOL_MONEY=re.compile(r"(?:USD|CNY|RMB|HKD|EUR|JPY)\s*[\d,]+(?:\.\d+)?")
_CUT_CONTINUATION=re.compile(r"^(?:D\b|TD\b|LTD\b|\.|,)")
# 「授信品种」这格只放一个品种名。原件在四个品种并列时给的是
# "Combined uncommitted revolving facilities up to an aggregate Facility amount of USD60,000,000, comprising:"，
# 取到第一个限定语之前就是那句话里的总称；取不出总称就不替原件编名字。
FOL_FACILITY_HEADLINE=re.compile(
    r"^(?P<head>[^:：;；（(]{5,120}?facilit(?:y|ies))"
    r"(?:\s*,?\s*(?:up\s+to|in\s+an\s+aggregate|comprising|consisting\s+of|subject\s+to)\b|[:：;；])",re.I)
FACILITY_HEADLINE_SUMMARY="FACILITY_HEADLINE_SUMMARIZED"
FACILITY_HEADLINE_UNRESOLVED="FACILITY_HEADLINE_UNRESOLVED"


def _fol_lines(pages):
    """按页序把 OCR 块摊平成行，滤掉 INTERNAL / 页码这类页眉页脚。"""
    lines=[]
    for page in pages:
        for block in page.blocks:
            for raw in (block.text or "").splitlines():
                text=raw.strip()
                if not text or FOL_FURNITURE.match(text):
                    continue
                lines.append((page.number,text,block))
    return lines


def _fol_section(lines,start,stop):
    begin=next((index for index,item in enumerate(lines) if re.search(start,item[1])),None)
    if begin is None:
        return []
    end=next((index for index in range(begin+1,len(lines)) if re.search(stop,lines[index][1])),len(lines))
    section=list(lines[begin:end])
    # 有的排版把栏名和第一条挤在同一行：「Borrower: (1) ABCD-CHINA HOLDING CORP. (…)」，
    # 栏名本身不是一条，切掉后剩下的半行要接着当 (1) 用，否则会静悄悄少掉第一家。
    match=re.search(start,section[0][1])
    if match:
        rest=(section[0][1][:match.start()]+section[0][1][match.end():]).strip(" ：:")
        if rest:
            section[0]=(section[0][0],rest,section[0][2])
        else:
            section=section[1:]
    return section


def _glue(parts):
    """把被折行的同一句接回去：断在词中间就不补空格。"""
    joined=""
    for part in parts:
        part=re.sub(r"\s+"," ",part or "").strip()
        if not part:
            continue
        if not joined:
            joined=part
        elif part[0].islower() or _CUT_CONTINUATION.match(part) or joined.endswith("-"):
            joined+=part
        else:
            joined+=" "+part
    return joined


def _cjk_paren(text):
    """找内含汉字最多的括号段（同等时取最短的）。

    「（ABCD（苏州）汽车配件制造有限公司）」里外两层都含汉字，法定名称是最外那层；
    而折行会把「(QPS … (青岛…) … S)」连成一个跨行的大括号，那种情况要取里面那段。
    用"汉字最多、同分取最短"一条规则同时覆盖这两种写法。
    """
    found=None
    for match in re.finditer(r"[（(]",text):
        depth=0
        for index in range(match.start(),len(text)):
            char=text[index]
            if char in "（(":
                depth+=1
            elif char in "）)":
                depth-=1
                if depth==0:
                    inner=text[match.start()+1:index]
                    han=len(re.findall(r"[\u4e00-\u9fa5]",inner))
                    if han:
                        candidate=(match.start(),index+1,inner,han,index-match.start())
                        if (found is None or candidate[3]>found[3]
                                or (candidate[3]==found[3] and candidate[4]<found[4])):
                            found=candidate
                    break
    return found[:3] if found else None


def _clean_local_name(text):
    return re.sub(r"[\s　]+","",text).strip("，,。;；")


def _split_borrower_item(parts):
    """把一条借款人拆成 (英文名, 原文简称, 中文名)。"""
    text="\n".join(parts)
    cn=None
    found=_cjk_paren(text)
    if found:
        cn=_clean_local_name(found[2])
        text=text[:found[0]]+text[found[1]:]
    short=None
    # 简称一定在英文名末尾：「ABCD (SUZHOU) AUTOMOTIVE…」里的 (SUZHOU) 是地名，不是简称。
    match=re.search(r"\(([A-Za-z0-9&.,'\-\s]{2,40})\)\s*$",text.strip())
    if match:
        short=re.sub(r"[ \t]+"," ",match.group(1).replace("\n","")).strip()
        text=text[:match.start()]+text[match.end():]
    name=re.sub(r"\s+"," ",_glue(text.splitlines())).strip(" ,;:")
    return name,short,cn


def _fol_numbered_items(lines,pattern=None):
    """按"序号行"切块。原件序号本身可能写错（同一份里两个 (5)），只当分隔符用。"""
    pattern=pattern or FOL_ITEM
    items=[]
    current=None
    for page,text,block in lines:
        match=pattern.match(text)
        if match:
            if current:
                items.append(current)
            current=dict(printed=match.group(1),parts=[match.group(2)],
                         blocks=[block],pages=[page])
        elif current is not None:
            current["parts"].append(text)
            current["blocks"].append(block)
            current["pages"].append(page)
    if current:
        items.append(current)
    return items


def _truncated_suffix(name):
    """公司后缀被原件印断（`CO., LT` 少了 D）时，返回它本该是的后缀。

    第 14 条英文名原件印的是 `ABCD GUANGDONG AUTOMOTIVE STEEL CO., LT (ABCD` + `D. GDAS)`：
    LTD 的 D 被排版吞掉了（300dpi 截图逐字核过，不是 OCR 丢字）。补字等于替原件改主体
    名称，法律主体名称不能这么补；照印又会让人以为是我们解析漏字。所以照印 + 置待核实。
    """
    match=re.search(r"([A-Za-z]{2,7})\.?$",name or "")
    if not match:
        return None
    return {"LT":"LTD","COR":"CORP","LIMITE":"LIMITED"}.get(match.group(1).upper())


def _borrower_register_rows(items):
    """把借款人段切成行：英文名、原文简称、中文法定名称。"""
    rows=[]
    for item in items:
        name,short,local=_split_borrower_item(item["parts"])
        if not name and not local:
            continue
        row=dict(block_ids=[block.id for block in item["blocks"]],
                 raw_values={"name":_glue(item["parts"])},pages=list(item["pages"]))
        if name:
            row["name"]=name
            expected=_truncated_suffix(name)
            if expected:
                row["name_truncated"]=dict(printed=name,expected=expected)
        if short:
            row["short_name"]=short
        if local:
            row["name_local"]=local
        rows.append(row)
    return rows


def _render_borrower_register(rows):
    """按"序号 英文名（原文简称）/ 中文名"排版；另给一条"首个…等N家"的简写。"""
    lines=[]
    for index,row in enumerate(rows,1):
        label=row.get("name") or ""
        if row.get("short_name"):
            label+=("（%s）"%row["short_name"])
        local=row.get("name_local")
        if label and local:
            lines.append("(%d) %s / %s"%(index,label,local))
        else:
            lines.append("(%d) %s"%(index,label or local))
    if not lines:
        return [],None
    brief=("%s 等%d家"%(lines[0],len(lines))) if len(lines)>1 else lines[0]
    return lines,brief


def _render_facility_items(items):
    """授信段：(n) 品种：金额，下一级 (a)(b) 单独缩进罗列。"""
    lines=[]
    for index,item in enumerate(items,1):
        head_parts=[];subs=[]
        for part in _facility_parts(item):
            sub=FOL_SUBITEM.match(part)
            if sub:
                subs.append((sub.group(1).lower(),sub.group(2)))
            else:
                head_parts.append(part)
        head=_glue(head_parts)
        head=re.sub(r"\s*,?\s*which\s+consist\s+of\s*[:：]?\s*$","",head,flags=re.I)
        match=re.match(r"^(?P<name>[^:：]+?)\s*[:：]\s*(?P<rest>.*)$",head)
        if match:
            name=re.sub(r"\s+"," ",match.group("name")).strip(" ,;:.")
            lines.append("(%d) %s：%s"%(index,name,match.group("rest").strip(" ;。.,")))
        else:
            lines.append("(%d) %s"%(index,re.sub(r"\s+"," ",head)))
        for letter,text in subs:
            sub_match=re.match(r"^(?P<name>[^:：]+?)\s*[:：]\s*(?P<rest>.*)$",text)
            if sub_match:
                lines.append("    (%s) %s：%s"%(letter,sub_match.group("name").strip(),
                                                 sub_match.group("rest").strip(" ;。.,")))
            else:
                lines.append("    (%s) %s"%(letter,text))
    return lines


def _render_facility_total(lines):
    """正文里的总额度："…up to an aggregate Facility amount of USD60,000,000"。"""
    for _page,text,_block in lines:
        match=re.search(r"aggregate\s+Facility\s+amount\s+of\s+(%s)"%FOL_MONEY.pattern,text,re.I)
        if match:
            return match.group(1)
    return None


def _money_cell(text):
    """从一行里拆出 (金额, 币种)；金额按 money 归一，币种取大写前缀。"""
    money=FOL_MONEY.search(text or "")
    if not money:
        return None,None
    currency=re.match(r"[A-Z]+",money.group(0)).group(0)
    try:
        amount=normalize(money.group(0)[len(currency):].replace(",","").strip(" .,;"),"money")
    except (ValueError,TypeError):
        return None,currency
    return amount,currency


def _facility_name(text):
    match=re.match(r"^(?P<name>[^:：]+?)\s*[:：]\s*(?P<rest>.*)$",text)
    name=re.sub(r"\s+"," ",(match.group("name") if match else text)).strip(" ,;:.")
    return name,match.group("rest") if match else ""


def _facility_parts(item):
    """只取这一条品种自己的文字：已经读到金额之后出现的是正文说明，不算这一条。

    子项 (a)(b) 是独立的一行，照收，不能因为父项已经有金额就丢掉。
    """
    parts=[];seen=False
    for part in item["parts"]:
        if FOL_SUBITEM.match(part):
            parts.append(part)
            continue
        if seen:
            break
        parts.append(part)
        if FOL_MONEY.search(part):
            seen=True
    return parts


def _rows_from_facility_items(items):
    """把授信段整理成行：(1)~(4) 逐条，下一级 (a)(b) 用 2(a)/2(b) 这样的序号接着列。"""
    rows=[]
    for index,item in enumerate(items,1):
        head_parts=[];subs=[]
        for part in _facility_parts(item):
            sub=FOL_SUBITEM.match(part)
            if sub:
                subs.append((sub.group(1).lower(),sub.group(2)))
            else:
                head_parts.append(part)
        head=_glue(head_parts)
        name,_rest=_facility_name(head)
        amount,currency=_money_cell(head)
        row=dict(printed_no=str(index),name=name,
                 block_ids=[block.id for block in item["blocks"]],raw_values=dict(name=head))
        if amount:
            row["facility_amount"]=amount
        if currency:
            row["currency"]=currency
        rows.append(row)
        for letter,text in subs:
            sub_head=_glue([text])
            sub_name,_sub_rest=_facility_name(sub_head)
            sub_amount,sub_currency=_money_cell(sub_head)
            sub_row=dict(printed_no="%d(%s)"%(index,letter),name=sub_name,
                         block_ids=[block.id for block in item["blocks"]],raw_values=dict(name=sub_head))
            if sub_amount:
                sub_row["facility_amount"]=sub_amount
            if sub_currency:
                sub_row["currency"]=sub_currency
            rows.append(sub_row)
    return rows


def _row_cells(record):
    value=record.get("value")
    return dict(value) if isinstance(value,dict) else {}


def _row_record(cells,row):
    return dict(value=cells,status="accepted",issues=[],cells={},focus_page=None,
                block_ids=list((row or {}).get("block_ids") or []),
                raw_values=dict((row or {}).get("raw_values") or {}))


def _set_rows(field,records,reason,issue=None):
    field["row_results"]=records
    field["value"]=[deepcopy(record["value"]) for record in records]
    field["effective_value"]=field["value"]
    field["suggested_value"]=field["value"]
    field["status"]="accepted"
    field["verification_status"]="accepted"
    field["method"]="code_mapping"
    field["kind"]="json"
    field["reason"]=reason
    issues=[code for code in (field.get("issues") or []) if code not in {"STRUCTURE_NOT_FOUND"}]
    if issue and issue not in issues:
        issues.append(issue)
    field["issues"]=issues
    # 归纳只解决"这一栏怎么写"，不解除"文件本身缺页/不完整"这道闸门。
    if "DOCUMENT_INCOMPLETE" in issues:
        field["verification_status"]="needs_review"


def _apply_borrower_register(fields,specs,register,brief,rows,items):
    """借款人：把 14 家按"(n) 英文名（简称）/ 中文名"归纳后提供两个候选。

    业务口径（肖瑶 2026-10-30）：多主体时要从第一家写到第最后一家，不能把 OCR 的
    折行原样当值；同时给一条"首个…等N家"的简写，方便表格里看主体和家数。
    """
    spec=specs.get("borrower")
    field=next((item for item in fields if item.get("key")=="borrower"),None)
    if spec is None or field is None or field.get("value_origin")=="human" or not register:
        return
    full="\n".join(register)
    evidence=[]
    for item in items:
        for block,_page in zip(item["blocks"],item["pages"]):
            evidence.append(dict(block_id=block.id,page=_page,bbox=block.bbox,text=block.text,
                                 score=block.score,method=block.method))
    source=dict(page=items[0]["pages"][0],bbox=deepcopy(items[0]["blocks"][0].bbox))
    raw_value="\n".join(block.text for item in items for block in item["blocks"])
    summary=dict(candidate_id="borrower-register:all",key="borrower",value=full,normalized_value=full,
                 raw_value=raw_value,method="code_mapping",issues=[],evidence=evidence,
                 block_ids=[e["block_id"] for e in evidence],source=source,
                 derived_from={"field_key":"borrower","method":"borrower_register"},
                 reason="按 Borrower 段序号逐家归纳，共 %d 家。"%len(register))
    resolved=resolve(spec,[summary])
    alternative=dict(candidate_id="borrower-register:first",key="borrower",value=brief,normalized_value=brief,
                     raw_value=raw_value,method="code_mapping",issues=[],evidence=evidence[:2],
                     block_ids=[e["block_id"] for e in evidence][:2],source=source,alternative_option=True,
                     reason="备选写法：只列首个主体并注明家数。")
    # 模型原先读到的候选留着给人看，只把"归纳后的整册名单"排在第一位。
    resolved["candidates"]=[summary,alternative]+[item for item in (field.get("candidates") or [])
                                                  if not item.get("derived_from") and item.get("value")
                                                  and item.get("candidate_id") not in {"borrower-register:all",
                                                                                       "borrower-register:first"}]
    resolved["issues"]=list(dict.fromkeys([*(resolved.get("issues") or []),BORROWER_REGISTER_SUMMARY]))
    resolved["adoption_basis"]="borrower_register_summary"
    if resolved.get("status")=="accepted":
        resolved["reason"]="借款人共 %d 家，按序号归纳为「(n) 英文名（原文简称）/ 中文法定名称」。"%len(register)
    doubtful=[(index+1,row) for index,row in enumerate(rows) if row.get("name_truncated")]
    if doubtful:
        details="；".join("第 %d 家英文名原件印成「%s」（疑为「%s」）"%(
            index,row["name_truncated"]["printed"],row["name_truncated"]["expected"])
            for index,row in doubtful)
        # 名单照落（14 家都在），但有一家主体名称原件印断，整栏交人工确认。
        resolved["status"]="needs_review"
        resolved["verification_status"]="needs_review"
        resolved["reason"]="借款人共 %d 家，按序号归纳为「(n) 英文名（原文简称）/ 中文法定名称」；%s，未替原件补字，待核实。"%(
            len(register),details)
        if BORROWER_NAME_TRUNCATED not in resolved["issues"]:
            resolved["issues"]=[*resolved["issues"],BORROWER_NAME_TRUNCATED]
    field.clear()
    field.update(resolved)
    _apply_borrower_rows(fields,rows)


def _apply_borrower_rows(fields,rows):
    """法定借款人清单：同样按序号归纳成"英文名/原文简称/中文法定名称"三列。"""
    field=next((item for item in fields if item.get("key")=="borrowers"),None)
    if field is None or field.get("value_origin")=="human" or not rows:
        return
    keys=("name","short_name","name_local")
    existing=field.get("row_results") or []
    records=[]
    for index,row in enumerate(rows):
        cells={key:row[key] for key in keys if row.get(key)}
        if len(existing)==len(rows):
            # 条数对得上时只补空缺：模型看图读到的中文名可能比 OCR 更全。
            prior=_row_cells(existing[index])
            for key in keys:
                if not cells.get(key) and prior.get(key):
                    cells[key]=prior[key]
        record=_row_record(cells,row)
        if row.get("name_truncated"):
            # 英文名原件印断：这一行留着原文，但状态挂待核实，不静悄悄当没事。
            record["status"]="needs_review"
            record["issues"]=[BORROWER_NAME_TRUNCATED]
            record["reason"]="英文名原件印成「%s」，疑为「%s」，未补字，待核实。"%(
                row["name_truncated"]["printed"],row["name_truncated"]["expected"])
        records.append(record)
    _set_rows(field,records,"按 Borrower 段序号逐家归纳，共 %d 家。"%len(rows),
              BORROWER_REGISTER_ROWS)
    doubtful=[(index+1,row) for index,row in enumerate(rows) if row.get("name_truncated")]
    if doubtful:
        details="；".join("第 %d 家英文名原件印成「%s」（疑为「%s」）"%(
            index,row["name_truncated"]["printed"],row["name_truncated"]["expected"])
            for index,row in doubtful)
        field["status"]="needs_review"
        field["verification_status"]="needs_review"
        field["reason"]="按 Borrower 段序号归纳，共 %d 家；%s，未替原件补字，待核实。"%(len(rows),details)
        if BORROWER_NAME_TRUNCATED not in (field.get("issues") or []):
            field["issues"]=[*(field.get("issues") or []),BORROWER_NAME_TRUNCATED]


def _match_key(text):
    return re.sub(r"[^0-9a-z\u4e00-\u9fa5]","",(text or "").lower())


def _apply_tranche_rows(field,rows,note):
    """授信段明细：(n) 品种名称 + 额度 + 币种，模型逐段读到的用途/期限/利率挂到同一行。

    只搬条款、不搬金额——模型那几行的金额是分配表里的数，不是授信段本身的额度。
    """
    lookup={}
    prior=field.get("row_results") or []
    if not prior:
        # 模型有时把行直接落在 value 上（row_results 为空），同样当条款来源。
        prior=[dict(value=row) for row in (field.get("value") or []) if isinstance(row,dict)]
    for record in prior:
        cells=_row_cells(record)
        label=cells.get("name") or cells.get("facility") or cells.get("facility_name")
        key=_match_key(label)
        if key and key not in lookup:
            lookup[key]=cells
    def detail_for(name):
        key=_match_key(name)
        if key in lookup:
            return lookup[key]
        for candidate,cells in lookup.items():
            # 「Facility for Clean Import Loan (CIL)」和「Facility for Clean Import Loan」是同一段。
            if candidate.startswith(key) or key.startswith(candidate):
                return cells
        return {}
    records=[]
    for row in rows:
        detail=detail_for(row.get("name"))
        cells={key:row[key] for key in ("printed_no","name","facility_amount","currency") if row.get(key)}
        for key in ("purpose","term","interest","utilization_currency"):
            if detail.get(key):
                cells[key]=detail[key]
        records.append(_row_record(cells,row))
    _set_rows(field,records,note,"TRANCHE_LIST_SUMMARIZED")


def _apply_limit_rows(field,rows,note):
    """授信品种及组额度：只补缺、不重排。

    这个字段的口径是「保留正文与表格不一致的各行」——正文写四个品种各 USD60,000,000，
    分配表里 Draft Acceptance 只给 USD40,000,000，两处都要留着给人看；所以按品种名
    对位补金额，没对上的才追加，不整表覆盖。
    """
    records=[deepcopy(record) for record in (field.get("row_results") or [])]
    known={}
    for record in records:
        cells=_row_cells(record)
        # 换成同一个字典对象，补进去的金额直接落到记录上（_row_cells 给的是副本）。
        record["value"]=cells
        key=_match_key(cells.get("facility_name") or cells.get("name"))
        if key and key not in known:
            known[key]=cells
    def is_total(cells):
        label=(cells.get("facility_name") or cells.get("name") or "").lower()
        return "合计" in label or "aggregate" in label
    has_total=any(is_total(cells) for cells in known.values())
    for row in rows:
        key=_match_key(row.get("name"))
        cells=known.get(key)
        if cells is not None:
            if not cells.get("amount") and row.get("facility_amount"):
                cells["amount"]=row["facility_amount"]
            if not cells.get("currency") and row.get("currency"):
                cells["currency"]=row["currency"]
            continue
        if row.get("total") and has_total:
            continue
        appended={key:row[key] for key in ("facility_name","amount","currency") if row.get(key)}
        record=_row_record(appended,row)
        records.insert(0,record) if row.get("total") else records.append(record)
        has_total=has_total or bool(row.get("total"))
    if not records:
        return
    _set_rows(field,records,note,"FACILITY_LIMITS_SUMMARIZED")


def _apply_facility_sections(fields,specs,items,section):
    """授信段明细与授信品种及组额度：同样按序号归纳，不直接落 OCR 行。"""
    if not items:
        return
    rows=_rows_from_facility_items(items)
    rendered=_render_facility_items(items)
    total=_render_facility_total(section)
    note="按 Facility/Amount 段序号归纳：\n"+"\n".join((["合计授信额度：%s"%total] if total else [])+rendered)
    field=next((item for item in fields if item.get("key")=="tranches"),None)
    if field is not None and specs.get("tranches") is not None and field.get("value_origin")!="human":
        _apply_tranche_rows(field,rows,note)
    field=next((item for item in fields if item.get("key")=="facility_limits"),None)
    if field is not None and specs.get("facility_limits") is None and field.get("value_origin")!="human":
        limits=[dict(row,facility_name=row.get("name"),amount=row.get("facility_amount"))
                for row in rows if not re.search(r"[(（]",row.get("printed_no") or "")]
        if total:
            currency=re.match(r"[A-Z]+",total).group(0)
            limits.insert(0,dict(total=True,facility_name="合计授信额度",currency=currency,
                                 amount=total[len(currency):].replace(",",""),
                                 block_ids=[],raw_values=dict(facility_name=total)))
        _apply_limit_rows(field,limits,note)


def _facility_headline_of(text):
    """从"Combined uncommitted revolving Facilities comprising of the following up to"里取总称。"""
    match=FOL_FACILITY_HEADLINE.match(re.sub(r"\s+"," ",text or "").strip())
    return re.sub(r"\s+"," ",match.group("head")).strip(" ,;:：；") if match else ""


def _apply_facility_headline(fields,rows,headline_source=""):
    """授信品种：多个品种并列时这格只留原文的总称，品种明细不在这里重复。

    原件在这类段落前给的是一句定性的话——"Combined uncommitted revolving Facilities comprising
    of the following up to an aggregate Facility amount of USD60,000,000"。业务上「授信品种」
    是单值字段，四个品种各自的名称与额度在「授信段明细」「授信品种及组额度」里已经逐条落了；
    把整段塞进这一格只会三处重复，下游规则读到的也是一段话而不是品种名。

    取词顺序：原件这一段的首行 → 候选里的原文摘录 → 当前值。模型给的值有时直接从
    "an aggregate Facility amount of USD…" 起头，那种串里没有总称，只能靠前两个来源；
    都取不到就原样留着并置待核实，不替原件编名字。
    """
    field=next((item for item in fields if item.get("key")=="facility"),None)
    if field is None or field.get("value_origin")=="human":
        return
    mains=[row for row in rows if re.fullmatch(r"\d+",str(row.get("printed_no") or ""))]
    if len(mains)<2:
        return
    value=field.get("value")
    if not isinstance(value,str) or not value.strip():
        return
    text=re.sub(r"\s+"," ",value).strip()
    # 已经是总称（上次收口的结果，或原件本来就只给了一个名称）就不再动，保证幂等。
    if not FOL_ITEM.search(text) and not re.search(r"[;；]",text):
        return
    sources=[headline_source]
    sources.extend(candidate.get("value") for candidate in (field.get("candidates") or [])
                   if isinstance(candidate.get("value"),str))
    sources.append(text)
    headline=next((found for found in map(_facility_headline_of,sources) if found), "")
    issues=field.setdefault("issues",[])
    if not headline:
        if FACILITY_HEADLINE_UNRESOLVED not in issues:
            issues.append(FACILITY_HEADLINE_UNRESOLVED)
        field["status"]="needs_review"
        field["verification_status"]="needs_review"
        field["reason"]="本条授信函有 %d 个并列品种，但这一格里的总称读不出来，未替原件编名字；品种明细见「授信段明细」。"%len(mains)
        return
    # 整段原文留在 raw_value 里，改的只是这一格给人看的值。
    field["raw_value"]=field.get("raw_value") or text
    field["value"]=headline
    field["effective_value"]=headline
    field["suggested_value"]=headline
    field["reason"]="本条授信函有 %d 个并列品种，此处只落原文总称；各品种名称与额度见「授信段明细」与「授信品种及组额度」，不在这格重复。"%len(mains)
    if FACILITY_HEADLINE_SUMMARY not in issues:
        issues.append(FACILITY_HEADLINE_SUMMARY)


def _summarize_facility_letter(fields,specs,pages):
    lines=_fol_lines(pages)
    borrower_section=_fol_section(lines,r"^Borrower\s*[:：]",r"^Lender\s*[:：]")
    items=_fol_numbered_items(borrower_section)
    rows=_borrower_register_rows(items)
    register,brief=_render_borrower_register(rows)
    if register:
        _apply_borrower_register(fields,specs,register,brief,rows,items)
    facility_section=_fol_section(lines,r"^Facility\s*/\s*Amount",r"^Limit\s+Allocation")
    facility_items=_fol_numbered_items(facility_section)
    _apply_facility_sections(fields,specs,facility_items,facility_section)
    # 原件这一段的首行就是总称所在（"Facility/Amount: Combined uncommitted revolving Facilities …"）。
    _apply_facility_headline(fields,_rows_from_facility_items(facility_items),
                             facility_section[0][1] if facility_section else "")


def _apply_native_allocations(fields,path):
    """借款人授信分配：按版面坐标重读「Limit Allocation among Borrowers」表。

    OCR 把这张三列表压成了散列文本（`p8b0 POS-Tianjin`、`p8b1 USD5,000,000`，同一简称
    在不同纵向区段重复出现），从文本块顺序里分不清某个金额到底属于谁、属于哪个品种，
    模型只能整栏挂待核实。这张表的列在 x 上是分开的、借款人简称与它的金额在 y 上居中
    对齐，按坐标就能还原（见 fol_tables）。读不到表就原样不动。
    """
    field=next((item for item in fields if item.get("key")=="borrower_allocations"),None)
    if field is None or field.get("value_origin")=="human":
        return
    register=next((item for item in fields if item.get("key")=="borrowers"),None)
    aliases=[];full={}
    for record in (register or {}).get("row_results") or []:
        cells=_row_cells(record)
        short=cells.get("short_name") or cells.get("name")
        if not short:
            continue
        aliases.append(short)
        if cells.get("name") and cells["name"]!=short:
            full[_match_key(short)]=cells["name"]
    from .fol_tables import native_allocation_rows
    try:
        payload=native_allocation_rows(path,aliases)
    except Exception:
        return
    source_rows=payload.get("rows") or []
    if payload.get("status")!="detected" or len(source_rows)<3:
        return
    records=[]
    for row in source_rows:
        short=row.get("borrower_short") or ""
        name=full.get(_match_key(short))
        # 表里印的是简称，落表给业务看要带上全称，否则对不上借款人清单。
        cells=dict(facility_name=row.get("facility_name") or "",
                   borrower_name=("%s（%s）"%(name,short)) if name else short)
        if row.get("amount"):
            cells["amount"]=row["amount"]
        if row.get("currency"):
            cells["currency"]=row["currency"]
        record=_row_record(cells,None)
        if not row.get("amount"):
            record["status"]="needs_review"; record["issues"]=["ALLOCATION_AMOUNT_UNREADABLE"]
            record["reason"]="原表这一行的金额被 OCR 读坏（如 `USD]0,000,000`），未猜数字，待核实。"
        records.append(record)
    facilities=sorted({row["value"]["facility_name"] for row in records if row["value"].get("facility_name")})
    field["row_results"]=records
    field["value"]=[deepcopy(record["value"]) for record in records]
    field["effective_value"]=field["value"]
    field["suggested_value"]=field["value"]
    field["method"]="code_mapping"
    field["kind"]="json"
    field["reason"]="按版面坐标重读「Limit Allocation among Borrowers」表：%d 行，%d 个品种块（%s）。"%(
        len(records),len(facilities),"、".join(name[:28] for name in facilities[:4]))
    pending=any(record["status"]!="accepted" for record in records)
    field["status"]="needs_review" if pending else "accepted"
    field["verification_status"]=field["status"]
    field["issues"]=["ALLOCATION_TABLE_REBUILT"]+(["ALLOCATION_AMOUNT_UNREADABLE"] if pending else [])


def apply_derived_field_rules(document,pages=None):
    """把业务口径落到字段上（幂等：同一份回执反复调用结果不变）。

    - 金额大写：折合后与小写一致即采信（含 OCR 纠字，可提醒但不拦落表）
    - 付款日期：没取到时复用扣款日期的值（已有值不覆盖）
    - 指定栏位：原件没填就给一个值为 null 的"空"候选
    - 提款指令：借款人认签章主体、利率按 (g)→(h) 收口
    - 授信函/贷款合同：借款人名单、授信段与组额度按序号归纳

    ``pages`` 只有解析现场才拿得到（缓存命中时没有 OCR 块）；需要读原文的口径
    在没有 pages 时就跳过，值已经在首次解析时落好了，重复刷新不会把它改回去。
    """
    type_code=document.get("type_code")
    specs={spec["key"]:spec for spec in FIELDS.get(type_code,[])}
    fields=document.get("fields") or []
    if not fields or not specs:
        return document
    if "amount_in_words" in specs:
        _reconcile_amount_in_words(fields,specs)
    if type_code=="PAYMENT_INSTRUCTION":
        _map_payment_date_from_debit(fields,specs)
    if type_code=="DRAWDOWN_INSTRUCTION":
        _settle_borrower(fields,specs)
        _reformat_interest_rate(fields,specs)
    if type_code=="FACILITY_LETTER":
        if pages:
            _summarize_facility_letter(fields,specs,pages)
        # 「授信品种」这一格会被字段解算/仲裁反复重写成整段说明，每次刷新都按单值口径再过一遍
        # （这一步不依赖 pages，所以缓存命中和解算后的重跑也能收口）。
        tranche_field=next((field for field in fields if field.get("key")=="tranches"),None)
        _apply_facility_headline(fields,[dict(record.get("value") or {})
                                        for record in (tranche_field or {}).get("row_results") or []])
    keys=EMPTY_OPTION_KEYS.get(type_code,())
    if keys:
        _offer_empty_option(fields,specs,keys)
    return document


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
    return boxes


def _bind_evidence_locations(document, evidence_refs):
    """Keep text citations, but expose BBox only when it matches parsed evidence."""
    source_boxes=_source_evidence_boxes(document)
    bound=[]
    for ref in evidence_refs:
        item=deepcopy(ref)
        box=item.get('bbox')
        if box is not None and (type(item.get('page')) is not int or
                                not isinstance(box,list) or not _valid_bbox(box) or
                                (item['page'],tuple(box)) not in source_boxes):
            item['bbox']=None
        bound.append(item)
    return bound


def has_field_resolution(field):
    """A completed SDK diagnosis need not own the working candidate value."""
    return bool(field.get('ai_resolution') or
                (field.get('value_origin')=='ai' and field.get('ai_resolution_applied')))


def _prefill_unresolved_candidates(document, prior_fields=None):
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


def resolve_parse_fields(result, runner=None):
    """Resolve pending fixed fields through the shared SDK adapter, without DB writes.

    Inject runner for offline contract tests. The default lazily uses the shared
    assistant_business adapter; never falls back to direct model HTTP. Errors are
    isolated per document/item and preserve previous values/candidates.
    """
    from .contracts import validate_field_resolution
    from .rule_fields import rule_field_catalog
    from .source_context import field_source_context
    output=deepcopy(result or {})
    traces=deepcopy((output.get('field_resolution') or {}).get('model_trace') or []);errors=[]
    prior_fields={}
    for document in output.get('documents') or []:
        catalog=rule_field_catalog(document['type_code'])
        definitions={d['rule_field']:dict(d,key=d['rule_field']) for d in catalog}
        definitions.update({d['key']:deepcopy(d) for d in FIELDS.get(document['type_code'],[])})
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
        if document['type_code']=='FACILITY_LETTER':
            from .structured import STRUCTURED_FIELDS
            definitions.update({d['key']:{**d,'data_type':'rows'} for d in STRUCTURED_FIELDS})
            definitions['facility_terms']={'key':'facility_terms','data_type':'rows','label':'授信条款'}
        pending={}
        for field in document.get('fields') or []:
            key=field['key']
            if field.get('value_origin')=='human':continue
            if has_field_resolution(field):continue
            if (field.get('value') is not None and field.get('status')=='accepted' and
                    field.get('method')=='code_mapping' and field.get('adoption_basis')!='high_score_literal'):
                field.setdefault('value_origin','code' if field.get('method')=='code_mapping' else 'unknown')
                continue
            if key in definitions:pending[f"{document['doc_code']}:{key}"]=(field,definitions[key])
        if not pending:
            _project_document_fields(document)
            continue
        try:
            source_context=field_source_context(document['type_code'])
        except (OSError,ValueError,KeyError,TypeError) as exc:
            source_context={'references':[]}
            errors.append({'doc_code':document['doc_code'],'code':'FIELD_SOURCE_CONTEXT_UNAVAILABLE',
                           'exception_type':type(exc).__name__})
        payload={**{k:output[k] for k in ('task_id','task_version') if k in output},
                 'parse_run_id':output.get('parse_run_id'),
                 'source_scope':{'doc_code':document['doc_code'],'source_sha256':document.get('source_sha256')},
                 'field_source_context':source_context,
                 'field_evidence_instruction':'Read each item\'s complete field, candidates and evidence from documents[].fields with the same definition.key; use source_scope.doc_code to select the document. Evidence with method=vision_image is a model transcription of the submitted page image, not an OCR quote or independent verification. It may support a working value with an explanation/reminder; never fabricate a block ID, BBox, or human confirmation.',
                 'items':[{'id':identity,'definition':deepcopy(definition),'current_value':field.get('value'),
                           'gaps':deepcopy(field.get('issues') or [])}
                          for identity,(field,definition) in pending.items()],
                 'documents':[deepcopy(document)]}
        try:
            execute=runner
            if execute is None:
                from ..assistant_business import run_business_analysis
                execute=run_business_analysis
            response=execute('field_resolution',payload)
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
            _project_document_fields(document)
            continue
        ids=[item.get('id') for item in response['items'] if isinstance(item,dict)]
        if any(not isinstance(item,dict) or not isinstance(item.get('id'),str) or
               item['id'] not in pending for item in response['items']):
            errors.append({'doc_code':document['doc_code'],'code':'AI_FIELD_UNREQUESTED_ID'})
        for identity,(field,definition) in pending.items():
            if ids.count(identity)!=1:
                errors.append({'id':identity,'code':'AI_FIELD_MISSING_OR_DUPLICATE_ID'})
                continue
            item=next(item for item in response['items'] if isinstance(item,dict) and item.get('id')==identity)
            if item.get('error'):
                # Adapter errors can echo the previous AI-origin working value.
                # Such an echo is not a new successful resolution.
                errors.append({'id':identity,'code':'SDK_FIELD_RESOLUTION_ITEM_ERROR'})
                field['verification_status']='needs_review'
                issues=field.setdefault('issues',[])
                if 'SDK_FIELD_RESOLUTION_ITEM_ERROR' not in issues:
                    issues.append('SDK_FIELD_RESOLUTION_ITEM_ERROR')
                continue
            try:decision=validate_field_resolution(item,definition,document['doc_code'])
            except (ValueError,TypeError,OverflowError):
                errors.append({'id':identity,'code':'INVALID_AI_FIELD_DTO'})
                continue
            decision['evidence_refs']=_bind_evidence_locations(document,decision['evidence_refs'])
            if decision['value'] is None:
                prior_fields[identity]=deepcopy(field)
            field.update(value=decision['value'],effective_value=decision['value'],value_origin='ai',
                         verification_status=decision['verification_status'],confidence=decision['confidence'],
                         confidence_source='sdk_ai',reason=decision['reason'],reminder=deepcopy(decision['reminder']),
                         evidence_refs=deepcopy(decision['evidence_refs']),ai_resolution_applied=True,
                         selected_candidate_id=None,raw_value=None,
                         method='sdk_field_resolution',status='accepted' if decision['value'] is not None else 'needs_review')
            field['ai_resolution']=deepcopy(decision)
            if decision['value'] is not None:
                field['absence_kind']=None
            # Evidence can lack BBox; retain real page/text and never fabricate a box.
            located=next((ref for ref in decision['evidence_refs'] if _valid_bbox(ref.get('bbox')) and
                          type(ref.get('page')) is int and ref['page']>=1 and
                          (not document.get('page_count') or ref['page']<=document['page_count'])),None)
            field['source']={k:deepcopy(located[k]) for k in ('page','bbox')} if located else None
            field['location_status']='available' if located else 'unavailable'
            field['scope']={'pages':sorted({ref['page'] for ref in decision['evidence_refs']
                                           if type(ref.get('page')) is int and ref['page']>=1})}
        _project_document_fields(document)
    # Final pass: whatever AI could not confirm but still has a usable candidate is
    # prefilled as an unverified working value so review can continue downstream.
    for document in output.get('documents') or []:
        _prefill_unresolved_candidates(document,prior_fields)
    # AI 仲裁之后再过一遍业务口径：ARBITRATION 可能把付款日期等字段判回空值，
    # 复用的值必须最终落在字段上。
    for document in output.get('documents') or []:
        apply_derived_field_rules(document)
        _project_document_fields(document)
    output['field_resolution']={'model_trace':traces,'errors':errors}
    return output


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


class ParsingPipeline:
    def __init__(self,cfg:ParserSettings|None=None,ocr=None,semantic=None,progress=None,business_runner=None):
        self.cfg=cfg or get_settings()
        self.ocr=ocr or RoutedOcrProvider(self.cfg)
        self.semantic=semantic or OpenAICompatibleVisionProvider(self.cfg)
        self.progress=progress or (lambda **kwargs:None)
        self.business_runner=business_runner

    def close(self):
        for provider in (self.ocr,self.semantic):
            close=getattr(provider,"close",None)
            if close: close()

    def _retry_regions(self,pages,tcode,specs,candidates):
        regions={};attempts=[]
        for spec in specs:
            choices=bool(spec.get('choices'))
            if spec['data_type'] not in {'money','decimal','unit','date','account'} and not choices:continue
            active=[c for c in candidates[spec['key']] if not c.get('superseded')]
            if _settled(spec,active):continue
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
            bbox=[min(b[0] for b in boxes),min(b[1] for b in boxes),max(b[2] for b in boxes),max(b[3] for b in boxes)]
            prepared=upscale_page(page,self.cfg.max_pixels) if region.get('full_page_choices') else crop_page(page,bbox,self.cfg.max_pixels)
            if prepared is None:continue
            crop,box=prepared
            attempt=dict(page=number,bbox=[box[0]/page.width,box[1]/page.height,box[2]/page.width,box[3]/page.height],
                         keys=[s['key'] for s in region['specs']],status='started')
            if region.get('full_page_choices'):attempt['context']='full_page_choices'
            attempts.append(attempt)
            new_blocks=[]
            try:
                self.progress(stage='ocr_region',page=number,total_pages=len(pages))
                new_blocks=remap_blocks(self.ocr.analyze(crop),page,box,len(attempts))
                page.blocks.extend(new_blocks)
            except Exception as exc:
                code=str(exc) if isinstance(exc,ParseError) else 'REGIONAL_OCR_FAILED'
                attempt.update(ocr_error=code,code=code,exception_type=type(exc).__name__)
            try:
                self.progress(stage='vision_region',page=number,total_pages=len(pages))
                raw=self.semantic.extract([page],tcode,region['specs'],visual=True)
                for candidate in raw:
                    if not isinstance(candidate,dict):continue
                    spec=next((s for s in region['specs'] if s['key']==candidate.get('key')),None)
                    if spec is None:continue
                    c=validate_candidate(candidate,spec,[page],'vision')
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

    def parse_document(self,path:Path,filename:str,pdf_url:str|None=None,*,type_code=None):
        start=time.monotonic()
        pages=prepare(path,self.cfg)
        tcode=type_code or guess_type(filename)
        if tcode not in FIELDS:
            # Filename is a routing hint, never a default legal classification.
            return dict(doc_code="",type_code="UNKNOWN",type_label="未识别类型，请核实文件类别",source_filename=filename,
                pdf_file=pdf_url,fields=[],status="needs_review",issues=["UNKNOWN_DOCUMENT_TYPE"],page_count=len(pages),
                source_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),schema_version=SCHEMA_VERSION)
        numbered_invoice = tcode=='PROFORMA_INVOICE' and len(pages)>1
        candidates=defaultdict(list)
        errors=[]
        ocr_pages=[page for page in pages if page.needs_ocr]
        if ocr_pages:
            # 先报一页"开工"，之后的真实页码由 on_page 逐页推进。
            self.progress(stage="ocr",filename=filename,page=ocr_pages[0].number,total_pages=len(pages))
        if hasattr(self.ocr,"analyze_pages"):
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
        pending=list(_chunks(pages,self.cfg.max_vision_pages_per_call))
        while pending:
            chunk=pending.pop(0)
            self.progress(stage="mapping",filename=filename,page=chunk[0].number,total_pages=len(pages))
            try:
                raw=self.semantic.extract(chunk,tcode,specs,visual=False)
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
                if str(exc)=="SEMANTIC_OUTPUT_TRUNCATED" and len(chunk)>1:
                    # Hitting the output token budget loses every field on those pages, so split the
                    # chunk and retry; a single page that still truncates stays an explicit error.
                    middle=len(chunk)//2
                    pending[0:0]=[chunk[:middle],chunk[middle:]]
                    continue
                errors.append(dict(page=chunk[0].number,code=str(exc)))
            visual_pages.update(p.number for p in chunk if p.needs_ocr or p.errors)
        pending=list(_chunks([p for p in pages if p.number in visual_pages],self.cfg.max_vision_pages_per_call))
        while pending:
            chunk=pending.pop(0)
            self.progress(stage="vision",filename=filename,page=chunk[0].number,total_pages=len(pages))
            try:
                raw=self.semantic.extract(chunk,tcode,specs,visual=True)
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
                if str(exc)=="SEMANTIC_OUTPUT_TRUNCATED" and len(chunk)>1:
                    middle=len(chunk)//2
                    pending[0:0]=[chunk[:middle],chunk[middle:]]
                    continue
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
            structured,structure_attempts=extract_structures(pages,self.semantic,self.cfg,self.progress)
            terms,terms_attempts=extract_terms(pages,self.semantic,self.cfg,self.progress)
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
        # 业务口径收口：大写金额核对、付款日期复用扣款日期、空值候选。
        apply_derived_field_rules(dict(type_code=tcode,fields=fields),pages)
        if tcode=="FACILITY_LETTER":
            # 分配表只能靠版面坐标重读，得在借款人清单归好之后（简称是它的匹配键）。
            _apply_native_allocations(fields,path)
        unresolved=[f["key"] for f in fields if f["required"] and f["status"]!="accepted"]
        pending=[f["key"] for f in fields if f["status"] in {"conflict","needs_review"}]
        # Keep non-fatal capability diagnostics in the receipt for the UI; field
        # scoping above prevents them from erasing unrelated candidates.
        report_errors=errors
        return dict(doc_code="",type_code=tcode,type_label=TYPE_LABELS[tcode],source_filename=filename,
            pdf_file=pdf_url,fields=fields,status="needs_review" if unresolved or pending or report_errors else "ready",
            issues=report_errors,unresolved_required=unresolved,page_count=len(pages),
            source_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),schema_version=SCHEMA_VERSION,
            regional_attempts=regional_attempts,
            structure_attempts=structure_attempts,
            page_diagnostics=[page_quality(page) for page in pages],
            field_diagnostics=[field_quality(field,regional_attempts) for field in fields],
            **({'goods_table_scope':goods_scope} if goods_scope is not None else {}),
            seconds=round(time.monotonic()-start,3))

    def parse(self,uploads:list[dict],run_id=None):
        documents=[];type_seq=defaultdict(int)
        cache=ResultCache(self.cfg.result_cache_enabled,self.cfg.result_cache_dir or None)
        for item in uploads:
            digest=None
            # A file already parsed by the same OCR provider and vision model is reused as-is;
            # never re-upload it just to obtain the same result again.
            try:
                path=Path(item["path"])
                digest=file_digest(path)
                from .rule_fields import RULE_FIELD_SCHEMA_VERSION
                cache_version=context_version(self.cfg,SCHEMA_VERSION+":"+RULE_FIELD_SCHEMA_VERSION,
                    item.get("type_code") or guess_type(item["filename"]))
                record=cache.load(digest,self.cfg.ocr_provider,self.cfg.vision_model,cache_version)
                if record is not None:
                    doc=cache.reused(record,item["filename"],item.get("pdf_url"))
                    refresh_cached_decisions(doc)
                    _project_document_fields(doc)
                else:
                    doc=self.parse_document(path,item["filename"],item.get("pdf_url"),type_code=item.get("type_code"))
                    # A receipt that recorded a parse-level error is never cached: re-uploading the
                    # file must actually retry it, otherwise the error could never be cleared.
                    # Capability diagnostics are excluded: they are not retried by re-uploading.
                    blocking=[issue for issue in (doc.get("issues") or [])
                              if not (isinstance(issue,dict) and issue.get("code") in _NONFATAL_ERROR_CODES)]
                    if not blocking:
                        try: cache.store(digest,self.cfg.ocr_provider,self.cfg.vision_model,cache_version,doc,run_id)
                        except OSError: pass
            except Exception as exc:
                # A file-local failure is not a batch failure. Reuse the digest
                # already read; rereading a missing file here would abort again.
                selected=item.get('type_code') or guess_type(item['filename'])
                code=str(exc) if isinstance(exc,ParseError) else 'DOCUMENT_PARSE_FAILED'
                doc=dict(doc_code='',type_code=selected if selected in FIELDS else 'UNKNOWN',
                    type_label='文件解析未完成',source_filename=item['filename'],pdf_file=item.get('pdf_url'),
                    fields=[],status='needs_review',issues=[code],source_sha256=digest,
                    schema_version=SCHEMA_VERSION,page_count=0,page_diagnostics=[],
                    parse_error={'code':code,'exception_type':type(exc).__name__})
            type_seq[doc["type_code"]]+=1
            doc["doc_code"]=f"{doc['type_code']}-{type_seq[doc['type_code']]:02d}"
            if item.get('classification'):
                doc['classification']=dict(item['classification'])
            documents.append(doc)
        resolved=resolve_parse_fields({'documents':documents,'parse_run_id':run_id},runner=self.business_runner)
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
            schema_version=SCHEMA_VERSION,status="needs_review" if association_pending or any(d.get("status")!="ready" for d in documents) else "ready")
