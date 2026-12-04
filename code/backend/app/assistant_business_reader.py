"""Read-only, task-bound assistant evidence with explicit object/character cursors."""
from __future__ import annotations

import datetime as dt
import json
import hashlib

from . import models
from sqlalchemy import text as sql_text

PAGE_SIZE = 10
CHAR_SIZE = 4000
SECTIONS = ('directory', 'task', 'documents', 'results', 'review_runs', 'review_events', 'document_text')


def _pg_rows(db, query, params):
    return list(db.execute(sql_text(query), params).mappings())


def _pg_chars(db, value_sql, from_sql, params, operation):
    """Slice at the database, including long strings nested in a JSON item."""
    key = operation['field_key']
    if key != '*':
        value_sql = f'({value_sql}) -> :character_key'
        params = {**params, 'character_key': key}
    offset = max(0, int(operation.get('offset', 0)))
    query = f"""WITH selected AS MATERIALIZED (SELECT {value_sql} AS value {from_sql})
                 SELECT length(v) AS total_chars, substring(v from :character_start for :character_size) AS chunk,
                 encoding FROM (SELECT CASE WHEN json_typeof(value)='string' THEN value #>> '{{}}'
                   ELSE value::text END AS v, CASE WHEN json_typeof(value)='string' THEN 'text' ELSE 'json' END AS encoding
                 FROM selected) encoded"""
    rows = _pg_rows(db, query, {**params, 'character_start': offset+1, 'character_size': CHAR_SIZE})
    if not rows or rows[0]['total_chars'] is None:
        raise ValueError('读取游标或字段不存在')
    row = rows[0]; total = row['total_chars']; end = min(total, offset+CHAR_SIZE)
    return {'text': row['chunk'] or '', 'encoding': row['encoding'], 'field_key': key,
            'offset': offset, 'end': end, 'total_chars': total,
            'next_offset': end if end < total else None}


def _pg_findings(db, run_id, start, total, selector):
    # Only 10 small items or small summaries cross the tunnel. A large item is
    # still available byte-for-byte through the explicit character cursor.
    rows = _pg_rows(db, """WITH selected AS MATERIALIZED (
       SELECT ordinal-1 AS item_index,value AS raw_value,value::jsonb AS value
       FROM business_review_runs, json_array_elements(findings) WITH ORDINALITY AS entry(value,ordinal)
       WHERE id=:run_id AND ordinal>:first_index AND ordinal<=:last_index+1)
       SELECT item_index, length(raw_value::text) AS total_chars,
       CASE WHEN length(raw_value::text)<=:character_size THEN raw_value::text END AS raw,
       value->>'finding_id' AS finding_id, value->>'rule_id' AS rule_id,
       CASE WHEN length(value->>'rule_name')<=1000 THEN value->>'rule_name' END AS rule_name,
       value->>'status' AS status, value->>'risk_level' AS risk_level,
       json_build_object('tier',value->'tier','automation_blocked',value->'automation_blocked',
         'hard_rule_difference',value->'hard_rule_difference','field_verification_only',value->'field_verification_only',
         'business_conflict',value->'business_conflict','completion_cause',CASE WHEN value::jsonb ? 'completion_cause'
         THEN value->'completion_cause' WHEN value->>'why' LIKE ANY(ARRAY['%未核验不得当作通过%','%缺少必需%','%字段或必需文件不完整%'])
         THEN to_jsonb('required_evidence_missing'::text) ELSE NULL END,
         'has_completion_cause',value ? 'completion_cause') AS completion_inputs,
       (value->'resolution') IS NOT NULL AND (value->'resolution')::text NOT IN ('null','{}') AS has_resolution,
       (value->'rule_revision') IS NOT NULL AND (value->'rule_revision')::text NOT IN ('null','{}') AS has_rule_revision,
       value->'requires_resolution' AS requires_resolution,
       value->'resolution_review_required' AS resolution_review_required,
       CASE WHEN length((value->'resolution')::text)<=1000 THEN value->'resolution' END AS resolution,
       CASE WHEN length(value->>'why')<=1000 THEN value->>'why' END AS why,
       CASE WHEN length(value->>'reason')<=1000 THEN value->>'reason' END AS reason
       FROM selected ORDER BY item_index""",
       {'run_id': run_id, 'first_index': start, 'last_index': min(start+PAGE_SIZE,total)-1,
        'character_size': CHAR_SIZE}) if start < total else []
    data=[]
    for row in rows:
        if row['raw'] is not None:
            data.append(_finding_projection(json.loads(row['raw'])))
        else:
            item={key: row[key] for key in ('finding_id','rule_id','rule_name','status','risk_level',
                  'requires_resolution','resolution_review_required','resolution','why','reason') if row[key] is not None}
            item.update({key:value for key,value in row['completion_inputs'].items() if value is not None})
            if item.pop('has_completion_cause',False):
                item['completion_cause']=row['completion_inputs']['completion_cause']
            if row['has_resolution'] and 'resolution' not in item:
                item['resolution']={'recorded':True,'note':'完整处置见原始记录续读'}
            item=_finding_projection(item)
            item['rule_version_status']='recorded' if row['has_rule_revision'] else 'not_recorded'
            item.update(total_chars=row['total_chars'],encoding='json',record_format='raw_saved_record',
                        continuation={**selector,'start':row['item_index'],'field_key':'*','offset':0},
                        note='摘要只显示可直接返回的小字段；完整原始结果与长说明按continuation续读。')
            data.append(item)
    return data


