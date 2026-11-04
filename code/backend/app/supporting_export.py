"""Read-only supporting list projection. No inference, allocation, or model calls."""
from collections import Counter
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
import math
import re
import unicodedata

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .business_review.verifications import field_decisions

SUPPORT = {'COMMERCIAL_CONTRACT', 'COMMERCIAL_ORDER', 'PROFORMA_INVOICE', 'WAYBILL', 'CUSTOMS_DECLARATION'}
HEADERS = ['提款日期', '提款币种', '提款金额', '支付日期', '收款人名称', '支付币种', '支付金额',
           '编号', '日期', '标的物', '数量', '币种', '单价', '金额', '使用金额',
           '编号', '日期', '明细', '数量', '币种', '单价', '总额', '使用金额',
           '编号', '日期', '明细', '数量', '币种', '单价', '总额', '备注', '使用金额', 'AI Comment']


def kind(doc):
    return getattr(doc.type_code, 'value', doc.type_code)


def business_fields(doc):
    # Same value column as the workbench; do not choose a candidate in an exporter.
    return {key: row['value'] for key, row in field_decisions(doc).items()}


def text(value):
    if value is None:
        return ''
    if isinstance(value, (list, tuple)):
        return '；'.join(text(item) for item in value if item is not None)
    if isinstance(value, dict):
        # Typed parser cells can wrap the original business value.
        return text(value.get('value')) if 'value' in value else ''
    return str(value)


def first(fields, *keys):
    return next((fields[key] for key in keys if fields.get(key) is not None and fields[key] != ''), None)


def value_cell(value):
    if isinstance(value, dict):
        return value_cell(value.get('value'))
    if value is None:
        return None
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (int, float, date)) and not isinstance(value, bool):
        return value
    result = text(value)
    if len(result) > 32767:
        raise ValueError('单元格内容超过 Excel 上限，请先在页面核对该字段；本次未截断导出。')
    return result or None


def doc_ids(value):
    if isinstance(value, dict):
        result = {value['doc_id']} if type(value.get('doc_id')) is int else set()
        for child in value.values():
            result |= doc_ids(child)
        return result
    if isinstance(value, list):
        return set().union(*(doc_ids(child) for child in value)) if value else set()
    return set()


def payment_findings(findings, payments):
    scoped = {p.id: [] for p in payments}
    general = []
    for finding in findings:
        scope = finding.get('transaction_scope') or {}
        payment = scope.get('payment_doc_id')
        if finding.get('dimension') == 'E':
            general.append(finding)
            continue
        if payment is not None:
            if payment in scoped:
                scoped[payment].append(finding)
            else:
                general.append(finding)
            continue
        refs = doc_ids(finding.get('related_fields')) | doc_ids(finding.get('evidence')) | doc_ids(finding.get('evidence_refs'))
        matches = [p.id for p in payments if p.id in refs]
        if len(matches) == 1:
            scoped[matches[0]].append(finding)
        else:
            general.append(finding)
    return scoped, general


def comment(findings):
    # Identical content/priority to PaymentReviewSummary's complete notice list.
    notices = []
    for finding in findings:
        reminders = finding.get('reminder') or []
        reminders = reminders if isinstance(reminders, list) else [reminders]
        reminders = [v for v in reminders if isinstance(v, str) and v.strip()]
        status = finding.get('status')
        if status not in {'fail', 'needs_review'} and not reminders:
            continue
        reason = '' if status in {'pass', 'not_applicable'} else finding.get('reason') or finding.get('why') or '尚无具体判断说明'
        name = finding.get('rule_name') or finding.get('rule_id') or '检查项'
        notices.append((0 if status == 'fail' else 1 if status == 'needs_review' else 2,
                        f"{name}：" + '；'.join(v for v in [reason, *reminders] if v)))
    if notices:
        return '；'.join(value for _, value in sorted(notices, key=lambda item: item[0]))
    return '当前返回的检查未列出异常或提醒，可在页面展开查看各项结论。' if findings else '暂无对应审核结果，不能据此认定通过。'


def group_documents(group, available):
    """Follow only saved edges in this payment's receipt, retaining uncertainty."""
    selected = {group.get('payment_doc_id')}
    edges = [e for e in group.get('relations') or [] if isinstance(e, dict)
             and e.get('from_doc_id') in available and e.get('to_doc_id') in available]
    while True:
        before = set(selected)
        for edge in edges:
            if {edge['from_doc_id'], edge['to_doc_id']} & selected:
                selected.update((edge['from_doc_id'], edge['to_doc_id']))
        if before == selected:
            break
    notes = [e.get('reason') or '关联待核实' for e in edges
             if e.get('association_status') != 'supported' and e['from_doc_id'] in selected]
    return selected - {None}, list(dict.fromkeys(notes))


