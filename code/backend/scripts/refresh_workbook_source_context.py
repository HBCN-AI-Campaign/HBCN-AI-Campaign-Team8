"""Offline source-cell export; no interpretation, field values, or model calls."""
import argparse
import hashlib
import json
from pathlib import Path

IDENTIFICATION = '字段识别（授信部分）.xlsx'
OVERVIEW = '贷款文件比对要求-字段梳理 - 人工整理后_1024（诸葛）.xlsx'
DETAIL = '明细规则&字段_20261024（诸葛）.xlsx'
DETAIL_SHEET = '表格_20261024 (5)'
OVERVIEW_SHEET = '文件字段总览-修正版'
DOCUMENT_TYPES = {
    '授信使用申请书（中文）': 'DRAWDOWN_INSTRUCTION',
    '授信使用申请书（英文版）': 'DRAWDOWN_INSTRUCTION',
    '授信使用申请书（提款指令）': 'DRAWDOWN_INSTRUCTION',
    '贷款合同/授信函（FOL）': 'FACILITY_LETTER',
    '支付指令': 'PAYMENT_INSTRUCTION',
    '支付指令（境外汇款申请书）': 'PAYMENT_INSTRUCTION',
    '商业合同': 'COMMERCIAL_CONTRACT', '商业订单': 'COMMERCIAL_ORDER',
    '形式发票': 'PROFORMA_INVOICE', '运单': 'WAYBILL', '报关单': 'CUSTOMS_DECLARATION',
}


def read_sheet(path, sheet, width):
    import openpyxl  # Source-maintenance tool only, never required at runtime.
    workbook = openpyxl.load_workbook(path, read_only=True, data_only=False)
    try:
        return [(row, {chr(65 + col): value for col, value in enumerate(values)})
                for row, values in enumerate(workbook[sheet].iter_rows(
                    max_col=width, values_only=True), 1) if any(v is not None for v in values)]
    finally:
        workbook.close()


def build_context(shared):
    sources = {name: {'sha256': hashlib.sha256((shared / name).read_bytes()).hexdigest()}
               for name in (IDENTIFICATION, OVERVIEW)}
    documents = {}
    for sheet in ('授信使用申请书（中文）', '授信使用申请书（英文版）', '支付指令',
                  '商业合同', '形式发票', '运单', '报关单'):
        rows = read_sheet(shared / IDENTIFICATION, sheet, 3)
        documents.setdefault(DOCUMENT_TYPES[sheet], []).append({
            'source_workbook': IDENTIFICATION, 'source_sha256': sources[IDENTIFICATION]['sha256'],
            'source_sheet': sheet, 'column_headers': rows[0][1],
            'rows': [{'source_row': row, 'source_cells': cells} for row, cells in rows[1:]]})
    rows = read_sheet(shared / OVERVIEW, OVERVIEW_SHEET, 4)
    grouped, document_type = {}, None
    for row, cells in rows[1:]:
        if cells['B'] is not None:
            document_type = DOCUMENT_TYPES[cells['B']]
        # Group blank continuation rows without filling their original cells.
        grouped.setdefault(document_type, []).append({'source_row': row, 'source_cells': cells})
    for document_type, entries in grouped.items():
        documents.setdefault(document_type, []).append({
            'source_workbook': OVERVIEW, 'source_sha256': sources[OVERVIEW]['sha256'],
            'source_sheet': OVERVIEW_SHEET, 'column_headers': rows[0][1], 'rows': entries})
    return {'sources': sources, 'documents': documents}


def refresh(shared, repository):
    artifact = build_context(shared)
    output = repository / 'database/material/field_source_context.json'
    output.write_text(json.dumps(artifact, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    mapping_path = repository / 'docs/integration/第八套规则到网站finding映射-20261026.json'
    mapping = json.loads(mapping_path.read_text(encoding='utf-8'))
    rows = dict(read_sheet(shared / DETAIL, DETAIL_SHEET, 7))
    for entry in mapping['mapping']:
        entry['source_sheet'] = DETAIL_SHEET
        entry['source_cells'] = rows[entry['source_row']]
    mapping_path.write_text(json.dumps(mapping, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('shared_directory', type=Path)
    parser.add_argument('--repository', type=Path, default=Path(__file__).resolve().parents[3])
    args = parser.parse_args()
    refresh(args.shared_directory, args.repository)