def _finding_projection(item):
    from .business_review.read_projection import display_reference_provenance
    from .business_review.completion_gate import blocking_reason, resolution_blocking_reason
    return {**display_reference_provenance(item),
            'rule_version_status':'recorded' if item.get('rule_revision') else 'not_recorded',
            'completion_blocked_reason':blocking_reason(item),
            'resolution_blocked_reason':resolution_blocking_reason(item)}


def _read_postgres(db, task, operation):
    """Production path: SQL object/character windows, without full ORM blobs."""
    from .business_review.read_digest import input_digest_for_display
    section=operation.get('section','task'); start=max(0,int(operation.get('start',0)))
    columns='id AS run_id,input_hash,status AS saved_status,created_at,json_array_length(findings) AS total_findings'
    latest_rows=_pg_rows(db,f'SELECT {columns} FROM business_review_runs WHERE task_id=:task_id ORDER BY id DESC LIMIT 1',{'task_id':task.id})
    latest=latest_rows[0] if latest_rows else None; selected=latest
    if operation.get('run_id') is not None:
        rows=_pg_rows(db,f'SELECT {columns} FROM business_review_runs WHERE task_id=:task_id AND id=:run_id',
                      {'task_id':task.id,'run_id':int(operation['run_id'])})
        if not rows:raise ValueError('当前任务不存在该审核批次')
        selected=rows[0]
    digest=input_digest_for_display(db,task) if selected is not None else None
    is_latest=bool(selected and latest and selected['run_id']==latest['run_id'])
    current=bool(is_latest and selected['input_hash']==digest)
    run_id=selected['run_id'] if selected else None
    meta={'task_code':task.task_code,'section':section,'run_id':run_id,'is_current':current,'is_latest':is_latest,
          'task_status':getattr(task.status,'value',task.status),
          'review_status':selected['saved_status'] if current else 'not_run' if selected is None else 'historical',
          'review_status_source':'persisted_run_status; not recomputed from a result page',
          'source':'当前业务任务' if current or selected is None else '历史审核批次（非当前结论）'}
    selector={key:operation[key] for key in ('section','doc_code','page','run_id') if key in operation}
    selector['section']=section
    if run_id is not None and section in ('results','review_runs'):selector['run_id']=run_id
    if section=='directory':
        counts=_pg_rows(db,"""SELECT (SELECT count(*) FROM documents WHERE task_id=:task_id) AS documents,
          (SELECT count(*) FROM business_review_runs WHERE task_id=:task_id) AS review_runs,
          (SELECT count(*) FROM business_review_events WHERE task_id=:task_id) AS review_events""",{'task_id':task.id})[0]
        return {**meta,'data':{'task':{'total':1},'documents':{'total':counts['documents'],'read':'doc_code + start 或 field_key'},
              'results':{'total':selected['total_findings'] if selected and (current or operation.get('run_id') is not None) else 0,
                         'read':'start分页，run_id指定历史；大项摘要+continuation返回完整原始记录'},
              'review_runs':{'total':counts['review_runs'],'read':'start分页；field_key=decision_model/advisories按字符读取完整批次记录'},
              'review_events':{'total':counts['review_events']},
              'document_text':{'read':'doc_code + 可选page + start；遵循coverage/notices'},
              'continuation':'follow next_start and next_offset to null'}}
    if section=='results':
        total=selected['total_findings'] if selected and (current or operation.get('run_id') is not None) else 0
        if operation.get('field_key') is not None:
            if start>=total:raise ValueError('读取游标超出范围')
            return {**meta,'record_format':'raw_saved_record',
                    'record_notice':'此字符游标为完整已保存原始结果；列表包含保守引文投影与派生处置原因，原始位置不等同已核实定位。',
                    **_pg_chars(db,'findings -> :item_index',
                    'FROM business_review_runs WHERE id=:run_id AND task_id=:task_id',
                    {'run_id':run_id,'task_id':task.id,'item_index':start},operation)}
        return {**meta,'total':total,'data':_pg_findings(db,run_id,start,total,selector),
                'next_start':start+PAGE_SIZE if start+PAGE_SIZE<total else None}
    if section=='review_runs':
        if operation.get('field_key') is not None:
            key=operation['field_key']
            expression='row_to_json(r)' if key=='*' else 'to_json(r.'+key+')' if key in (
                'decision_model','advisories','findings','input_hash','status','created_at','created_by','id','task_id') else None
            if expression is None:raise ValueError('审核批次不存在该字段')
            selected_run=run_id
            if operation.get('run_id') is None:
                rows=_pg_rows(db,'SELECT id FROM business_review_runs WHERE task_id=:task_id ORDER BY id OFFSET :start LIMIT 1',{'task_id':task.id,'start':start})
                if not rows:raise ValueError('读取游标超出范围')
                selected_run=rows[0]['id']
            header=_pg_rows(db,f'SELECT {columns} FROM business_review_runs WHERE id=:run_id AND task_id=:task_id',
                            {'run_id':selected_run,'task_id':task.id})[0]
            selected_latest=bool(latest and selected_run==latest['run_id'])
            selected_current=selected_latest and header['input_hash']==digest
            selected_meta={**meta,'run_id':selected_run,'is_latest':selected_latest,'is_current':selected_current,
                           'source':'当前业务任务' if selected_current else '历史审核批次（非当前结论）',
                           'review_status':header['saved_status'] if selected_current else 'historical'}
            return {**selected_meta,**_pg_chars(db,expression,
                'FROM business_review_runs r WHERE r.id=:run_id AND r.task_id=:task_id',
                {'run_id':selected_run,'task_id':task.id},{**operation,'field_key':'*'}),
                'field_key':operation['field_key']}
        total=_pg_rows(db,'SELECT count(*) AS n FROM business_review_runs WHERE task_id=:task_id',{'task_id':task.id})[0]['n']
        data=[]
        for row in _pg_rows(db,f'SELECT {columns},created_by FROM business_review_runs WHERE task_id=:task_id ORDER BY id OFFSET :start LIMIT :limit',{'task_id':task.id,'start':start,'limit':PAGE_SIZE}):
            item=dict(row);item['is_latest']=bool(latest and row['run_id']==latest['run_id'])
            item['is_current']=item['is_latest'] and row['input_hash']==digest
            item['decision_model']={'continuation':{'section':'review_runs','run_id':row['run_id'],'field_key':'decision_model','offset':0}}
            item['advisories']={'continuation':{'section':'review_runs','run_id':row['run_id'],'field_key':'advisories','offset':0}}
            data.append(item)
        return {**meta,'total':total,'data':data,'next_start':start+PAGE_SIZE if start+PAGE_SIZE<total else None}
    if section=='review_events':
        where='WHERE e.task_id=:task_id'+(' AND e.run_id=:run_id' if operation.get('run_id') is not None else '')
        params={'task_id':task.id,'run_id':run_id,'start':start,'limit':PAGE_SIZE}
        total=_pg_rows(db,f'SELECT count(*) AS n FROM business_review_events e {where}',params)[0]['n']
        if operation.get('field_key') is not None:
            from_sql=f'FROM (SELECT * FROM business_review_events e {where} ORDER BY e.id OFFSET :start LIMIT 1) e'
            return {**meta,**_pg_chars(db,'row_to_json(e)',from_sql,params,operation)}
        rows=_pg_rows(db,f'''SELECT id,run_id,finding_id,actor_id,action,created_at,length(value::text) AS total_chars,
            CASE WHEN length(value::text)<=:character_size THEN value::text END AS raw
            FROM (SELECT e.*,row_to_json(e) AS value FROM business_review_events e {where}
                  ORDER BY e.id OFFSET :start LIMIT :limit) selected''',{**params,'character_size':CHAR_SIZE})
        data=[json.loads(row['raw']) if row['raw'] is not None else
              {**{key:row[key] for key in ('id','run_id','finding_id','actor_id','action','created_at')},
               'total_chars':row['total_chars'],'encoding':'json',
               'continuation':{**selector,'start':index,'field_key':'*','offset':0}}
              for index,row in enumerate(rows,start)]
        return {**meta,'total':total,'data':data,'next_start':start+PAGE_SIZE if start+PAGE_SIZE<total else None}
    if section=='task':
        data={'task_code':task.task_code,'borrower':task.borrower,'currency':task.drawdown_currency,
              'amount':str(task.drawdown_amount),'status':getattr(task.status,'value',task.status),
              'business_review':{**dict(selected or {}),'is_current':current,
                 'note':'saved_status为整批已保存状态，不从当前一页结果重算；完整decision_model见review_runs按需读取'}}
        if operation.get('field_key') is not None:
            key=operation['field_key'];return {**meta,**_characters(data if key=='*' else data[key],operation)}
        return {**meta,'data':_window(data,selector)}
    return _pg_documents(db,task,operation,meta,selector)


