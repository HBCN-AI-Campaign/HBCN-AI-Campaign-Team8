"""Refresh existing visual fields from immutable OCR provenance, never OCR anew."""
from copy import deepcopy
from dataclasses import replace
import hashlib
import inspect
import json

from .contracts import Block, Page, ParseError
from .config import get_settings
from .preprocess import render_selected_pages
from .providers import OpenAICompatibleVisionProvider, SYSTEM_PROMPT, RECORDS_PROMPT, RECORD_IMAGE_EVIDENCE_PROMPT
from .registry import FIELDS
from .structured import STRUCTURED_FIELDS, structure_spec, extract_structures
from .records import merge_records
from .regional import crop_page


def _digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,
        separators=(',',':'),allow_nan=False).encode()).hexdigest()


def receipt_blocks(receipt,key):
    """Read only registered source objects in the immutable import machine.

    AI answers, model page declarations, raw responses and image transcriptions
    never select pages. Returned blocks can be a subset, not full supplier OCR.
    """
    audit=(receipt.get('fields') or {}).get(key) or {}
    machine=audit.get('machine') or {}
    sources=[]
    for candidate in machine.get('candidates') or []:
        sources.extend(candidate.get('evidence') or [])
        sources.extend(candidate.get('ocr_sources') or [])
    for row in machine.get('row_results') or []:
        for cell in (row.get('cells') or {}).values():
            sources.extend(cell.get('sources') or [])
            sources.extend(cell.get('ocr_sources') or [])
    blocks={}
    for source in sources:
        if not isinstance(source,dict):continue
        if (source.get('method') not in {'textin_sdk','paddle_http','pdf_text'}
                or source.get('text_origin')=='model_transcription'
                or type(source.get('page')) is not int or source['page']<1
                or not isinstance(source.get('block_id'),str) or not source['block_id']
                or not isinstance(source.get('text'),str)):
            continue
        block={k:deepcopy(source.get(k)) for k in ('block_id','page','text','bbox','score','method')}
        identity=(block['page'],block['block_id'])
        if identity in blocks and blocks[identity]!=block:
            raise ParseError('VISUAL_SOURCE_BLOCK_CONFLICT')
        blocks[identity]=block
    return list(blocks.values())


def _context(number,page_count,limit):
    # Neighbours supply column/continuation context, never predicted answers.
    neighbours=[n for n in (number-1,number+1) if 1<=n<=page_count]
    if limit==2:neighbours.sort(key=lambda n:n<number)
    return sorted([number,*neighbours[:max(0,limit-1)]])


