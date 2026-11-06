"""FOL schedule business adapter: complete literal clauses and scoped provenance.

This is a bounded adapter for registered FOL headings, not a layout framework or
an interpretation of loan terms. Uncertain scope/coverage remains reviewable.
"""
import re
from collections import Counter
from dataclasses import dataclass, replace

from .contracts import ParseError
from .request_dispatch import record_requests
from .normalization import compact
from .records import column_value, merge_records, row_schema, validate_record, valid_bbox, ocr_quote_text


HEADINGS=('Purpose','Utilization','Interest','Default Interest','Prepayment',
          'Disbursement of Loan Proceeds','Non-Business Day','Fees','Undertakings')
_HEADINGS={compact(s):s for s in HEADINGS}
KEY='facility_terms'
LABEL='逐授信附表条款'


@dataclass
class Clause:
    title: list
    heading: tuple
    body: list

    @property
    def facility(self):
        return column_value(' '.join(b.text for _,b in self.title),'facility_name')

    @property
    def name(self):
        return self.heading[1].text

    @property
    def focus(self):
        return self.heading[0].number

    def blocks(self):
        return [*self.title,self.heading,*self.body]


def clause_scopes(pages):
    """Conservative exact registered headings, preserving cross-page bodies."""
    ordered=[];margins=[]
    for page in sorted(pages,key=lambda p:p.number):
        for block in page.blocks:
            if block.method.endswith('_region'):continue
            if not isinstance(block.bbox,list) or len(block.bbox)!=4:
                ordered.append((page,block))
                continue
            center=(block.bbox[0]+block.bbox[2])/2
            if block.bbox[1]>=.82 and (compact(block.text)=='internal' or
                    (.35<=center<=.65 and re.fullmatch(r'\d{1,3}',block.text.strip()))):
                continue
            if block.bbox[1]>=.90:
                margins.append(dict(block_id=block.id,page=page.number,bbox=block.bbox,text=block.text))
                continue
            ordered.append((page,block))
    starts=[i for i,(_,b) in enumerate(ordered) if compact(b.text)=='scheduleoffacilities']
    issues=[];clauses=[]
    if not starts:return [],['TERMS_SCHEDULE_NOT_FOUND'],[]
    schedule_pages=set()
    for idx,start in enumerate(starts):
        next_start=starts[idx+1] if idx+1<len(starts) else None
        end=next((i for i in range(start+1,len(ordered)) if
            compact(ordered[i][1].text)=='scheduleoffacilities' or
            compact(ordered[i][1].text).startswith('generaltermsandconditionsforfacilities')),None)
        if end is None:
            issues.append('TERMS_SCHEDULE_END_NOT_FOUND');continue
        # A later schedule after a general-terms chapter is not silently linked.
        if next_start is not None and end!=next_start:
            issues.append('TERMS_SCHEDULE_ORDER_UNRESOLVED')
        section=ordered[start+1:end]
        schedule_pages.update(p.number for p,_ in ordered[start:end])
        headings=[i for i,(_,b) in enumerate(section) if compact(b.text) in _HEADINGS]
        if not headings or headings[0]==0:
            issues.append('TERMS_FACILITY_TITLE_NOT_FOUND');continue
        title=section[:headings[0]]
        if any(p.number!=title[0][0].number for p,_ in title) or len(title)>3:
            issues.append('TERMS_FACILITY_TITLE_UNRESOLVED');continue
        counts=Counter(compact(section[i][1].text) for i in headings)
        if max(counts.values())>1:issues.append('TERMS_DUPLICATE_CLAUSE_HEADING')
        for n,position in enumerate(headings):
            stop=headings[n+1] if n+1<len(headings) else len(section)
            body=section[position+1:stop]
            if not body:issues.append('TERMS_CLAUSE_BODY_NOT_FOUND')
            clauses.append(Clause(title,section[position],body))
    margins=[m for m in margins if m['page'] in schedule_pages]
    if margins:issues.append('TERMS_MARGIN_REVIEW_REQUIRED')
    return clauses,list(dict.fromkeys(issues)),margins


def literal_row(clause):
    """OCR candidate only; this function does not confer model verification."""
    groups={'facility_name':clause.title,'clause_heading':[clause.heading],'clause_text':clause.body}
    sources={key:dict(raw_value=' '.join(b.text for _,b in blocks),
                      block_ids=[b.id for _,b in blocks]) for key,blocks in groups.items()}
    return dict(facility_name=clause.facility,clause_heading=clause.name,
                clause_text=sources['clause_text']['raw_value'],cell_sources=sources)