def _pg_field_context():
    # Full selected-field audit remains addressable, while unrelated fields and
    # other documents never cross the connection. Kept as JSON for DB slicing.
    return """json_build_object('field_key',:field_key,'stored_value',d.fields->:field_key,
       'source',d.field_sources->:field_key,
       'import_audit',d.fields->'_parsing'->'fields'->:field_key,
       'current_audit',COALESCE(d.fields->'_parsing_current',d.fields->'_parsing')->'fields'->:field_key,
       'receipt',json_build_object('source_sha256',d.fields->'_parsing'->'source_sha256',
          'run_id',d.fields->'_parsing'->'run_id','schema_version',d.fields->'_parsing'->'schema_version'),
       'edits',COALESCE((SELECT json_agg(e) FROM json_array_elements(COALESCE(d.fields->'_field_edits','[]'::json)) e
          WHERE e->>'field_key'=:field_key),'[]'::json),
       'verifications',COALESCE((SELECT json_agg(json_build_object('id',v.id,'field_key',v.field_key,'status',lower(v.status::text),
          'binding',d.fields->'_field_verification_bindings'->v.id::text))
          FROM field_verifications v WHERE v.doc_id=d.id AND v.field_key=:field_key),'[]'::json))"""


def _pg_project_field(row, context):
    from types import SimpleNamespace
    key=context['field_key']; receipt=context['receipt'] or {}
    fields={key:context['stored_value'],'_parsing':{**receipt,'fields':{key:context['import_audit'] or {}}},
            '_parsing_current':{'fields':{key:context['current_audit'] or {}}},
            '_field_edits':context['edits'],
            '_field_verification_bindings':{str(v['id']):v['binding'] for v in context['verifications'] if v['binding'] is not None}}
    doc=SimpleNamespace(id=row['id'],doc_code=row['doc_code'],type_code=row['type_code'],pdf_file=row['pdf_file'],
                        fields=fields,field_sources={key:context['source']},
                        field_verifications=[SimpleNamespace(**{k:v for k,v in item.items() if k!='binding'})
                                             for item in context['verifications']])
    projected=_document(doc)
    return {'field_key':key,'value':projected['fields'][key],
            'field_decision':projected['field_decisions'].get(key),'source':context['source']}


