"""Local text patch via the existing structured SDK, never a chat mutation."""
from copy import deepcopy
import re

import jsonpatch

from .assistant_business import run_business_analysis


INSTRUCTION = (
    '这是既定审核流程的正式邮件局部同步，不重新审核材料、不发送邮件。'
    'current_mail是底稿；old_findings是其依据，changes和current_findings是本次真实审核变化。'
    '仅修改变化涉及的事实、问题和补件要求；已解决删除或更新，新增放在相应位置。'
    '保留未受影响段落逐字内容、语言、称呼、语气、结构、编号、落款及收件人，不整信润色或重写。'
    '新证据推翻旧事实时，该事实才是需修改的局部。执行失败/缺少证据不能冒充客户材料不符，未决不等于证实不通过。'
    '已有人工处置与原AI判断分开，不写已经放款/已发送/已批准，不编造未提供的内容。'
    '面向业务读者使用材料名称、具体事项和自然语言，不将内部规则ID、字段名、状态代码、批次或调试信息写入主题、正文和修改说明。'
    '风险标签只用高风险、中风险、低风险；真实矛盾、未决和执行失败在具体结论或执行说明中准确叙述，不另列通过/不通过/待核实标签，不为缺失风险补造等级。'
    '正文paragraphs包含原有分隔换行，保留未改项的字节；需要修改的段落返回完整新段落及其原有分隔。'
    'value只返回{patch:[RFC6902操作],changes_summary:简短中文说明}，不返回整封新body。'
    'patch只使用add/remove/replace，路径只能是/subject或/paragraphs/下标（add可用-），按顺序应用。'
    '没有需要改动可返回空patch并说明；首次底稿用真实审核形成正文，保留模板称呼落款。'
    'evidence_refs返回[]；邮件说明不是原件逐字引文，事实依据使用提供的审核记录，不补造证据。'
)


def text_document(mail):
    # Keep separator bytes inside each block so unchanged paragraphs remain exact.
    body = mail['body']
    ends = [match.end() for match in re.finditer(r'(?:\r?\n)[ \t]*(?:\r?\n)', body)]
    start, paragraphs = 0, []
    for end in ends:
        paragraphs.append(body[start:end])
        start = end
    if start < len(body) or not paragraphs:
        paragraphs.append(body[start:])
    return {'subject': mail['subject'], 'paragraphs': paragraphs}


def apply_mail_patch(mail, operations):
    if not isinstance(operations, list):
        raise ValueError('MAIL_PATCH_NOT_ARRAY')
    for operation in operations:
        if not isinstance(operation, dict) or operation.get('op') not in {'add', 'remove', 'replace'}:
            raise ValueError('MAIL_PATCH_OPERATION_INVALID')
        path = operation.get('path')
        if not isinstance(path, str) or not (path == '/subject' or re.fullmatch(r'/paragraphs/(0|[1-9]\d*|-)', path)):
            raise ValueError('MAIL_PATCH_PATH_INVALID')
        if path == '/subject' and operation['op'] != 'replace':
            raise ValueError('MAIL_SUBJECT_REQUIRES_REPLACE')
        if operation['op'] != 'remove' and not isinstance(operation.get('value'), str):
            raise ValueError('MAIL_PATCH_VALUE_INVALID')
    result = jsonpatch.JsonPatch(operations).apply(text_document(mail), in_place=False)
    if (not isinstance(result.get('subject'), str) or not result['subject'].strip()
            or not isinstance(result.get('paragraphs'), list)
            or not result['paragraphs'] or not all(isinstance(p, str) for p in result['paragraphs'])):
        raise ValueError('MAIL_PATCH_RESULT_INVALID')
    body = ''.join(result['paragraphs'])
    if not body.strip():
        raise ValueError('MAIL_BODY_EMPTY')
    return {**mail, 'subject': result['subject'], 'body': body}


def update_mail(base, current_findings, changes):
    item_id = 'workbench_mail_patch'
    context = base.get('_review_context') or {}
    payload = {'instruction': INSTRUCTION, 'current_mail': text_document(base),
        'language': base['language'], 'old_findings': deepcopy(base.get('source_findings') or []),
        'current_findings': deepcopy(current_findings), 'changes': deepcopy(changes),
        'items': [{'id': item_id, 'doc_code': item_id, 'definition': INSTRUCTION}]}
    payload.update({key: context[key] for key in ('task_id', 'privacy_enabled') if key in context})
    if context.get('privacy_enabled') and context.get('identity_fields'):
        payload['identity_fields'] = deepcopy(context['identity_fields'])
    response = run_business_analysis('field_resolution', payload)
    receipt = {'model_trace': response.get('model_trace') or [], 'error': response.get('error')}
    if response.get('error'):
        return {'status': 'failed', 'error': '邮件AI更新未完成，原稿已保留。', 'receipt': receipt}
    rows = [row for row in response.get('items') or [] if row.get('id') == item_id]
    try:
        value = rows[0]['value'] if len(rows) == 1 and not rows[0].get('error') else None
        if not isinstance(value, dict) or not isinstance(value.get('changes_summary'), str):
            raise ValueError('MAIL_PATCH_RESPONSE_INVALID')
        content = apply_mail_patch(base, value.get('patch'))
        return {'status': 'ready', 'content': content, 'patch': value['patch'],
                'changes_summary': value['changes_summary'], 'receipt': receipt}
    except (ValueError, TypeError, KeyError, jsonpatch.JsonPatchException):
        return {'status': 'failed', 'error': '邮件局部补丁无效，原稿已保留；可从原入口重试。', 'receipt': receipt}
