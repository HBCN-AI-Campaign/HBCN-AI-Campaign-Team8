"""Small rule-set catalog and reproducible business-definition imports."""
from copy import deepcopy
import json
import re
from pathlib import Path

from sqlalchemy import select

from .catalog import digest, field_catalog
from .models import RuleHead, RuleRevision, RuleSet


def team9_definitions():
    return json.loads((Path(__file__).parent / 'data/team9.json').read_text(encoding='utf-8'))['sets']


def initialize_sets(db):
    defaults = [dict(id='disbursement', name='放款文件审核', business_stage='disbursement', enabled=True,
                     definition={'format':'business-rule-set/1','document_types':[], 'rules':[], 'sources':[]})]
    defaults.extend({**row, 'definition':{}, 'enabled':False} for row in team9_definitions())
    for row in defaults:
        if db.get(RuleSet, row['id']) is None:
            db.add(RuleSet(**row, version=1))
    db.flush()


def view(row):
    return dict(id=row.id,name=row.name,business_stage=row.business_stage,enabled=row.enabled,
                definition=deepcopy(row.definition),version=row.version)


def list_rule_sets(db):
    return [view(row) for row in db.scalars(select(RuleSet).order_by(RuleSet.id))]


def get_rule_set(db, rule_set_id='disbursement'):
    row = db.get(RuleSet, rule_set_id)
    if row is None:
        raise LookupError('规则集不存在')
    return view(row)


def create_rule_set(db, payload, actor):
    from .service import require_editor, VersionConflict
    require_editor(actor)
    data = payload.model_dump() if hasattr(payload,'model_dump') else deepcopy(payload)
    if db.get(RuleSet,data['id']):
        raise VersionConflict('规则集编号已存在')
    definition = data.get('definition') or {'document_types':[], 'rules':[], 'sources':[]}
    validate_definition(definition)
    row = RuleSet(**{**data, 'definition':definition}, version=1)
    db.add(row); db.flush()
    return view(row)


def validate_definition(definition):
    if not isinstance(definition,dict):
        raise ValueError('规则集定义必须为对象')
    for key in ('document_types','rules','sources'):
        if not isinstance(definition.get(key,[]),list):
            raise ValueError('规则集材料、规则及来源必须为列表')
    forbidden = {'tests','signatureTests','expected'}
    def visit(value):
        if isinstance(value,dict):
            if forbidden & value.keys():
                raise ValueError('规则导入不接受测试样例或期望答案')
            for child in value.values():visit(child)
        elif isinstance(value,list):
            for child in value:visit(child)
    visit(definition)
    types = definition.get('document_types',[])
    if any(not isinstance(t,dict) or not isinstance(t.get('code'),str)
           or not re.fullmatch(r'[A-Z][A-Z0-9_]{0,63}',t['code']) or not isinstance(t.get('label'),str)
           or not isinstance(t.get('fields'),list) for t in types):
        raise ValueError('材料定义需要合法code、label与fields')
    if len({t['code'] for t in types}) != len(types):
        raise ValueError('材料类别编号重复')
    for item in types:
        if any(not isinstance(f,dict) or not isinstance(f.get('key'),str)
               or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,63}',f['key'])
               or not isinstance(f.get('label'),str) or f.get('data_type') not in
               {'text','date','money','decimal','currency_code','account','list','rows','unit'}
               for f in item['fields']):
            raise ValueError('材料字段定义需要合法key、label与data_type')
        if len({f['key'] for f in item['fields']}) != len(item['fields']):
            raise ValueError('材料字段编号重复')


def set_field_catalog(db, rule_set_id='disbursement'):
    definition = get_rule_set(db,rule_set_id)['definition']
    entries = [dict(document_type=t['code'],document_label=t['label'],field_key=f['key'],field_label=f['label'])
        for t in definition.get('document_types',[]) for f in t.get('fields',[])]
    return entries if rule_set_id!='disbursement' else [*field_catalog(), *entries]


def import_team9(db, actor, rule_set_id=None):
    from .service import require_editor
    require_editor(actor)
    imported = 0; result = []
    for data in team9_definitions():
        if rule_set_id and rule_set_id!=data['id']:continue
        validate_definition(data['definition'])
        row = db.get(RuleSet,data['id'])
        if row is None:
            row = RuleSet(**data,version=1); db.add(row)
        elif not row.definition:
            row.definition=deepcopy(data['definition']); row.enabled=True; row.version+=1
        # Re-import never overwrites edits or removes an existing definition.
        for rule in data['definition']['rules']:
            rid=rule['rule_id']
            head=db.get(RuleHead,rid)
            if head:
                if head.rule_set_id != data['id']:raise ValueError('规则编号已被其他规则集使用')
                continue
            definition={**deepcopy(rule),'rule_set_id':data['id']}
            db.add(RuleHead(rule_id=rid,current_version=1,rule_set_id=data['id'])); db.flush()
            db.add(RuleRevision(rule_id=rid,version=1,content_hash=digest(definition),definition=definition,
                enabled=definition['enabled'],previous_version=None,actor_id=actor.id,
                actor_name=actor.display_name,action='team9_import',reason='从第9组固定源码导入规则、字段及来源'))
            imported+=1
        db.flush(); result.append(view(row))
    return {'items':result,'imported_rule_count':imported}


def create_rule(db, payload, actor):
    from .service import require_editor, VersionConflict
    require_editor(actor)
    data=payload.model_dump()
    if db.get(RuleHead,data['rule_id']):raise VersionConflict('规则编号已存在')
    rule_set=get_rule_set(db,data['rule_set_id'])
    known={(item['document_type'],item['field_key']) for item in set_field_catalog(db,data['rule_set_id'])}
    if any((d['document_type'],d['field_key']) not in known for d in data['dependencies']):
        raise ValueError('关联字段不属于本规则集')
    highest=max((r.definition.get('rule_no',0) for r in db.scalars(select(RuleRevision).join(RuleHead).where(
        RuleHead.rule_set_id==data['rule_set_id']))), default=0)
    source_rule={'id':data['rule_id'],'label':data['title'],'description':data['description'],
                 'operator':data.pop('operator'),'inputs':data.pop('inputs'),'applicability':data.pop('applicability')}
    if not source_rule['inputs']:
        source_rule['inputs']=list(dict.fromkeys(d['field_key'] for d in data['dependencies']))
    definition={**data,'rule_no':highest+1,'sub_no':1,'category':rule_set['name'],
        'execution_kind':'declarative_then_sdk','source_rule':source_rule,'data_dependencies':[],
        'source_mapping':{'status':'user_created','source_definition':source_rule,'mapping_rows':[]}}
    db.add(RuleHead(rule_id=definition['rule_id'],current_version=1,rule_set_id=definition['rule_set_id']));db.flush()
    row=RuleRevision(rule_id=definition['rule_id'],version=1,content_hash=digest(definition),definition=definition,
        enabled=definition['enabled'],previous_version=None,actor_id=actor.id,actor_name=actor.display_name,
        action='create',reason='新增声明规则')
    db.add(row);db.flush()
    from .service import serialize
    return serialize(row)
