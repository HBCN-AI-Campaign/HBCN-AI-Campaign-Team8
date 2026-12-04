"""Execute declared calculations and expose remaining requirements to existing SDK.

This layer never invents source values or treats a missing extraction as proof
that a source field is blank. It is independent of the original rule registry.
"""
from datetime import date
from decimal import Decimal, InvalidOperation
from .base import RuleResult, Status


def _values(documents, key):
    rows=[]
    for doc in documents:
        fields=doc.fields or {}
        if key in fields and fields[key] is not None and fields[key]!='':
            rows.append((fields[key],doc))
    return rows


def _single(documents,key):
    values=_values(documents,key)
    if not values:return None
    first=values[0][0]
    return first if all(row[0]==first for row in values) else None


def _result(rule,documents,subject,status,reason,system_context=None):
    from ..rule_management.system_fields import SYSTEM_FIELDS
    result=RuleResult(rule['rule_id'],rule['title'],'G',status,why=reason,
        suggestion='结合本案原件、适用条件及本条来源完成审核，人工核实另行记录。',
        rule_no=rule.get('rule_no',0),sub_no=rule.get('sub_no',1))
    sid=str(subject.get('id') or 'case')
    result.finding_id=f"{rule['rule_id']}__{sid}"[:96]
    result.document_ids=[doc.id for doc in documents]
    result.subject_scope=subject
    result.subject_id=subject.get('id')
    result.subject_label=subject.get('name') or subject.get('label')
    result.dependency_document_types=sorted({str(getattr(doc.type_code,'value',doc.type_code)) for doc in documents})
    result.detail=[['审核对象',subject.get('name') or subject.get('label') or '当前案件','scope']]
    if system_context:
        result.detail.append(['审核系统上下文',system_context,'system_review_context'])
    for dep in rule.get('dependencies',[]):
        if dep['field_key'] in SYSTEM_FIELDS:
            continue
        for value,doc in _values(documents,dep['field_key']):
            if getattr(doc.type_code,'value',doc.type_code)!=dep['document_type']:continue
            source=(doc.field_sources or {}).get(dep['field_key'])
            result.detail.append([dep['field_key'],value,'input',{'doc_id':doc.id,'doc_code':doc.doc_code,
                'type_code':getattr(doc.type_code,'value',doc.type_code),'field_key':dep['field_key'],
                'pdf_file':getattr(doc,'pdf_file',None),**(source if isinstance(source,dict) else {})}])
    return result


def evaluate_rule(rule,documents,subject,definition,system_context=None):
    from ..rule_management.system_fields import SYSTEM_FIELDS
    declared=rule.get('source_rule') or {}
    context=system_context or {}
    def result(status,reason):
        return _result(rule,documents,subject,status,reason,context)
    def value(key):
        return context.get(key) if key in SYSTEM_FIELDS else _single(documents,key)
    values={key:value(key) for key in declared.get('inputs',[])}
    condition=declared.get('applicability') or {}
    condition_key=condition.get('fieldId')
    condition_value=value(condition_key) if condition_key else None
    if condition_key and condition_value is not None and condition_value != condition.get('equals'):
        return result(Status.SKIP,'已有工作值显示本条适用条件不成立，保留原文条件供AI复核。')
    if condition_key and condition_value is None:
        return result(Status.WARN,
            f"需结合原件判断适用条件 {condition_key}，不因缺提取值跳过本条。")
    inputs=declared.get('inputs',[])
    operator=declared.get('operator','ai_review')
    if not inputs or operator in {'ai_review','manual_review','same_entity','blank','set_covers','anniversary_notice','date_after','calendar_year_minimum'}:
        return result(Status.WARN,'按本条业务定义核对原文；本层未代替语义、主体、签署或空栏判断。')
    # Unextracted inputs do not establish material absence or rule failure.
    if any(values.get(key) is None for key in inputs):
        return result(Status.WARN,'部分计算工作值缺失或存在多个读法，请AI结合当前对象原文判断。')
    ordered=[values[key] for key in inputs]
    try:
        if operator=='present':
            passed=ordered[0] not in ('',None,False,[],{})
        elif operator=='equal':
            passed=ordered[0]==ordered[1]
        elif operator=='date_order':
            parsed=[date.fromisoformat(str(v)) for v in ordered]
            passed=parsed[0]<=parsed[1]
        elif operator in {'minimum','minimum_ratio'}:
            amount=[Decimal(str(ordered[0])),Decimal(str(ordered[1]))]
            if not all(v.is_finite() for v in amount):raise ValueError()
            if len(ordered)>=4 and str(ordered[2]).upper()!=str(ordered[3]).upper():
                return result(Status.WARN,'币种不同，不作裸金额比较；请按原件和规则条件核对。')
            factor=Decimal(str(declared.get('factor','1')))
            passed=amount[0]>=amount[1]*factor
        else:
            return result(Status.WARN,'本条交由既有AI审核链结合原文判断。')
    except (ValueError,TypeError,InvalidOperation,IndexError):
        return result(Status.WARN,'计算输入格式不足以直接比较，保留原值并交AI核对。')
    return result(Status.PASS if passed else Status.FAIL,
        '当前工作值计算满足本条要求，仍须结合原文及适用范围初审。' if passed else
        '当前工作值计算不满足本条要求，请核对原文与计算输入；不自动消除实质差异。')


def run_declarative(documents,snapshot):
    definition=snapshot.get('definition') or {}
    configuration=snapshot.get('subjects') or {}
    subjects=(configuration.get('subjects') if isinstance(configuration,dict) else configuration) or [{'id':'case','name':'当前案件'}]
    shared=set(configuration.get('shared_document_ids') or []) if isinstance(configuration,dict) else set()
    results=[]
    for rule in snapshot.get('rules',{}).values():
        if rule.get('execution_kind')!='declarative_then_sdk' or not rule.get('enabled',True):continue
        for subject in subjects:
            scope_ids=subject.get('document_ids')
            scope=[doc for doc in documents if scope_ids is None or doc.id in set(scope_ids)|shared]
            declared=rule.get('source_rule') or {}
            role=(declared.get('objectScope') or {}).get('role')
            if subject.get('role') and role and subject['role']!=role:continue
            results.append(evaluate_rule(rule,scope,subject,definition,snapshot.get('system_context')))
    return results
