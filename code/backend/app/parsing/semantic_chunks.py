"""Plan FOL source sections and complete schedules without provider calls.

Callers explicitly choose separate ordinary and semantic page budgets. Original
page images, OCR blocks, field definitions and model responsibilities are kept.
Other document schemas continue to use their existing pipeline planning.
"""
from dataclasses import dataclass, field
from .structured import section_scope
from .terms import clause_scopes


@dataclass
class SemanticChunk:
    pages: list
    kind: str
    scope: str
    source_block_ids: list[str] = field(default_factory=list)
    context_complete: bool = True
    issues: list[str] = field(default_factory=list)


def semantic_chunks(pages, *, ordinary_page_limit, semantic_page_limit):
    """Return ordered chunks and an auditable planning receipt.

    Existing adapters identify source sections; no business values are inferred.
    Each source page appears in at least one chunk. A shared boundary page may
    appear twice, but intersecting sections are never transitively merged.
    Unknown/failed scopes leave their pages on the normal independent path.
    """
    if not 1 <= ordinary_page_limit <= semantic_page_limit <= 6:
        raise ValueError('Explicit ordinary/semantic page limits must satisfy 1 <= ordinary <= semantic <= 6')
    ordered=sorted(pages,key=lambda page:page.number)
    by_number={page.number:page for page in ordered}
    if len(by_number)!=len(ordered):raise ValueError('Source page numbers must be unique')
    positions={page.number:index for index,page in enumerate(ordered)}
    units=[];scope_issues=[]

    def record_issue(scope,code,error_type=None):
        item=dict(scope=scope,code=code)
        if error_type:item['error_type']=error_type
        scope_issues.append(item)

    def add_unit(kind,name,selected):
        selected=list(selected)
        if not selected:return
        if any(page.number not in by_number for page,_ in selected):
            record_issue(name,'SEMANTIC_SCOPE_UNKNOWN_PAGE');return
        indices=[positions[page.number] for page,_ in selected]
        # Keep genuine empty-OCR pages lying inside a known source span.
        context=ordered[min(indices):max(indices)+1]
        units.append(dict(kind=kind,name=name,pages=context,
                          block_ids=list(dict.fromkeys(block.id for _,block in selected))))

    for key in ('borrowers','facility_limits'):
        try:
            selected,gap=section_scope(ordered,key)
            if gap:
                record_issue(key,gap)
                continue
            add_unit('section',key,selected)
        except Exception as exc:
            # A section locator cannot prevent ordinary independent processing.
            record_issue(key,'SEMANTIC_SECTION_PLANNING_FAILED',type(exc).__name__)
    try:
        clauses,issues,_=clause_scopes(ordered)
        for code in issues:record_issue('facility_terms',code)
        schedules={}
        for clause in clauses:
            identity=tuple(block.id for _,block in clause.title)
            if not identity:
                record_issue('facility_terms','SEMANTIC_SCHEDULE_TITLE_MISSING');continue
            item=schedules.setdefault(identity,dict(name=clause.facility,selected=[]))
            item['selected'].extend(clause.blocks())
        for item in schedules.values():add_unit('schedule',item['name'],item['selected'])
    except Exception as exc:
        record_issue('facility_terms','SEMANTIC_CLAUSE_PLANNING_FAILED',type(exc).__name__)

    chunks=[];covered=set()
    for unit in units:
        context=unit['pages'];oversize=len(context)>semantic_page_limit
        offset=0
        while offset<len(context):
            part=context[offset:offset+semantic_page_limit]
            chunks.append(SemanticChunk(part,unit['kind'],unit['name'],unit['block_ids'],
                                        context_complete=not oversize,
                                        issues=['SEMANTIC_SCOPE_SPLIT_CONTEXT_INCOMPLETE'] if oversize else []))
            covered.update(page.number for page in part)
            if offset+semantic_page_limit>=len(context):break
            # At least one original adjacent page is retained at every cut.
            # With a one-page budget overlap is impossible, so progress safely.
            offset+=max(1,semantic_page_limit-1)
    ordinary=[page for page in ordered if page.number not in covered]
    streaks=[]
    for page in ordinary:
        if not streaks or page.number!=streaks[-1][-1].number+1:streaks.append([])
        streaks[-1].append(page)
    for streak in streaks:
        for offset in range(0,len(streak),ordinary_page_limit):
            chunks.append(SemanticChunk(streak[offset:offset+ordinary_page_limit],
                                        'ordinary','unscoped_original_pages'))
    chunks.sort(key=lambda chunk:(chunk.pages[0].number,chunk.pages[-1].number,chunk.kind))
    coverage={number:[] for number in by_number}
    for index,chunk in enumerate(chunks):
        for page in chunk.pages:coverage[page.number].append(index)
    receipt=dict(ordinary_page_limit=ordinary_page_limit,semantic_page_limit=semantic_page_limit,
                 source_pages=list(by_number),
                 missing_pages=[number for number,indices in coverage.items() if not indices],
                 duplicate_context_pages={str(number):indices for number,indices in coverage.items() if len(indices)>1},
                 scopes=[dict(kind=chunk.kind,scope=chunk.scope,pages=[page.number for page in chunk.pages],
                              context_complete=chunk.context_complete,issues=chunk.issues,
                              source_block_ids=chunk.source_block_ids) for chunk in chunks],
                 scope_issues=scope_issues)
    return chunks,receipt