def _refresh_payment_sources(bound,document,definitions,selected,*,cfg,semantic,render):
    """Refresh one full-page PI read, then let the normal SDK choose working values."""
    from ..business_review.adapter import document_path
    from .cache import file_digest
    from .pipeline import validate_candidate, _visual_observations
    receipt=(bound.fields or {}).get('_parsing') or {}
    failures={};basis=None;blocks=[];owned=None
    def fail(code,**details):
        for field in selected:
            identity=f"{document['doc_code']}:{field['key']}"
            error=dict(id=identity,code=code,**details)
            failures[identity]=error
            field['selective_visual_attempt']=dict(status='failed',input_sha256=basis,
                issues=[error],ocr_sources=deepcopy(blocks))
        return failures
    try:
        path=document_path(bound.pdf_file)
        if path is None or file_digest(path)!=receipt.get('source_sha256'):
            return fail('SOURCE_BINDING_MISMATCH')
        if path.suffix.lower()!='.pdf':return fail('VISUAL_SOURCE_NOT_PDF')
        for field in selected:
            for block in receipt_blocks(receipt,field['key']):
                if block not in blocks:blocks.append(block)
        numbers=sorted({b['page'] for b in blocks})
        if not numbers:return fail('VISUAL_SOURCE_PAGES_UNAVAILABLE')
        page_count=document.get('page_count') or max(numbers)
        if type(page_count) is not int or page_count<max(numbers):
            return fail('VISUAL_SOURCE_PAGE_OUT_OF_RANGE')
        size=cfg.max_vision_pages_per_call
        chunks=[numbers[i:i+size] for i in range(0,len(numbers),size)]
        if len(chunks)>cfg.selective_visual_call_budget:
            return fail('VISUAL_SOURCE_CALL_BUDGET_EXCEEDED',pages=numbers)
        # Full current PI specs preserve labels, adjacent columns and observation targets.
        specs=FIELDS['PAYMENT_INSTRUCTION']
        basis=_digest(dict(source_sha256=receipt['source_sha256'],doc_code=document['doc_code'],
            type_code=document['type_code'],definitions={f['key']:definitions[f['key']] for f in selected},
            visual_spec=specs,prompts=[SYSTEM_PROMPT],
            provider_context=_digest(inspect.getsource(OpenAICompatibleVisionProvider._extract)),
            observation_targets=[s for s in FIELDS['PROFORMA_INVOICE'] if s['key'] in {'contract_no','invoice_no'}],
            blocks=blocks,focus_pages=numbers,
            render_scale=cfg.render_scale,max_pixels=cfg.max_pixels,
            max_vision_pages_per_call=size,call_budget=cfg.selective_visual_call_budget,
            model=cfg.vision_model,image_enabled=cfg.vision_image_enabled))
        if all((f.get('selective_visual') or {}).get('status')=='completed' and
               f['selective_visual'].get('input_sha256')==basis for f in selected):
            for field in selected:field.pop('selective_visual_attempt',None)
            return {}
        pages,issues=render(path,numbers,cfg)
        available={p.number:p for p in pages}
        if issues or set(numbers)-set(available):
            return fail('VISUAL_SOURCE_RENDER_FAILED',page_issues=issues,
                        missing_pages=sorted(set(numbers)-set(available)))
        for page in pages:
            page.blocks=[Block(b['block_id'],b['text'],deepcopy(b['bbox']),b['score'],b['method'])
                         for b in blocks if b['page']==page.number]
        provider=semantic
        if provider is None:owned=provider=OpenAICompatibleVisionProvider(cfg)
        generated={f['key']:[] for f in selected};observations=[];attempts=[]
        for chunk in chunks:
            views=[replace(available[n],blocks=[],inline_objects=[]) for n in chunk]
            result=provider.extract_with_observations(views,'PAYMENT_INSTRUCTION',specs)
            for raw in result['fields']:
                if not isinstance(raw,dict) or raw.get('key') not in generated:continue
                spec=next(s for s in specs if s['key']==raw['key'])
                candidate=validate_candidate(raw,spec,views,'vision')
                image=available.get(candidate.get('page',views[0].number if len(views)==1 else None))
                if image is not None:
                    candidate['pixel_evidence']=dict(page=image.number,
                        image_sha256=hashlib.sha256(image.image).hexdigest())
                candidate.update(ocr_sources=[deepcopy(b) for b in blocks if b['page'] in chunk],
                    ocr_sources_in_visual_request=False,verification='pixels_without_regional_ocr')
                generated[raw['key']].append(candidate)
            observations.extend(_visual_observations(result.get('observations'),views,receipt['source_sha256']))
            attempts.append(dict(page=chunk[0],context_pages=chunk,status='completed',
                regions=[dict(page=n,image_sha256=hashlib.sha256(available[n].image).hexdigest()) for n in chunk]))
        if not any(generated.values()):return fail('SELECTIVE_VISUAL_EMPTY',attempts=attempts)
        for field in selected:
            if not generated[field['key']]:
                identity=f"{document['doc_code']}:{field['key']}"
                error=dict(id=identity,code='SELECTIVE_VISUAL_EMPTY')
                failures[identity]=error
                field['selective_visual_attempt']=dict(status='failed',input_sha256=basis,
                    issues=[error],ocr_sources=deepcopy(blocks))
                continue
            candidates=deepcopy(field.get('candidates') or [])
            for candidate in generated[field['key']]:
                if candidate not in candidates:candidates.append(candidate)
            field['candidates']=candidates
            field['selective_visual']=dict(status='completed',input_sha256=basis,
                source_sha256=receipt['source_sha256'],focus_pages=numbers,attempts=deepcopy(attempts),
                images=[dict(page=p.number,image_sha256=hashlib.sha256(p.image).hexdigest()) for p in pages],
                ocr_sources=deepcopy(blocks),ocr_sources_in_visual_request=False,
                ocr_scope='immutable_receipt_referenced_blocks_only')
            field.pop('selective_visual_attempt',None)
        combined=deepcopy(document.get('visual_observations') or [])
        for observation in observations:
            if observation not in combined:combined.append(observation)
        if combined:document['visual_observations']=combined
    except Exception as exc:
        return fail('SELECTIVE_VISUAL_FAILED',exception_type=type(exc).__name__)
    finally:
        if owned is not None:owned.close()
    return failures