def _pg_field_preview_sql():
    # Candidates, raw model transcripts and table processing traces are not
    # consumed by field_decisions. Keep all of its inputs (including selected
    # nulls, human bindings, reminders and evidence_refs); the full audit is
    # separately addressable through the exact context character cursor.
    expression='value::jsonb'
    excluded="ARRAY['candidates','row_results','raw_response','raw','messages','tool_results','analysis','trace']"
    for audit in ('import_audit','current_audit'):
        path="'{"+audit+",machine}'"
        expression=f"CASE WHEN jsonb_typeof(value::jsonb #> {path})='object' THEN jsonb_set(({expression}),{path},(value::jsonb #> {path}) - {excluded}) ELSE ({expression}) END"
    return expression


def _pg_documents(db, task, operation, meta, selector):
    section=operation['section'];start=max(0,int(operation.get('start',0)));code=operation.get('doc_code')
    names="""ARRAY(SELECT key FROM (SELECT json_object_keys(COALESCE(fields,'{}'::json)) AS key UNION
        SELECT json_object_keys(COALESCE(COALESCE(fields->'_parsing_current',fields->'_parsing')->'fields','{}'::json)) AS key)
        keys ORDER BY key)"""
    if not code:
        if section=='document_text':raise ValueError('document_text 需要 doc_code')
        total=_pg_rows(db,'SELECT count(*) AS n FROM documents WHERE task_id=:task_id',{'task_id':task.id})[0]['n']
        data=_pg_rows(db,f"""SELECT id::text AS document_id,doc_code,type_code,pdf_file,
            {names} AS field_names
            FROM documents WHERE task_id=:task_id ORDER BY id OFFSET :start LIMIT :limit""",
            {'task_id':task.id,'start':start,'limit':PAGE_SIZE})
        return {**meta,'total':total,'data':[dict(row) for row in data],
                'next_start':start+PAGE_SIZE if start+PAGE_SIZE<total else None}
    rows=_pg_rows(db,f"""SELECT id,doc_code,type_code,pdf_file,
        {names} AS field_names
        FROM documents WHERE task_id=:task_id AND doc_code=:doc_code ORDER BY id LIMIT 1""",
        {'task_id':task.id,'doc_code':code})
    if not rows:raise ValueError('当前任务不存在该单据')
    row=rows[0];params={'doc_id':row['id'],'task_id':task.id}
    meta={**meta,'doc_code':code,'document_id':str(row['id']),'pdf_file':row['pdf_file'],
          'document_source':'current_task_document',
          'document_notice':'当前任务单据；run_id不选择历史原件，替换记录见review_events'}
    if section=='document_text':
        page=int(operation['page']) if operation.get('page') is not None else None
        return _pg_document_text(db,task,row,operation,meta,selector,page)
    keys=row['field_names'];key=operation.get('field_key')
    if key=='*':
        if start>=len(keys):raise ValueError('字段游标超出范围')
        key=keys[start]
    if key is not None:
        if key not in keys:raise ValueError('当前单据不存在该字段')
        expression="json_build_object('field_key',:field_key,'value',d.fields->:field_key)" if key.startswith('_') else _pg_field_context()
        return {**meta,'record_format':'stored_field_context',
                'record_notice':'完整已存字段及当前/导入审核/人工核实来源；stored_value为存储值，工作值以列表field_decision或当前审核与人工绑定为准。',
                **_pg_chars(db,expression,'FROM documents d WHERE d.id=:doc_id AND d.task_id=:task_id',
                    {**params,'field_key':key},{**operation,'field_key':'*'}),
                'field_key':operation['field_key']}
    fields={};decisions={};sources={}
    for index,key in enumerate(keys[start:start+PAGE_SIZE],start):
        expression="json_build_object('field_key',:field_key,'value',d.fields->:field_key)" if key.startswith('_') else _pg_field_context()
        preview='value' if key.startswith('_') else _pg_field_preview_sql()
        result=_pg_rows(db,f"""WITH selected AS MATERIALIZED (SELECT {expression} AS value FROM documents d
            WHERE d.id=:doc_id AND d.task_id=:task_id), previewed AS MATERIALIZED (
            SELECT value,{preview} AS preview FROM selected) SELECT length(value::text) AS total_chars,
            CASE WHEN length(value::text)<=:limit THEN value::text END AS raw,
            CASE WHEN length(preview::text)<=:limit THEN preview::text END AS preview FROM previewed""",
            {**params,'field_key':key,'limit':CHAR_SIZE})[0]
        continuation={**selector,'start':index,'field_key':'*','offset':0}
        if result['raw'] is not None or result['preview'] is not None:
            context=json.loads(result['raw'] or result['preview'])
            if key.startswith('_'):
                fields[key]=context['value'];continue
            projected=_pg_project_field(row,context)
            fields[key]=projected['value'];decisions[key]=projected['field_decision'];sources[key]=projected['source']
            if result['raw'] is None:
                decisions[key]={**decisions[key],'full_audit_continuation':continuation}
        else:
            descriptor={'field_key':key,'total_chars':result['total_chars'],'encoding':'json',
                        'record_format':'stored_field_context','continuation':continuation,
                        'note':'较长字段及完整来源按字符续读；未将存储值冒充已核实工作值。'}
            fields[key]=descriptor;decisions[key]=descriptor;sources[key]=descriptor
    return {**meta,'total':len(keys),'fields':fields,'field_decisions':decisions,'field_sources':sources,
            'next_start':start+PAGE_SIZE if start+PAGE_SIZE<len(keys) else None}


