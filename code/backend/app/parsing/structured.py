"""FOL-specific typed collections, bounded adjacent-page extraction and evidence.

This adapts the HSBC business schema, not a general document layout framework.
Unknown section boundaries remain an explicit extraction gap.
"""
import re
from dataclasses import replace

from .contracts import ParseError
from .records import row_schema,validate_record,merge_records,valid_bbox


STRUCTURED_FIELDS=[
    dict(key='borrowers',label='法定借款人清单',note='Borrower标题下的完整中英文法定名称及原文简称，非本次提款适用主体。'
         '有多家时从第一家依次写到最末一家（保留原件序号），每家填name/short_name/name_local；'
         '原文行会被 OCR 折成两三块、简称的括号会跨行（"(QPS"/"S)"），要把简称接回一个词再落表，不要原样抄折行。'),
    dict(key='facility_limits',label='授信品种及组额度',note='Facility/Amount正文及表格的总额度、品种及共享组额度，不含借款人分配金额；保留正文与表格不一致的各行。总额度可用原文aggregate Facility amount作为名称。'
         '正文"(1)~(4)"对应四个品种各一行，(a)(b)是(2)的子品种；正文写各品种USD60,000,000而分配表给的是USD40,000,000这种不一致，两处都要留着。'),
    dict(key='borrower_allocations',label='借款人授信分配',note='仅Allocation among Borrowers表格：facility_name/borrower_name/amount/currency。组名可含多个品种，不拆成可独立加总的额度。'),
]


def _span(pages,start,stop):
    ordered=[(page,block) for page in pages for block in page.blocks if not block.method.endswith('_region')]
    begins=[i for i,(_,b) in enumerate(ordered) if re.search(start,b.text,re.I)]
    if len(begins)!=1:return [],'STRUCTURE_SECTION_NOT_UNIQUE'
    begin=begins[0]
    end=next((i for i in range(begin+1,len(ordered)) if re.search(stop,ordered[i][1].text,re.I)),None)
    if end is None:return [],'STRUCTURE_SECTION_END_NOT_FOUND'
    return ordered[begin:end],None


def section_scope(pages,key):
    if key=='borrowers':return _span(pages,r'^\s*Borrower\s*:',r'^\s*Lender\s*:')
    return _span(pages,r'^\s*Facility\s*/\s*Amount\s*:',r'^\s*(?:Finance\s+Documents|Security)\s*:')


def section_pages(pages,key):
    selected,gap=section_scope(pages,key)
    return sorted({p.number for p,_ in selected}),gap