def _validate(row,clause,pages):
    result=validate_record(row,KEY,pages)
    expected=literal_row(clause)
    for column in ('facility_name','clause_heading','clause_text'):
        cell=result['cells'].get(column,{})
        ids=[s['block_id'] for s in cell.get('sources',[])]
        want=expected['cell_sources'][column]
        # An in-block substring alone cannot establish the whole legal clause.
        if ids!=want['block_ids'] or compact(ocr_quote_text(cell.get('raw_value') or ''))!=compact(ocr_quote_text(want['raw_value'])):
            code='TERMS_CLAUSE_NOT_COMPLETE' if column=='clause_text' else 'TERMS_SCOPE_MISMATCH'
            result['issues'].append(code)
    if result['issues']:result['status']='needs_review'
    result['issues']=list(dict.fromkeys(result['issues']))
    result['focus_page']=clause.focus
    return result


def _focus_context(pages,clauses,focus):
    group=[c for c in clauses if c.focus==focus]
    allowed={b.id for c in group for _,b in c.blocks()}
    positions=[i for i,p in enumerate(pages) if any(b.id in allowed for b in p.blocks)]
    focus_position=next(i for i,p in enumerate(pages) if p.number==focus)
    # Keep the actual facility title and every body/continuation page. Other
    # earlier clauses between a remote title and this heading need not use
    # the image budget; OCR-empty pages within this body still do.
    context=[replace(p,blocks=[b for b in p.blocks if b.id in allowed])
             for i,p in enumerate(pages) if i in positions or focus_position<=i<=max(positions)]
    return group,context


def _focus_spec(group):
    spec=dict(key=KEY,label=LABEL,row_schema=row_schema(KEY),
        note='按expected_clauses逐项逐字转录完整条款，一项一行，不概括、不翻译、不遗漏任何限制或子项。'
        '正文包括下一页续文，但不包括其他条款。facility_name仅引用本附表标题。'
        '提供的块是正文范围，图片中范围外内容不要带入。'
        '若原图有删除、打叉、涂改、未识别条款标题或OCR与原图不符，complete=false，不能自行纠正或忽略。'
        '没有固定利率/期限不补造；罚息、费用、总协议引用保持原文。'
        '每列cell_sources列出有序全部块ID，raw_value为整列完整原文；正文不可仅引一个片段。',
        expected_clauses=[dict(facility_name=c.facility,clause_heading=c.name,
            body_block_ids=[b.id for _,b in c.body]) for c in group])
    return spec