def _pg_document_text(db,task,row,operation,meta,selector,page):
    """Read only the authorized original's stored OCR pages, never a parse blob."""
    from types import SimpleNamespace
    params={'doc_id':row['id'],'task_id':task.id,'page':page}
    receipt=_pg_rows(db,"""SELECT json_build_object('source_sha256',fields->'_parsing'->'source_sha256',
        'run_id',fields->'_parsing'->'run_id','schema_version',fields->'_parsing'->'schema_version') AS receipt
        FROM documents WHERE id=:doc_id AND task_id=:task_id""",params)[0]['receipt']
    # Restrict legacy quotes to the same registered source paths as receipt_blocks.
    paths=['$._parsing.fields.*.machine.candidates[*].evidence[*]',
           '$._parsing.fields.*.machine.candidates[*].ocr_sources[*]',
           '$._parsing.fields.*.machine.row_results[*].cells.*.sources[*]',
           '$._parsing.fields.*.machine.row_results[*].cells.*.ocr_sources[*]']
    found=_pg_rows(db,"""WITH selected AS MATERIALIZED (SELECT fields::jsonb AS fields FROM documents
        WHERE id=:doc_id AND task_id=:task_id)
        SELECT source FROM selected,unnest(CAST(:paths AS text[])) AS path,
          LATERAL jsonb_path_query(fields,CAST(path AS jsonpath)) AS source
        WHERE source->>'method' IN ('textin_sdk','paddle_http','pdf_text')
          AND COALESCE(source->>'text_origin','')!='model_transcription'
          AND (:page IS NULL OR source->>'page'=CAST(:page AS text))""",{**params,'paths':paths})
    blocks=[item['source'] for item in found]
    receipt={**receipt,'fields':{'_stored_sources':{'machine':{'candidates':[{'evidence':blocks}]}}}}
    document={**dict(row),'fields':{'_parsing':receipt}}
    execution=None
    if receipt.get('run_id'):
        stored=_pg_rows(db,"""SELECT e.owner_id,e.stage,json_build_object('documents',COALESCE(json_agg(
            json_build_object('source_sha256',item->'source_sha256',
                'source_text_pages',(SELECT json_agg(p) FROM json_array_elements(COALESCE(item->'source_text_pages','[]'::json)) p
                    WHERE :page IS NULL OR p->>'page'=CAST(:page AS text)),
                'ocr_text_pages',(SELECT json_agg(p) FROM json_array_elements(COALESCE(item->'ocr_text_pages','[]'::json)) p
                    WHERE :page IS NULL OR p->>'page'=CAST(:page AS text)))),'[]'::json)) AS result
            FROM execution_requests e, LATERAL json_array_elements(e.result->'documents') item
            WHERE e.id=:run_id AND e.owner_id=:owner_id AND e.stage='parse'
              AND item->>'source_sha256'=:digest GROUP BY e.owner_id,e.stage""",
            {**params,'run_id':receipt['run_id'],'owner_id':task.submitted_by,'digest':receipt.get('source_sha256')})
        if stored:execution=SimpleNamespace(**dict(stored[0]))
    data,notices,coverage,page_count,missing=_document_text(db,task,document,page,execution=execution,execution_loaded=True)
    meta={**meta,'notices':notices,'coverage':coverage,'page_count':page_count,'missing_pages':missing}
    return _document_text_response(meta, data, operation, selector)


def _json(value):
    return json.dumps(value, ensure_ascii=False, default=lambda item:
                      item.isoformat() if isinstance(item, (dt.datetime, dt.date)) else str(item))


def _window(value, selector):
    """Large values become explicit whole-object continuations, never ellipses."""
    text = _json(value)
    if len(text) <= CHAR_SIZE:
        return value
    identity = {key: value[key] for key in ('finding_id', 'rule_id', 'doc_code', 'page', 'id', 'source')
                if isinstance(value, dict) and key in value}
    return {**identity, 'total_chars': len(text), 'encoding': 'json',
            'continuation': {**selector, 'field_key': '*', 'offset': 0}}