def extract_structures(pages,semantic,cfg,progress):
    fields=[];attempts=[]
    extract=getattr(semantic,'extract_records',None)
    plans=[]
    for definition in STRUCTURED_FIELDS:
        key=definition['key'];selected,gap=section_scope(pages,key)
        allowed={b.id for _,b in selected}
        if selected and not gap:
            selected_pages={p.number for p,_ in selected}
            positions=[i for i,p in enumerate(pages) if p.number in selected_pages]
            first,last=min(positions),max(positions)
            # OCR-empty pages inside a known section still contain real pixels.
            # Retain empty continuations up to the next page with a boundary or
            # text, while keeping out the lender/security blocks themselves.
            while last+1<len(pages) and not pages[last+1].blocks:last+=1
            scoped=[replace(p,blocks=[b for b in p.blocks if b.id in allowed]) for p in pages[first:last+1]]
        else:scoped=list(pages)
        numbers=[p.number for p in scoped]
        records=[];issues=[gap] if gap else []
        spec=dict(definition,row_schema=row_schema(key))
        if gap:
            spec['visual_fallback']=True
            spec['note']+=' OCR章节定位不完整，请直接检查原图识别本字段所属主体/表格。仅返回焦点页开始的行，邻页仅作续文上下文；不把贷款人、担保人或其他章节内容混入。没有可引用OCR时，每列cell_sources使用实际page、raw_value和空block_ids；不编造块或坐标。不清楚、跨页未完整时complete=false。'
        if not callable(extract):issues.append('STRUCTURE_PROVIDER_NOT_AVAILABLE')
        plans.append(dict(definition=definition,key=key,numbers=numbers,scoped=scoped,
                          gap=gap,spec=spec,records=records,issues=issues,visited=[]))
    # Share the existing total call budget across independent fields, rather than
    # letting a long unlocated borrower section consume every call before limits
    # and allocations have had a chance to run.
    for index in range(max((len(p['numbers']) for p in plans),default=0)):
        for plan in plans if callable(extract) else []:
            if index>=len(plan['numbers']):continue
            key=plan['key'];number=plan['numbers'][index];numbers=plan['numbers'];scoped=plan['scoped']
            records=plan['records'];issues=plan['issues'];spec=plan['spec']
            # Two pages retain carry-over group names and split legal names without
            # treating every chunk as a complete, competing value of the collection.
            if key=='borrowers':
                context=[p for p in scoped if p.number in {number,number+1}]
                # A continuation whose beginning was in the previous page needs it too.
                if number!=numbers[0]:context=[p for p in scoped if p.number in {number-1,number}]
            else:
                context=[p for p in scoped if p.number in ({number,number+1} if number==numbers[0] else {number-1,number})]
            if plan['gap']:
                context=scoped[max(0,index-1):index+2]
            if len(context)>cfg.max_vision_pages_per_call:
                if cfg.max_vision_pages_per_call==2:
                    context=scoped[index:index+2] if index+1<len(scoped) else scoped[max(0,index-1):index+1]
                else:context=[p for p in context if p.number==number]
                issues.append('STRUCTURE_CONTEXT_PAGE_LIMIT')
            if len(attempts)>=cfg.max_structure_calls:
                issues.append('STRUCTURE_CALL_BUDGET_EXCEEDED');continue
            plan['visited'].append(number)
            attempt=dict(key=key,focus_page=number,context_pages=[p.number for p in context],status='started',
                         scope='image_fallback' if plan['gap'] else 'ocr_section')
            attempts.append(attempt)
            try:
                progress(stage='structure',page=number,total_pages=len(pages))
                response=extract(context,spec,focus_page=number)
                if not isinstance(response,dict) or not isinstance(response.get('records'),list) or type(response.get('complete')) is not bool:
                    raise ParseError('RECORDS_INVALID_RESPONSE')
                if not response['complete']:issues.append('STRUCTURE_PAGE_INCOMPLETE')
                if len(response['records'])>200:raise ParseError('RECORDS_ROW_LIMIT')
                ignored=0
                for row in response['records']:
                    result=validate_record(row,key,context)
                    sources=[s for c in result['cells'].values() for s in c['sources']]
                    if sources and not any(s['page']==number for s in sources):
                        ignored+=1;continue
                    result['focus_page']=number
                    if plan['gap']:
                        result['issues'].append('STRUCTURE_SCOPE_UNVERIFIED');result['status']='needs_review'
                    if not response['complete']:
                        result['issues'].append('STRUCTURE_PAGE_INCOMPLETE');result['status']='needs_review'
                    records.append(result)
                attempt.update(status='completed',rows=len(response['records']),complete=response['complete'],ignored_context_rows=ignored)
            except ParseError as exc:
                issues.append(str(exc));attempt.update(status='failed',code=str(exc))
    for plan in plans:
        definition=plan['definition'];key=plan['key'];records=plan['records'];issues=plan['issues']
        rows=merge_records(key,records)
        issues.extend(i for r in rows for i in r['issues'])
        if not rows:issues.append('STRUCTURE_NOT_FOUND')
        accepted=bool(rows) and not issues
        # Locations come solely from registered blocks, one source per cell.
        sources=[s for r in rows for c in r['cells'].values() for s in c['sources']]
        located_sources=[s for s in sources if valid_bbox(s.get('bbox'))]
        source=None
        if located_sources and len(located_sources)==len(sources):
            first=located_sources[0];boxes=[s['bbox'] for s in located_sources if s['page']==first['page']]
            source=dict(page=first['page'],bbox=[min(b[0] for b in boxes),min(b[1] for b in boxes),max(b[2] for b in boxes),max(b[3] for b in boxes)])
        fields.append(dict(key=key,label=definition['label'],kind='json',data_type='rows',required=False,
            value=[r['value'] for r in rows] if accepted else None,status='accepted' if accepted else 'needs_review',
            confidence=.9 if accepted else 0.0,source=source,raw_value=None,
            method='vision_records',row_results=rows,issues=list(dict.fromkeys(issues)),
            candidates=[],choices=[],unvisited_pages=[n for n in plan['numbers'] if n not in plan['visited']]))
    return fields,attempts