def _initial_windows(pages,clauses,cfg,attempts,semantic,provider_factory,execute_requests,progress):
    focuses=sorted({c.focus for c in clauses})
    if execute_requests is None:
        for focus in focuses:yield focus,None
        return
    cursor=0
    while cursor<len(focuses):
        remaining=cfg.max_terms_calls-len(attempts)
        # Original priority is initial(A), possible retry(A), initial(B), ...
        # Reserve each prefetched initial's possible format retry. When only
        # one call remains, one initial is allowed and its retry remains blocked.
        limit=max(1,remaining//2)
        batch=[];jobs=[]
        while cursor<len(focuses):
            focus=focuses[cursor]
            group,context=_focus_context(pages,clauses,focus)
            eligible=(callable(getattr(semantic,'extract_records',None)) or provider_factory is not None) and remaining>0 and len(context)<=cfg.max_vision_pages_per_call
            if eligible and len(jobs)>=limit:break
            cursor+=1
            if eligible:
                batch.append((focus,len(jobs)))
                jobs.append(dict(context=context,spec=_focus_spec(group),focus=focus,
                            progress_event=dict(stage='terms',page=focus,total_pages=len(pages))))
            else:batch.append((focus,None))
        outcomes=record_requests(jobs,semantic,provider_factory,execute_requests,progress)
        # Caller consumes original attempts and retries before requesting a new
        # window, so remaining budget reflects actual usage, not reservations.
        for focus,index in batch:yield focus,None if index is None else outcomes[index]


def extract_terms(pages,semantic,cfg,progress,*,execute_requests=None,provider_factory=None):
    clauses,issues,margins=clause_scopes(pages)
    attempts=[];records=[];extract=getattr(semantic,'extract_records',None)
    scope_gaps={'TERMS_SCHEDULE_NOT_FOUND','TERMS_SCHEDULE_END_NOT_FOUND',
                'TERMS_SCHEDULE_ORDER_UNRESOLVED','TERMS_FACILITY_TITLE_NOT_FOUND',
                'TERMS_FACILITY_TITLE_UNRESOLVED','TERMS_CLAUSE_BODY_NOT_FOUND'}
    fallback_pages={p.number for p in pages} if not clauses or scope_gaps.intersection(issues) else set()
    fallback_pages.update(p.number for p in pages if not p.blocks)
    fallback_visited=[]
    if not (callable(extract) or provider_factory is not None):issues.append('TERMS_PROVIDER_NOT_AVAILABLE')
    for focus,prefetched in _initial_windows(pages,clauses,cfg,attempts,semantic,provider_factory,execute_requests,progress):
        group,context=_focus_context(pages,clauses,focus)
        failure=None;response=None
        if not (callable(extract) or provider_factory is not None):failure='TERMS_PROVIDER_NOT_AVAILABLE'
        elif len(attempts)>=cfg.max_terms_calls:failure='TERMS_CALL_BUDGET_EXCEEDED'
        elif len(context)>cfg.max_vision_pages_per_call:
            failure='TERMS_CONTEXT_PAGE_LIMIT'
            fallback_pages.update(p.number for p in context)
        else:
            spec=_focus_spec(group)
            for retry in range(2):
                if len(attempts)>=cfg.max_terms_calls:
                    failure='TERMS_CALL_BUDGET_EXCEEDED';response=None;break
                attempt=dict(key=KEY,focus_page=focus,context_pages=[p.number for p in context],status='started',format_retry=bool(retry))
                attempts.append(attempt)
                try:
                    if retry==0 and prefetched is not None:outcome=prefetched
                    else:
                        job=dict(context=context,spec=spec,focus=focus,
                                 progress_event=dict(stage='terms',page=focus,total_pages=len(pages)))
                        outcome=record_requests([job],semantic,provider_factory,execute_requests,progress)[0]
                    if outcome.cleanup_error:attempt['cleanup_error']=outcome.cleanup_error
                    response=outcome.unwrap()
                    if not isinstance(response,dict) or not isinstance(response.get('records'),list) or type(response.get('complete')) is not bool:
                        raise ParseError('RECORDS_INVALID_RESPONSE')
                    if len(response['records'])>200:raise ParseError('RECORDS_ROW_LIMIT')
                    attempt.update(status='completed',rows=len(response['records']),complete=response['complete'])
                    malformed=any(not isinstance(r,dict) or
                        not all(isinstance(r.get(k),str) for k in ('facility_name','clause_heading','clause_text')) or
                        not isinstance(r.get('cell_sources'),dict) for r in response['records'])
                    if malformed and response['complete']:
                        attempt.update(status='invalid_format',code='TERMS_INVALID_ROW_FORMAT')
                        response=None
                        if retry==0:
                            # A format-only retry cannot relax evidence or override
                            # a model's explicit visual incompleteness decision.
                            spec=dict(spec,format_repair='上一回答的字段形状错误。每行facility_name、clause_heading、clause_text必须是字符串，不能是对象。'
                                '另设cell_sources对象，其同名各列为{raw_value:完整原文字符串,block_ids:有序块ID数组}。'
                                '仍须检查原图；不得为了格式正确而宣称不清楚的条款完整。')
                            continue
                        failure='TERMS_INVALID_ROW_FORMAT'
                    elif not response['complete']:failure='TERMS_PAGE_INCOMPLETE'
                    break
                except ParseError as exc:
                    failure=str(exc);response=None;attempt.update(status='failed',code=failure);break
        if failure:
            issues.append(failure)
            if failure=='TERMS_PAGE_INCOMPLETE':fallback_pages.update(p.number for p in context)
        seen=set()
        for row in (response or {}).get('records',[]):
            if not isinstance(row,dict) or not all(isinstance(row.get(k),str) for k in ('facility_name','clause_heading','clause_text')):
                issues.append('TERMS_INVALID_ROW_FORMAT');continue
            match=next((c for c in group if compact(row.get('facility_name',''))==compact(c.facility) and
                        compact(row.get('clause_heading',''))==compact(c.name)),None)
            if match is None:
                issues.append('TERMS_UNEXPECTED_ROW')
                fallback_pages.update(p.number for p in context)
                result=validate_record(row,KEY,context)
                result.update(status='needs_review',focus_page=focus,candidate_method='vision_records')
                result['issues'].append('TERMS_SCOPE_UNVERIFIED')
                records.append(result);continue
            seen.add(id(match))
            result=_validate(row,match,context)
            if failure:
                result['issues'].append(failure);result['status']='needs_review'
            records.append(result)
        for clause in group:
            if id(clause) in seen:continue
            # Show the source candidate to the operator but never accept an
            # omitted/unverified clause through deterministic copying.
            result=validate_record(literal_row(clause),KEY,context)
            result.update(value=None,status='needs_review',focus_page=focus,candidate_method='ocr_scope')
            result['issues'].extend([failure or 'TERMS_CLAUSE_MISSING'])
            records.append(result)
    # An OCR chapter is an aid, not permission to read the image. Keep the exact
    # scoped path above; where scope is absent/too large, use the existing visual
    # records interface on bounded neighbouring pages without asserting that an
    # unlocated or split legal clause has been completely verified.
    for index,page in enumerate(pages if (callable(extract) or provider_factory is not None) else []):
        if page.number not in fallback_pages:continue
        if len(attempts)>=cfg.max_terms_calls:
            issues.append('TERMS_CALL_BUDGET_EXCEEDED');continue
        limit=cfg.max_vision_pages_per_call
        if limit==1:context=[page]
        elif limit==2:
            context=pages[index:index+2] if index+1<len(pages) else pages[max(0,index-1):index+1]
        else:context=pages[max(0,index-1):index+2]
        spec=dict(key=KEY,label=LABEL,row_schema=row_schema(KEY),scope='image_fallback',visual_fallback=True,
            note='OCR章节/范围不完整，请直接检查原图，识别实际授信附表和逐项条款。只返回条款标题开始于焦点页的条款；邻页用于查找品种标题及完整续文。'
            'facility_name、clause_heading、clause_text均逐字转录原文，不概括、不翻译，不将其他品种/通用协议正文混入。'
            '每列cell_sources给出raw_value、实际page和可引用的block_ids；无对应OCR时block_ids=[]，不得造块、坐标或品种名称。'
            '条款超出提供页面、主体不明、涂改或看不清时complete=false；不得补齐未看到的文字。')
        attempt=dict(key=KEY,focus_page=page.number,context_pages=[p.number for p in context],
                     status='started',scope='image_fallback',format_retry=False)
        attempts.append(attempt);fallback_visited.append(page.number)
        try:
            job=dict(context=context,spec=spec,focus=page.number,
                     progress_event=dict(stage='terms',page=page.number,total_pages=len(pages)))
            outcome=record_requests([job],semantic,provider_factory,execute_requests,progress)[0]
            if outcome.cleanup_error:attempt['cleanup_error']=outcome.cleanup_error
            response=outcome.unwrap()
            if not isinstance(response,dict) or not isinstance(response.get('records'),list) or type(response.get('complete')) is not bool:
                raise ParseError('RECORDS_INVALID_RESPONSE')
            if len(response['records'])>200:raise ParseError('RECORDS_ROW_LIMIT')
            if not response['complete']:issues.append('TERMS_PAGE_INCOMPLETE')
            ignored=0
            for row in response['records']:
                result=validate_record(row,KEY,context)
                anchors=result['cells'].get('clause_heading',{}).get('sources',[])
                if anchors and not any(s['page']==page.number for s in anchors):
                    ignored+=1;continue
                result.update(focus_page=page.number,status='needs_review',candidate_method='vision_records')
                result['issues'].append('TERMS_SCOPE_UNVERIFIED')
                if not response['complete']:result['issues'].append('TERMS_PAGE_INCOMPLETE')
                records.append(result)
            attempt.update(status='completed',rows=len(response['records']),complete=response['complete'],ignored_context_rows=ignored)
        except ParseError as exc:
            issues.append(str(exc));attempt.update(status='failed',code=str(exc))
    rows=merge_records(KEY,records)
    issues.extend(code for r in rows for code in r['issues'])
    if not rows:issues.append('TERMS_NOT_FOUND')
    accepted=bool(rows) and not issues
    source=None
    if clauses:
        p,b=clauses[0].title[0]
        if valid_bbox(b.bbox):source=dict(page=p.number,bbox=b.bbox)
    field=dict(key=KEY,label=LABEL,kind='json',data_type='rows',required=False,
        value=[r['value'] for r in rows] if accepted else None,status='accepted' if accepted else 'needs_review',
        confidence=.9 if accepted else 0.0,source=source,raw_value=None,method='vision_scoped_clauses',
        row_results=rows,issues=list(dict.fromkeys(issues)),candidates=[],choices=[],margin_blocks=margins,
        unvisited_pages=sorted(fallback_pages-set(fallback_visited)))
    return field,attempts