def refresh_visual_sources(bound,document,definitions,protected,*,cfg=None,semantic=None,render=None,
                           target_keys=None):
    """Append new visual sources before the shared SDK; persist reusable input basis.

    Injectable semantic/renderer are offline seams, not alternate product routes.
    Recoverable failures are source gaps, never permission gates for the SDK.
    """
    from ..business_review.adapter import document_path
    from .cache import file_digest
    from .pipeline import has_field_resolution, extract_pixel_candidates
    targets={'FACILITY_LETTER':{'borrowers'},'DRAWDOWN_INSTRUCTION':{'commitment','interest_rate'},
             'PAYMENT_INSTRUCTION':{'payment_account','amount_in_words','payee_bank_code'}}
    keys=targets.get(document.get('type_code'),set())-set(protected)
    if target_keys is not None:keys &= set(target_keys)
    selected=[]
    for field in document.get('fields') or []:
        if field['key'] not in keys or field.get('value_origin')=='human':continue
        # A successful explicit null is not an invitation to repeatedly read images.
        decision=field.get('ai_resolution') or {}
        if document.get('type_code')!='PAYMENT_INSTRUCTION' and has_field_resolution(field,definitions[field['key']],document) and 'value' in decision and decision['value'] is None:continue
        selected.append(field)
    if not selected:return {}
    cfg=cfg or get_settings(); render=render or render_selected_pages
    if document.get('type_code')=='PAYMENT_INSTRUCTION':
        return _refresh_payment_sources(bound,document,definitions,selected,cfg=cfg,semantic=semantic,render=render)
    receipt=(bound.fields or {}).get('_parsing') or {}
    failures={};owned=None
    for field in selected:
        key=field['key'];identity=f"{document['doc_code']}:{key}"
        blocks=[];basis=None
        def fail(code,**details):
            error=dict(id=identity,code=code,**details)
            failures[identity]=error
            # A failed attempt cannot erase or invalidate an earlier successful
            # source. Diagnostics are sent to SDK separately from source identity.
            field['selective_visual_attempt']=dict(status='failed',input_sha256=basis,
                issues=[error],ocr_sources=deepcopy(blocks))
        try:
            path=document_path(bound.pdf_file)
            if path is None or file_digest(path)!=receipt.get('source_sha256'):
                fail('SOURCE_BINDING_MISMATCH');continue
            if path.suffix.lower()!='.pdf':
                fail('VISUAL_SOURCE_NOT_PDF');continue
            blocks=receipt_blocks(receipt,key)
            anchors=sorted({b['page'] for b in blocks})
            if not anchors:
                fail('VISUAL_SOURCE_PAGES_UNAVAILABLE');continue
            page_count=document.get('page_count') or max(anchors)
            if type(page_count) is not int or page_count<max(anchors):
                fail('VISUAL_SOURCE_PAGE_OUT_OF_RANGE');continue
            budget=cfg.max_structure_calls if key=='borrowers' else cfg.selective_visual_call_budget
            contexts={n:_context(n,page_count,cfg.max_vision_pages_per_call) for n in anchors}
            if key=='borrowers':
                definition=next(d for d in STRUCTURED_FIELDS if d['key']==key)
                spec=structure_spec(definition,'STRUCTURE_SECTION_NOT_UNIQUE')
                prompts=[RECORDS_PROMPT,RECORD_IMAGE_EVIDENCE_PROMPT]
            else:
                spec=next(s for s in FIELDS[document['type_code']] if s['key']==key)
                prompts=[SYSTEM_PROMPT]
            selection_group=spec.get('visual_context')=='selection_group'
            if selection_group:
                # Read the whole source group together. Unlike a continuation,
                # an unrelated following page adds no option-group context.
                size=cfg.max_vision_pages_per_call
                contexts={anchors[i]:anchors[i:i+size] for i in range(0,len(anchors),size)}
            # Each context is one request; structure extraction calls once per focus page.
            calls=len(anchors) if key=='borrowers' else len(contexts)
            if calls>budget:
                fail('VISUAL_SOURCE_CALL_BUDGET_EXCEEDED',pages=anchors);continue
            numbers=sorted({n for values in contexts.values() for n in values})
            # Reconstruct genuine source blocks only. Image bytes arrive later.
            skeleton=[Page(n,1,1,b'',blocks=[Block(b['block_id'],b['text'],deepcopy(b['bbox']),
                b['score'],b['method']) for b in blocks if b['page']==n]) for n in numbers]
            basis=_digest(dict(source_sha256=receipt['source_sha256'],doc_code=document['doc_code'],
                type_code=document['type_code'],definition=definitions[key],visual_spec=spec,
                prompts=prompts,blocks=blocks,focus_pages=anchors,context_pages=contexts,
                render_scale=cfg.render_scale,max_pixels=cfg.max_pixels,
                max_vision_pages_per_call=cfg.max_vision_pages_per_call,call_budget=budget,
                model=cfg.vision_model,image_enabled=cfg.vision_image_enabled,
                **({'image_strategy':'full_width_source_group_v1'} if selection_group else {})))
            previous=field.get('selective_visual') or {}
            if previous.get('status')=='completed' and previous.get('input_sha256')==basis:
                field.pop('selective_visual_attempt',None)
                continue
            pages,issues=render(path,numbers,cfg)
            available={p.number:p for p in pages}
            missing=set(numbers)-set(available)
            if issues or missing:
                fail('VISUAL_SOURCE_RENDER_FAILED',page_issues=issues,missing_pages=sorted(missing));continue
            for page in pages:
                page.blocks=next(p.blocks for p in skeleton if p.number==page.number)
            provider=semantic
            if provider is None:
                if owned is None:owned=OpenAICompatibleVisionProvider(cfg)
                provider=owned
            if key=='borrowers':
                # Column ownership needs pixels rather than the old serialized
                # OCR order. Original blocks remain a separate source layer.
                views=[replace(p,blocks=[],inline_objects=[]) for p in pages]
                generated,attempts=extract_structures(views,provider,cfg,lambda **kwargs:None,
                    field_keys={key},focus_pages=set(anchors))
                failed=[a for a in attempts if a.get('status')!='completed']
                if failed or not attempts or generated[0]['unvisited_pages']:
                    fail('SELECTIVE_VISUAL_FAILED',attempts=attempts);continue
                rows=generated[0]['row_results']
                if not rows:
                    fail('SELECTIVE_VISUAL_EMPTY',attempts=attempts);continue
                # Keep both hypotheses; SDK owns column interpretation and selection.
                field['row_results']=merge_records(key,[*(field.get('row_results') or []),*rows])
            else:
                generated=[];attempts=[]
                regions={}
                if selection_group:
                    for number in anchors:
                        boxes=[b['bbox'] for b in blocks if b['page']==number and
                               isinstance(b.get('bbox'),list) and len(b['bbox'])==4]
                        if len(boxes)<2:continue
                        # Keep the full horizontal strip spanning ALL source
                        # blocks, including unselected options and handwriting.
                        prepared=crop_page(available[number],
                            [0,min(b[1] for b in boxes),1,max(b[3] for b in boxes)],cfg.max_pixels)
                        if prepared:regions[number]=prepared
                for number,context in contexts.items():
                    views=[regions[n][0] if n in regions else available[n] for n in context]
                    try:
                        found=extract_pixel_candidates(provider,views,document['type_code'],[spec],pages)
                        for candidate in found:
                            region=regions.get(candidate.get('page'))
                            if region:
                                image,box=region;original=available[image.number]
                                candidate['pixel_evidence']=dict(page=image.number,
                                    bbox=[box[0]/original.width,box[1]/original.height,
                                          box[2]/original.width,box[3]/original.height],
                                    image_sha256=hashlib.sha256(image.image).hexdigest(),
                                    page_image_sha256=hashlib.sha256(original.image).hexdigest())
                        generated.extend(found)
                        attempts.append(dict(page=number,context_pages=context,status='completed',
                            regions=[dict(page=n,box=list(regions[n][1]),
                                image_sha256=hashlib.sha256(regions[n][0].image).hexdigest())
                                for n in context if n in regions]))
                    except Exception as exc:
                        attempts.append(dict(page=number,status='failed',exception_type=type(exc).__name__))
                if any(a['status']=='failed' for a in attempts) or not generated:
                    fail('SELECTIVE_VISUAL_FAILED',attempts=attempts);continue
                candidates=deepcopy(field.get('candidates') or [])
                for candidate in generated:
                    if candidate not in candidates:candidates.append(candidate)
                field['candidates']=candidates
                # The model that actually saw the selection supplies its own
                # field decision; a text-only model need not re-judge pixels.
                field.pop('visual_field_resolution',None)
                if selection_group and len(generated)==1:
                    reading=generated[0]
                    if reading.get('verification_status') in {'verified','needs_review','missing','conflict','unreadable'}:
                        field['visual_field_resolution']=dict(
                            input_sha256=basis,source_sha256=receipt['source_sha256'],
                            model=cfg.vision_model,usage=deepcopy(getattr(provider,'last_usage',None)),
                            item=dict(id=identity,value=deepcopy(reading.get('value')),value_origin='ai',
                                verification_status=reading['verification_status'],confidence=reading.get('confidence'),
                                reason=reading.get('reason',''),reminder=reading.get('reminder',''),
                                evidence_refs=[dict(doc_code=document['doc_code'],page=e.get('page'),
                                    text=e.get('text',''),bbox=e.get('bbox')) for e in reading.get('evidence') or []]))
            field['selective_visual']=dict(status='completed',input_sha256=basis,
                source_sha256=receipt['source_sha256'],focus_pages=anchors,attempts=attempts,
                images=[dict(page=p.number,image_sha256=hashlib.sha256(p.image).hexdigest()) for p in pages],
                ocr_sources=deepcopy(blocks),ocr_sources_in_visual_request=False,
                ocr_scope='immutable_receipt_referenced_blocks_only')
            field.pop('selective_visual_attempt',None)
        except Exception as exc:
            fail('SELECTIVE_VISUAL_FAILED',exception_type=type(exc).__name__)
    if owned is not None:owned.close()
    return failures