def _characters(value, operation):
    plain = isinstance(value, str)
    text = value if plain else _json(value)
    offset = max(0, int(operation.get('offset', 0)))
    end = min(len(text), offset + CHAR_SIZE)
    return {'text': text[offset:end], 'encoding': 'text' if plain else 'json',
            'field_key': operation['field_key'], 'offset': offset, 'end': end,
            'total_chars': len(text), 'next_offset': end if end < len(text) else None}



def _document_text_response(meta, rows, operation, selector):
    """Expose exact text excerpts; ranges are Unicode offsets within a source chunk."""
    start = max(0, int(operation.get('start', 0)))
    sources = []

    def excerpt(row, offset=0, end=None):
        text = row.get('text', '')
        end = len(text) if end is None else min(end, len(text))
        value = text[offset:end]
        source_range = {'unit': 'unicode_codepoint', 'basis': 'source_chunk',
                        'chunk_id': row['id'], 'start': offset, 'end': end,
                        'total_chars': len(text), 'excerpt': True}
        source = {**row, 'text': value, 'document_id': meta['document_id'],
                  'source_range': source_range,
                  'text_sha256': hashlib.sha256(value.encode('utf-8')).hexdigest()}
        if value.strip() and row.get('source_sha256'):
            sources.append(source)
        return source

    key = operation.get('field_key')
    if key is not None:
        if start >= len(rows):
            raise ValueError('读取游标超出范围')
        row = rows[start]
        if key == 'text':
            result = _characters(row['text'], operation)
            source = excerpt(row, result['offset'], result['end'])
            return {**meta, **result, 'source_range': source['source_range'],
                    '_workspace_sources': sources}
        result = _characters(row if key == '*' else row[key], operation)
        # A partial JSON object is not a source text fragment. The caller may
        # instead read field_key=text at this same row's exact text offset.
        if key == '*' and result['offset'] == 0 and result['next_offset'] is None:
            excerpt(row)
        return {**meta, **result, '_workspace_sources': sources,
                'text_continuation': {**selector, 'start': start, 'field_key': 'text', 'offset': 0}}
    data = []
    for index, row in enumerate(rows[start:start + PAGE_SIZE], start):
        source = excerpt(row, 0, CHAR_SIZE)
        item = {**row, 'text': source['text'], 'source_range': source['source_range']}
        if len(row['text']) > CHAR_SIZE:
            item['continuation'] = {**selector, 'start': index, 'field_key': 'text', 'offset': CHAR_SIZE}
        data.append(item)
    return {**meta, 'total': len(rows), 'data': data, '_workspace_sources': sources,
            'next_start': start + PAGE_SIZE if start + PAGE_SIZE < len(rows) else None}


def _document(doc):
    from .business_review.verifications import field_decisions
    decisions = field_decisions(doc)
    fields = dict(doc.fields or {})
    fields.update({key: item['working_value'] for key, item in decisions.items()})
    return {'document_id': str(doc.id), 'doc_code': doc.doc_code,
            'type_code': getattr(doc.type_code, 'value', doc.type_code),
            'pdf_file': doc.pdf_file, 'fields': fields,
            'field_sources': doc.field_sources or {}, 'field_decisions': decisions}


