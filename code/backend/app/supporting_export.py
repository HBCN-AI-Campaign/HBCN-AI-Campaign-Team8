"""Read-only supporting list projection. No inference, allocation, or model calls."""
from collections import Counter
from datetime import date
from decimal import Decimal
from io import BytesIO
import math
import re
import unicodedata

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .business_review.verifications import field_decisions
from .business_review.review_summary import build_review_summary

SUPPORT = {'COMMERCIAL_CONTRACT', 'COMMERCIAL_ORDER', 'PROFORMA_INVOICE', 'WAYBILL', 'CUSTOMS_DECLARATION'}
SUPPORT_BLOCKS = {
    'COMMERCIAL_CONTRACT': (8, 16),
    'COMMERCIAL_ORDER': (16, 24),
    'PROFORMA_INVOICE': (24, 34),
}
HEADERS = ['提款日期', '提款币种', '提款金额', '支付日期', '收款人名称', '支付币种', '支付金额',
           '编号', '日期', '标的物', '数量', '币种', '单价', '金额', '使用金额',
           '编号', '日期', '明细', '数量', '币种', '单价', '总额', '使用金额',
           '编号', '日期', '明细', '数量', '币种', '单价', '总额', '备注', '使用金额', 'AI Comment']


def kind(doc):
    return getattr(doc.type_code, 'value', doc.type_code)


def business_fields(doc):
    # Same value column as the workbench; do not choose a candidate in an exporter.
    return {key: row['working_value'] for key, row in field_decisions(doc).items()}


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
        if kind(doc) == 'COMMERCIAL_CONTRACT':
            start, number = 8, first(fields, 'contract_no')
        elif kind(doc) == 'COMMERCIAL_ORDER':
            start, number = 16, first(fields, 'order_no')
        elif kind(doc) == 'PROFORMA_INVOICE':
            start, number = 24, first(fields, 'invoice_no', 'proforma_invoice_no')
        else:
            continue
        # Real business identifiers repeat for goods lines; A remains a gutter.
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


def parallel_supporting_rows(support, fields):
    """Lay each material type out from the same payment-block first row.

    Rows within one material type retain document and line-item order.  A row
    number shared by two columns is only a visual alignment; no product-level
    matching is inferred here.
    """
    by_kind = {kind: [] for kind in SUPPORT_BLOCKS}
    for doc in support:
        doc_kind = kind(doc)
        if doc_kind in by_kind:
            by_kind[doc_kind].extend(supporting_rows(doc, fields[doc.id]))
    height = max((len(rows) for rows in by_kind.values()), default=0)
    result = []
    for index in range(height):
        row = [None] * 34
        quantity_units = {}
        for doc_kind, (start, end) in SUPPORT_BLOCKS.items():
            material_rows = by_kind[doc_kind]
            if index >= len(material_rows):
                continue
            source, quantity_col, unit = material_rows[index]
            row[start:end] = source[start:end]
            if unit:
                quantity_units[quantity_col] = unit
        result.append((row, quantity_units))
    return result