def supporting_rows(doc, fields):
    items = fields.get('line_items')
    if not isinstance(items, list) or not items:
        items = [None]
    result = []
    for index, item in enumerate(items):
        item = item if isinstance(item, dict) else {}
        base = lambda *keys: first(fields, *keys) if index == 0 else None
        # Never replicate document totals or usage amounts into every goods row.
        total = item.get('amount') if item else base('amount')
        description = first(item, 'description', 'goods_or_service') if item else base('goods_or_service')
        quantity = item.get('quantity') if item else base('quantity')
        price = item.get('unit_price') if item else base('unit_price')
        currency = first(item, 'currency') or first(fields, 'currency')
        unit = text(first(item, 'unit') or first(fields, 'quantity_unit'))
        row = [None] * 34
        row[0] = doc.doc_code
        if kind(doc) == 'COMMERCIAL_CONTRACT':
            start, number = 8, first(fields, 'contract_no')
        elif kind(doc) == 'COMMERCIAL_ORDER':
            start, number = 16, first(fields, 'order_no')
        elif kind(doc) == 'PROFORMA_INVOICE':
            start, number = 24, first(fields, 'invoice_no', 'proforma_invoice_no')
        else:
            continue
        # Real identifiers repeat for goods lines; doc_code is shown separately in A.
        values = [number, base('date'), description, quantity, currency, price, total]
        # Only an explicit extracted field is eligible; no total-minus-payment math.
        usage = base('used_amount', 'usage_amount')
        if start == 24:
            values += [base('remark', 'transaction_remark'), usage]
        else:
            values += [usage]
        for offset, value in enumerate(values):
            row[start + offset] = value_cell(value)
        result.append((row, start + 3, unit))
    return result