def _document_text(db, task, document, page, *, execution=None, execution_loaded=False):
    from .assistant_consultation import _original_pages, _page_chunks
    from .business_review.adapter import document_path
    from .parsing.cache import ResultCache, file_digest

    path = document_path(document.get('pdf_file'))
    initial_digest = file_digest(path) if path is not None else None
    rows, notices = _original_pages(document, page, None)
    # Only source text explicitly stored for this original, never model output.
    receipt = (document['fields'].get('_parsing') or {})
    page_count = None
    if path is not None and path.suffix.lower() == '.pdf':
        try:
            import pdfplumber
            with pdfplumber.open(path) as pdf:
                page_count = len(pdf.pages)
        except Exception:
            pass
    if not execution_loaded:
        execution = db.get(models.ExecutionRequest, receipt.get('run_id')) if receipt.get('run_id') else None
    cached = {}
    original_bound = (path is not None and receipt.get('source_sha256') and
                      file_digest(path) == receipt['source_sha256'])
    if (original_bound and execution is not None and
            execution.stage == 'parse' and execution.owner_id == task.submitted_by):
        for item in (execution.result or {}).get('documents') or []:
            if item.get('source_sha256') != receipt['source_sha256']:
                continue
            sources = [(source, False) for source in item.get('source_text_pages') or []]
            sources += [(source, True) for source in item.get('ocr_text_pages') or []]
            for source, full_page in sources:
                number = source.get('page')
                if (type(number) is not int or number < 1 or (page is not None and number != page)
                        or (page_count is not None and number > page_count)
                        or source.get('method') not in {None, 'pdf_text', 'textin_sdk', 'paddle_http', 'stored_ocr', 'native_text'}
                        or source.get('text_origin') == 'model_transcription'
                        or not isinstance(source.get('text'), str) or not source['text'].strip()):
                    continue
                cached[number] = {**source, 'full_page': full_page and not source.get('issues')}
            break
    if original_bound:
        from .parsing.config import get_settings
        archive = ResultCache(root_dir=get_settings().result_cache_dir or None).load_original_text(receipt['source_sha256'])
        if archive and (page_count is None or archive.get('page_count') == page_count):
            for source in archive['pages']:
                number=source.get('page')
                if (type(number) is not int or number < 1 or (page is not None and number != page)
                        or (page_count is not None and number > page_count)
                        or source.get('method') not in {'textin_sdk','paddle_http','stored_ocr','native_text','pdf_text'}
                        or source.get('text_origin') == 'model_transcription'
                        or not isinstance(source.get('text'), str) or not source['text'].strip()
                        or source.get('issues') or (cached.get(number) or {}).get('full_page')):
                    continue
                cached[number]={**source,'full_page':True,'archived_ocr':True,
                                'source_cache_sha256':archive.get('source_cache_sha256')}
    # Native PDF text remains preferred; complete stored OCR replaces partial
    # field-linked quotes on a scanned page, including text unrelated to fields.
    native_pages = {row['page'] for row in rows if '原件文字层' in row['source']}
    rows = [row for row in rows if row['page'] not in cached or row['page'] in native_pages]
    for number, source in sorted(cached.items()):
        if number in native_pages:
            continue
        for index, chunk in enumerate(_page_chunks(source['text'])):
            rows.append({'type': 'document', 'id': f"{document['doc_code']}:page:{number}:{index}",
                         'doc_code': document['doc_code'], 'pdf_file': document['pdf_file'],
                         'page': number, 'source': f"{document['doc_code']} · 第 {number} 页 · " +
                         ('已有完整OCR缓存（原始OCR）' if source.get('archived_ocr') else
                          '已存整页文字识别' if source['full_page'] else '已有文字识别引文（可能仅覆盖部分页面内容）'),
                         'source_sha256':receipt['source_sha256'],
                         'source_cache_sha256':source.get('source_cache_sha256'),
                         'text': chunk})
    # Native text and cached OCR are both bound to the current original bytes.
    digest = file_digest(path) if path is not None else None
    if digest != initial_digest:
        raise ValueError('原件在读取期间发生变化，请重新读取')
    rows = [{**row, 'document_id': str(document['id'] if 'id' in document else document['document_id']),
             'source_sha256': digest} for row in rows]
    rows.sort(key=lambda row: row['page'])
    partial = any('部分' in row['source'] for row in rows)
    expected = ([page] if page is not None and page_count is not None and 1 <= page <= page_count
                else list(range(1, page_count + 1)) if page is None and page_count is not None else [])
    available = {row['page'] for row in rows if row['text'].strip()}
    missing = [number for number in expected if number not in available]
    if partial:
        notices.append('部分扫描页仅有字段关联的已有识别引文，未覆盖内容不能视为已读取。')
    if missing:
        notices.append('未读到第 ' + '、'.join(map(str, missing)) + ' 页的可引用文字；不代表原件为空，可查看原件。')
    if not partial and rows:
        notices = [notice for notice in notices if '本次未读到' not in notice]
    return rows, notices, ('partial' if partial or missing else 'available_pages' if rows else 'unavailable'), page_count, missing