def build_supporting_workbook(task, run, current_digest):
    current = run is not None and run.input_hash == current_digest
    archived = getattr(task.status, 'value', task.status) == 'completed'
    state = ('已归档' if archived else '当前审核版本') if current else '历史审核，当前材料尚未重审' if run else '尚无审核结果'
    docs = {d.id: d for d in sorted(task.documents, key=lambda d: d.id)}
    fields = {key: business_fields(doc) for key, doc in docs.items()}
    payments = [d for d in docs.values() if kind(d) == 'PAYMENT_INSTRUCTION']
    findings = (run.findings or []) if current else []
    summary = build_review_summary(findings, list(docs.values()))
    summaries = {section['key']: section for section in summary['sections']}
    groups = (((run.decision_model or {}).get('transaction_groups') or {}).get('groups') or []) if current else []
    groups = {g.get('payment_doc_id'): g for g in groups if isinstance(g, dict)}
    selected = {}
    group_notes = {}
    for payment in payments:
        selected[payment.id], group_notes[payment.id] = group_documents(groups.get(payment.id, {}), docs)
    references = Counter(i for ids in selected.values() for i in ids if kind(docs[i]) in SUPPORT)
    book = Workbook()
    book.properties.creator = "跨境汇通——信贷服务智审平台"
    book.properties.title = "跨境汇通——信贷服务智审平台 · 支持性材料明细"
    sheet = book.active
    sheet.title = '支持性材料明细'
    for start, end, label, color in [(2,4,'提款','FFF1B8'),(5,8,'支付','D9F7BE'),(9,16,'合同','E6F4FF'),(17,24,'订单','E6F4FF'),(25,33,'发票','E6F4FF'),(34,34,'AI Comment','F0F0F0')]:
        if start >= 9 and end > start:
            sheet.merge_cells(start_row=1,start_column=start,end_row=1,end_column=end)
            sheet.cell(1,start,label)
        for col in range(start,end+1):
            for row in (1,2):
                sheet.cell(row,col).fill=PatternFill('solid',fgColor=color)
    for col,label in enumerate(HEADERS,2):
        if col < 9 or col == 34:
            sheet.merge_cells(start_row=1,start_column=col,end_row=2,end_column=col)
            sheet.cell(1,col,label)
        else:
            sheet.cell(2,col,label)
    at = 3
    assigned = set()
    assigned_drawdowns = set()
    def write_row(row, quantity_col=None, unit='', quantity_units=None):
        nonlocal at
        for col,value in enumerate(row,1):
            if col == 1:
                continue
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
        units = dict(quantity_units or {})
        if unit and quantity_col is not None:
            units[quantity_col] = unit
        for quantity_index, quantity_unit in units.items():
            sheet.cell(at,quantity_index+1).number_format='#,##0.00" '+quantity_unit.replace('"','""')+'"'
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
        rows = parallel_supporting_rows(support, fields)
        rows = rows or [([None]*34,{})]
        drawdowns = [docs[i] for i in sorted(ids) if kind(docs[i])=='DRAWDOWN_INSTRUCTION']
        if len(drawdowns)==1:
            draw=fields[drawdowns[0].id]
            rows[0][0][1:4]=[first(draw,'drawdown_date','date'),first(draw,'currency'),first(draw,'amount')]
            assigned_drawdowns.add(drawdowns[0].id)
        elif not drawdowns:
            notes.append('未有明确的提款材料关联。')
        else:
            notes.append('关联多份提款指令，未合并提款金额；详见页面。')
        pf=fields[payment.id]
        rows[0][0][4:8]=[first(pf,'payment_date'),first(pf,'payee'),first(pf,'currency'),first(pf,'amount')]
        message=summaries[f'payment:{payment.id}']['message'] if current else state+'；本次仅列当前材料，未采用历史评论或关联。'
        if payment.id not in groups:
            notes.append('尚无本支付的已保存材料关联；未归属材料在下方独立列出。')
        comment=value_cell('；'.join([message, *dict.fromkeys(notes)]))
        # One comment per payment, spanning its goods rows like the HSBC sample.
        # Distribute height rather than clipping long real summaries at Excel's
        # per-row height limit. No comment text is shortened or regenerated.
        comment_lines=sum(max(1, math.ceil(sum(2 if unicodedata.east_asian_width(c) in 'WF' else 1
            for c in line)/80)) for line in comment.split('\n'))
        required_height=comment_lines*16+8
        while len(rows)<math.ceil(required_height/409):
            rows.append(([None]*34,{}))
        start_row=at
        for row, quantity_units in rows:
            write_row(row, quantity_units=quantity_units)
        if at-start_row>1:
            sheet.merge_cells(start_row=start_row,start_column=34,end_row=at-1,end_column=34)
        cell=sheet.cell(start_row,34,comment)
        cell.data_type='s'
        cell.font=Font(name='Microsoft YaHei',size=10)
        cell.alignment=Alignment(vertical='top',wrap_text=True)
        for row_number in range(start_row,at):
            sheet.row_dimensions[row_number].height=max(sheet.row_dimensions[row_number].height,
                math.ceil(required_height/(at-start_row)))
    # Keep unlinked current materials visible, without inventing payment ownership.
    for doc in docs.values():
        if kind(doc) == 'DRAWDOWN_INSTRUCTION' and doc.id not in assigned_drawdowns:
            draw=fields[doc.id]
            row=[None]*34
            row[1:4]=[first(draw,'drawdown_date','date'),first(draw,'currency'),first(draw,'amount')]
            row[33]='提款材料尚未明确对应支付。'
            write_row(row)
    unassigned=[d for d in docs.values() if kind(d) in SUPPORT and d.id not in assigned]
    for doc in unassigned:
        for index,(row,qcol,unit) in enumerate(supporting_rows(doc,fields[doc.id])):
            if index == 0:
                row[33]='本材料尚未明确对应支付。'
            write_row(row,qcol,unit)
    other_unassigned=[d.doc_code for d in unassigned if kind(d) in {'WAYBILL','CUSTOMS_DECLARATION'}]
    if other_unassigned or not payments:
        row=[None]*34
        row[33]=('暂无支付指令。' if not payments else '')+('尚未明确对应支付的运单/报关材料：'+'、'.join(other_unassigned) if other_unassigned else '')
        write_row(row)
    if at==3:
        row=[None]*34;row[33]='暂无材料明细。';write_row(row)
    sheet.freeze_panes='I3'
    sheet.auto_filter.ref=f'B2:AH{at-1}'
    for row in sheet.iter_rows(min_row=1,max_row=2):
        for cell in row:
            cell.font=Font(name='Microsoft YaHei',size=10,bold=True)
            cell.alignment=Alignment(horizontal='center',vertical='center',wrap_text=True)
    for row in (1,2):
        sheet.row_dimensions[row].height=26
    for col in range(1,35):
        sheet.column_dimensions[get_column_letter(col)].width=18
    for col in ('F','K','S','AA'):
        sheet.column_dimensions[col].width=32
    sheet.column_dimensions['A'].width=3
    sheet.column_dimensions['AH'].width=80
    sheet.sheet_properties.pageSetUpPr.fitToPage=True
    sheet.page_setup.orientation='landscape'
    sheet.page_setup.paperSize=sheet.PAPERSIZE_A3
    sheet.page_setup.fitToWidth=1
    sheet.page_setup.fitToHeight=0
    sheet.print_title_rows='1:2'
    sheet.print_options.horizontalCentered=True
    sheet.print_area=f'B1:AH{at-1}'
    sheet.oddFooter.center.text=f'{task.task_code} · {state} · &P / &N'
    stream=BytesIO();book.save(stream)
    return stream.getvalue(), {'state':state,'is_current':current,'run_id':run.id if run else None}
