"""Read-only guarantee findings workbook from the saved review, without inferred facts."""
import json
from io import BytesIO
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

COLUMNS = [('主体编号','subject_id'),('主体','subject_label'),('审核项编号','finding_id'),('规则编号','rule_id'),('规则名称','rule_name'),('规则版本','version'),('规则正文','description'),('原始状态','status'),('风险','risk_level'),('风险理由','risk_reason'),('判断理由','reason'),('原文与来源','evidence'),('已登记处置','resolution'),('运营回复','operator_response'),('独立跟进状态','follow_up_status'),('独立跟进说明','follow_up_text')]

def _string(value):
    if value is None: return ''
    if isinstance(value, (dict, list)): return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)

def _cell(sheet, row, column, value):
    value = _string(value)
    if len(value) > 32767: raise ValueError('单元格内容超过 Excel 上限，本次未截断导出。')
    cell = sheet.cell(row, column, value)
    cell.data_type = 's'  # Untrusted document text is data, never a spreadsheet formula.
    cell.alignment = Alignment(vertical='top', wrap_text=True)
    return cell

def build_guarantee_workbook(task, run, current_digest, operations=()):
    if run is None: raise ValueError('当前任务尚无已保存的审核结果。')
    current = run.input_hash == current_digest
    book = Workbook(); book.properties.creator = '跨境汇通——信贷服务智审平台'
    sheet = book.active; sheet.title = '担保审核清单'
    _cell(sheet,1,1,'任务'); _cell(sheet,1,2,task.task_code)
    _cell(sheet,2,1,'审核批次'); _cell(sheet,2,2,run.id)
    _cell(sheet,3,1,'审核状态'); _cell(sheet,3,2,'当前审核版本' if current else '历史审核，当前材料尚未重审')
    _cell(sheet,4,1,'说明'); _cell(sheet,4,2,'逐项展示本次已保存的审核结果，处置与原判断分别列示。来源以本次保存内容为准。')
    for i,(label,_) in enumerate(COLUMNS,1):
        _cell(sheet,6,i,label).font=Font(bold=True)
        sheet.column_dimensions[get_column_letter(i)].width = 20 if i < 8 else 36
    for row, finding in enumerate(run.findings or [],7):
        if not isinstance(finding,dict): continue
        revision=finding.get('rule_revision') or {}
        operation = next((event for event in reversed(operations)
            if event.get('schema') == 'report-operations/1'
            and finding.get('finding_id') in ((event.get('scope') or {}).get('finding_ids') or [])), None)
        detail = operation or {}
        follow_up = detail.get('needs_follow_up')
        follow_up_status = '未记录' if follow_up is None else '需要跟进' if follow_up is True else '无需跟进'
        for col,(_,key) in enumerate(COLUMNS,1):
            value = revision.get(key) if key in ('version','description') and isinstance(revision,dict) else finding.get(key)
            if key == 'evidence': value = finding.get('evidence_refs') or finding.get('evidence')
            if key == 'operator_response': value = detail.get('response_text') if operation else ''
            if key == 'follow_up_status': value = follow_up_status if operation else ''
            if key == 'follow_up_text': value = detail.get('follow_up_text') if operation else ''
            _cell(sheet,row,col,value)
    sheet.freeze_panes='D7'; sheet.auto_filter.ref=f'A6:{get_column_letter(len(COLUMNS))}{max(6,sheet.max_row)}'
    stream=BytesIO();book.save(stream)
    return stream.getvalue(), {'is_current':current,'run_id':run.id}