def read_business(db, session, user, operation):
    from .assistant_service import task_for_user
    from .business_review.service import latest_review_run, run_response

    task = task_for_user(db, user, session.task_code)
    if task is None:
        raise ValueError('当前会话未关联可读取的业务任务')
    section = operation.get('section', 'task')
    if section not in SECTIONS:
        raise ValueError('section 应为 ' + '、'.join(SECTIONS))
    if db.get_bind().dialect.name == 'postgresql':
        return _read_postgres(db, task, operation)
    start = max(0, int(operation.get('start', 0)))
    latest = latest_review_run(db, task.id)
    selected = latest
    if operation.get('run_id') is not None:
        selected = db.query(models.BusinessReviewRun).filter_by(
            id=int(operation['run_id']), task_id=task.id).first()
        if selected is None:
            raise ValueError('当前任务不存在该审核批次')
    snapshot = run_response(selected, task)
    is_latest = selected is not None and latest is not None and selected.id == latest.id
    current = snapshot['is_current'] and is_latest
    meta = {'task_code': task.task_code, 'section': section, 'run_id': snapshot.get('run_id'),
            'is_current': current, 'is_latest': is_latest,
            'review_status': snapshot['status'] if current else 'not_run' if selected is None else 'historical',
            'source': '当前业务任务' if current or selected is None else '历史审核批次（非当前结论）'}
    selector = {key: operation[key] for key in ('section', 'doc_code', 'page', 'run_id') if key in operation}
    selector['section'] = section
    documents = sorted(task.documents, key=lambda doc: doc.id)
    if section == 'directory':
        data = {'task': {'total': 1}, 'documents': {'total': len(documents), 'read': 'doc_code + start 或 field_key'},
                'results': {'total': len(snapshot['findings']) if current else 0,
                            'read': 'start 分页；run_id 指定历史'},
                'review_runs': {'total': db.query(models.BusinessReviewRun).filter_by(task_id=task.id).count()},
                'review_events': {'total': db.query(models.BusinessReviewEvent).filter_by(task_id=task.id).count()},
                'document_text': {'read': 'doc_code + 可选 page + start；遵循 coverage/notices'},
                'continuation': '大项按返回 continuation 的 field_key/offset 读取至 next_offset=null'}
    elif section == 'task':
        data = {'task_code': task.task_code, 'borrower': task.borrower,
                'currency': task.drawdown_currency, 'amount': str(task.drawdown_amount),
                'status': getattr(task.status, 'value', task.status),
                'business_review': {key: value for key, value in snapshot.items() if key != 'findings'}}
    elif section in ('documents', 'document_text'):
        code = operation.get('doc_code')
        if not code:
            if section == 'document_text':
                raise ValueError('document_text 需要 doc_code')
            data = [{'document_id': str(doc.id), 'doc_code': doc.doc_code,
                     'type_code': getattr(doc.type_code, 'value', doc.type_code), 'pdf_file': doc.pdf_file,
                     'field_names': list(_document(doc)['fields']),
                     'note': 'doc_code + start 读取字段/来源/工作值；document_text 读取原文'} for doc in documents]
        else:
            doc = next((item for item in documents if item.doc_code == code), None)
            if doc is None:
                raise ValueError('当前任务不存在该单据')
            document = _document(doc)
            meta.update(doc_code=code, document_id=str(doc.id), pdf_file=doc.pdf_file,
                        document_source='current_task_document',
                        document_notice='此处读取当前任务单据；run_id 不选择历史原件，历史替换记录可查 review_events')
            if section == 'document_text':
                page = int(operation['page']) if operation.get('page') is not None else None
                data, notices, coverage, page_count, missing_pages = _document_text(db, task, document, page)
                meta.update(notices=notices, coverage=coverage, page_count=page_count, missing_pages=missing_pages)
                return _document_text_response(meta, data, operation, selector)
            else:
                fields = document['fields']
                key = operation.get('field_key')
                if key is not None and key != '*':
                    if key not in fields:
                        raise ValueError('当前单据不存在该字段')
                    value = {'value': fields[key], 'field_decision': document['field_decisions'].get(key),
                             'source': document['field_sources'].get(key)}
                    return {**meta, **_characters(value, operation)}
                keys = list(fields)
                if key == '*':
                    if start >= len(keys):
                        raise ValueError('字段游标超出范围')
                    field = keys[start]
                    return {**meta, **_characters({'field_key': field, 'value': fields[field],
                        'field_decision': document['field_decisions'].get(field),
                        'source': document['field_sources'].get(field)}, operation)}
                def field_window(value, field, index):
                    if len(_json(value)) <= CHAR_SIZE:
                        return value
                    return _window({'field_key': field, 'value': fields[field],
                        'field_decision': document['field_decisions'].get(field),
                        'source': document['field_sources'].get(field)}, {**selector, 'start': index})
                return {**meta, 'total': len(keys), 'fields': {key: field_window(fields[key], key, index)
                        for index, key in enumerate(keys[start:start+PAGE_SIZE], start)},
                        'field_decisions': {key: field_window(document['field_decisions'].get(key), key, index)
                        for index, key in enumerate(keys[start:start+PAGE_SIZE], start)},
                        'field_sources': {key: field_window(document['field_sources'].get(key), key, index)
                        for index, key in enumerate(keys[start:start+PAGE_SIZE], start)},
                        'next_start': start+PAGE_SIZE if start+PAGE_SIZE < len(keys) else None}
    elif section == 'results':
        data = snapshot['findings'] if current or operation.get('run_id') is not None else []
    elif section == 'review_runs':
        data = []
        for run in db.query(models.BusinessReviewRun).filter_by(task_id=task.id).order_by(models.BusinessReviewRun.id).all():
            item = run_response(run, task, current_input_digest=snapshot['current_input_digest'])
            data.append({**{key: value for key, value in item.items() if key != 'findings'},
                         'total_findings': len(item['findings']), 'is_latest': latest is not None and run.id == latest.id,
                         'is_current': item['is_current'] and latest is not None and run.id == latest.id})
    else:
        query = db.query(models.BusinessReviewEvent).filter_by(task_id=task.id)
        if operation.get('run_id') is not None:
            query = query.filter_by(run_id=selected.id)
        data = [{key: getattr(event, key) for key in
                 ('id', 'run_id', 'finding_id', 'actor_id', 'action', 'reason', 'detail', 'created_at')}
                for event in query.order_by(models.BusinessReviewEvent.id).all()]
    if operation.get('field_key') is not None:
        row = data[start] if isinstance(data, list) and start < len(data) else data if not isinstance(data, list) else None
        if row is None:
            raise ValueError('读取游标超出范围')
        key = operation['field_key']
        if key != '*':
            row = row[key]
        return {**meta, **_characters(row, operation)}
    if isinstance(data, list):
        return {**meta, 'total': len(data),
                'data': [_window(item, {**selector, 'start': index})
                         for index, item in enumerate(data[start:start+PAGE_SIZE], start)],
                'next_start': start+PAGE_SIZE if start+PAGE_SIZE < len(data) else None}
    return {**meta, 'data': _window(data, {**selector, 'start': start})}