def build_supporting_workbook(task, run, current_digest):
    current = run is not None and run.input_hash == current_digest
    archived = getattr(task.status, 'value', task.status) == 'completed'
    state = ('已归档' if archived else '当前审核版本') if current else '历史审核，当前材料尚未重审' if run else '尚无审核结果'
    docs = {d.id: d for d in sorted(task.documents, key=lambda d: d.id)}
    fields = {key: business_fields(doc) for key, doc in docs.items()}
    payments = [d for d in docs.values() if kind(d) == 'PAYMENT_INSTRUCTION']
    findings = (run.findings or []) if current else []
    scoped, general = payment_findings(findings, payments)
    groups = (((run.decision_model or {}).get('transaction_groups') or {}).get('groups') or []) if current else []
    groups = {g.get('payment_doc_id'): g for g in groups if isinstance(g, dict)}
    selected = {}
    group_notes = {}
    for payment in payments:
        selected[payment.id], group_notes[payment.id] = group_documents(groups.get(payment.id, {}), docs)
    references = Counter(i for ids in selected.values() for i in ids if kind(docs[i]) in SUPPORT)
    book = Workbook()
    sheet = book.active
    sheet.title = '支持性材料明细'
    def merged(row, message):
        sheet.merge_cells(start_row=row, start_column=2, end_row=row, end_column=34)
        cell = sheet.cell(row, 2, value_cell(message))
        cell.data_type = 's'
        cell.alignment = Alignment(vertical='top', wrap_text=True)
    merged(1, f'支持性材料明细 · {task.task_code} · {task.borrower}')
    merged(2, f"{state} · 审核批次 {run.id if run else '无'} · 审核状态 {run.status if run else '未运行'} · 导出时间 {datetime.now().astimezone().isoformat(timespec='seconds')}")
    merged(3, f"当前材料版本 {current_digest}；审核材料版本 {run.input_hash if run else '无'}")
    merged(4, '按支付分组，各材料独立逐行列示，横向空白不表示缺件或一一对应。使用金额仅取明确字段，不计算分摊或汇总；旧审核不混入当前材料明细。')
    for start, end, label, color in [(2,4,'提款','FFF1B8'),(5,8,'支付','D9F7BE'),(9,16,'合同','E6F4FF'),(17,24,'订单','E6F4FF'),(25,33,'发票','E6F4FF'),(34,34,'AI Comment','F0F0F0')]:
        if end > start:
            sheet.merge_cells(start_row=5,start_column=start,end_row=5,end_column=end)
        sheet.cell(5,start,label)
        for col in range(start,end+1):
            for row in (5,6):
                sheet.cell(row,col).fill=PatternFill('solid',fgColor=color)
    sheet.cell(6,1,'支付组 / 材料标识')
    for col,label in enumerate(HEADERS,2):
        sheet.cell(6,col,label)
    at = 7
    assigned = set()
    def write_row(row, quantity_col=None, unit=''):
        nonlocal at
        for col,value in enumerate(row,1):
            if col in {4,8,12,14,15,16,20,22,23,24,28,30,31,33} and isinstance(value,str) and re.fullmatch(r'-?\d+(?:\.\d+)?',value.strip()):
                number=Decimal(value.strip())
                if len(number.as_tuple().digits)<=15:
                    value=float(number)
            if col in {2,5,10,18,26} and isinstance(value,str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}',value):
                try:
                    value=date.fromisoformat(value)
                except ValueError:
                    pass
            cell=sheet.cell(at,col,value_cell(value))
            if isinstance(cell.value,str):
                cell.data_type='s'  # Never interpret external material text as a formula.
            cell.alignment=Alignment(vertical='top',wrap_text=True)
            cell.font=Font(name='Microsoft YaHei',size=10)
            if isinstance(cell.value,(int,float)):
                cell.number_format='#,##0.00'
            elif isinstance(cell.value,date):
                cell.number_format='yyyy-mm-dd'
        if unit and quantity_col is not None:
            sheet.cell(at,quantity_col+1).number_format='#,##0.00" '+unit.replace('"','""')+'"'
        lines=1
        for cell in sheet[at]:
            width=80 if cell.column==34 else 32 if cell.column in (6,11,19,27) else 27 if cell.column==1 else 18
            count=sum(max(1,math.ceil(sum(2 if unicodedata.east_asian_width(c) in 'WF' else 1 for c in line)/width))
                      for line in str(cell.value or '').split('\n'))
            lines=max(lines,count)
        sheet.row_dimensions[at].height=min(409,max(42,lines*16+8))
        at+=1
    for payment in payments:
        ids = selected[payment.id]
        support = [docs[i] for i in sorted(ids) if kind(docs[i]) in SUPPORT]
        assigned.update(d.id for d in support)
        notes = list(group_notes[payment.id])
        notes.extend('共享材料 '+d.doc_code+'，此处重复引用不累加金额。' for d in support if references[d.id]>1)
        other = [d.doc_code for d in support if kind(d) in {'WAYBILL','CUSTOMS_DECLARATION'}]
        if other:
            notes.append('另关联运单/报关材料：'+'、'.join(other)+'，详情见页面。')
        rows=[]
        for doc in support:
            rows.extend(supporting_rows(doc,fields[doc.id]))
        rows = rows or [([None]*34,None,'')]
        drawdowns = [docs[i] for i in sorted(ids) if kind(docs[i])=='DRAWDOWN_INSTRUCTION']
        if len(drawdowns)==1:
            draw=fields[drawdowns[0].id]
            rows[0][0][1:4]=[first(draw,'drawdown_date','date'),first(draw,'currency'),first(draw,'amount')]
        elif not drawdowns:
            notes.append('未有明确的提款材料关联。')
        else:
            notes.append('关联多份提款指令，未合并提款金额；详见页面。')
        pf=fields[payment.id]
        rows[0][0][4:8]=[first(pf,'payment_date','debit_date','date'),first(pf,'payee'),first(pf,'currency'),first(pf,'amount')]
        message=comment(scoped[payment.id]) if current else state+'；本次仅列当前材料，未采用历史评论或关联。'
        if payment.id not in groups:
            notes.append('尚无本支付的已保存材料关联；未归属材料在下方独立列出。')
        rows[0][0][33]='；'.join([message,*notes])
        for row,qcol,unit in rows:
            row[0]=payment.doc_code+' / '+(row[0] or '支付')
            write_row(row,qcol,unit)
    unassigned=[d for d in docs.values() if kind(d) in SUPPORT and d.id not in assigned]
    for doc in unassigned:
        for row,qcol,unit in supporting_rows(doc,fields[doc.id]):
            row[0]='未归属 / '+doc.doc_code
            write_row(row,qcol,unit)
    if not payments:
        merged(at,'暂无支付指令。材料仅按未归属列示，未推断支付关系。');at+=1
    if unassigned:
        merged(at,'未归属材料：'+'、'.join(d.doc_code for d in unassigned)+'。运单/报关单不另加列组，原件和详细证据请从页面查阅。');at+=1
    if general:
        merged(at,'提款、授信、全案及合规要点：'+comment(general));sheet.row_dimensions[at].height=90;at+=1
    if at==7:
        merged(at,'暂无材料明细');at+=1
    sheet.freeze_panes='I7'
    sheet.auto_filter.ref=f'A6:AH{at-1}'
    for row in sheet.iter_rows(min_row=1,max_row=6):
        for cell in row:
            cell.font=Font(name='Microsoft YaHei',size=10,bold=True)
            cell.alignment=Alignment(vertical='center',wrap_text=True)
    for row in (1,2,3,4,5,6):
        sheet.row_dimensions[row].height=30 if row<5 else 24
    for col in range(1,35):
        sheet.column_dimensions[get_column_letter(col)].width=18
    for col in ('F','K','S','AA'):
        sheet.column_dimensions[col].width=32
    sheet.column_dimensions['A'].width=27
    sheet.column_dimensions['AH'].width=80
    sheet.sheet_properties.pageSetUpPr.fitToPage=True
    sheet.page_setup.orientation='landscape'
    sheet.page_setup.paperSize=sheet.PAPERSIZE_A3
    sheet.page_setup.fitToWidth=1
    sheet.page_setup.fitToHeight=0
    sheet.print_title_rows='5:6'
    sheet.print_options.horizontalCentered=True
    sheet.print_area=f'A1:AH{at-1}'
    sheet.oddFooter.center.text=f'{task.task_code} · {state} · &P / &N'
    stream=BytesIO();book.save(stream)
    return stream.getvalue(), {'state':state,'is_current':current,'run_id':run.id if run else None}
