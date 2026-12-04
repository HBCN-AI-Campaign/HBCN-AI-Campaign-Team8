"""Conversation files and trusted spreadsheet operations; AI supplies mappings."""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import re
import uuid
import zipfile
from pathlib import Path

from fastapi import HTTPException
from jose import jwt
from openpyxl import load_workbook
from openpyxl.cell.cell import MergedCell
from openpyxl.workbook.properties import CalcProperties
from openpyxl.utils.cell import coordinate_to_tuple
from openpyxl.utils.exceptions import IllegalCharacterError

from .assistant_models import AssistantEvent, AssistantRun
from .config import UPLOAD_DIR, settings

WORKSPACE_ROOT = UPLOAD_DIR / 'assistant-workspace'
MAX_FILE_BYTES = 20 * 1024 * 1024
SUPPORTED = {'.xlsx', '.csv', '.txt', '.json', '.pdf'}


def file_list(db, session_id: int) -> list[dict]:
    rows = db.query(AssistantEvent).filter_by(session_id=session_id).order_by(AssistantEvent.id).all()
    return [row.payload['file'] for row in rows if row.payload.get('event') == 'workspace_file']


def file_path(session_id: int, file_id: str) -> Path:
    if not re.fullmatch(r'[a-f0-9]{32}', file_id):
        raise HTTPException(404, '附件不存在')
    return WORKSPACE_ROOT / str(session_id) / file_id


def find_file(db, session_id: int, file_id: str) -> tuple[dict, Path]:
    record = next((item for item in file_list(db, session_id) if item['id'] == file_id), None)
    path = file_path(session_id, file_id)
    if not record or not path.is_file():
        raise HTTPException(404, '附件不存在或原件已不可用')
    return record, path


def open_excel(data: bytes):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if sum(item.file_size for item in archive.infolist()) > 100 * 1024 * 1024:
                raise ValueError('Excel 解压后超过 100 MB，请拆分文件')
            if any(name.startswith(('xl/drawings/', 'xl/activeX/', 'xl/embeddings/'))
                   or name.endswith('vbaProject.bin') for name in archive.namelist()):
                raise ValueError('当前填表支持普通 XLSX；此文件含绘图、宏或嵌入对象，尚不能保证完整保留')
        return load_workbook(io.BytesIO(data), data_only=False, keep_links=True)
    except (zipfile.BadZipFile, KeyError) as exc:
        raise ValueError('文件不是有效的 XLSX 工作簿') from exc


def save_file(db, session_id: int, user_id: int, name: str, data: bytes,
              *, kind='input', run_id=None, parent_id=None, receipt=None) -> dict:
    name = name.replace('\\', '/').rsplit('/', 1)[-1].strip()[:180]
    if not name or Path(name).suffix.lower() not in SUPPORTED:
        raise HTTPException(422, '支持 XLSX、CSV、TXT、JSON、PDF 文件')
    if not data or len(data) > MAX_FILE_BYTES:
        raise HTTPException(413, '文件为空或超过 20 MB')
    if name.lower().endswith('.xlsx'):
        try:
            workbook = open_excel(data)
            workbook.close()
        except Exception as exc:
            raise HTTPException(422, str(exc) if isinstance(exc, ValueError) else '无法读取此 XLSX 文件') from exc
    file_id = uuid.uuid4().hex
    path = file_path(session_id, file_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    record = {'id': file_id, 'name': name, 'kind': kind, 'size': len(data),
              'sha256': hashlib.sha256(data).hexdigest(), 'user_id': user_id,
              'created_at': dt.datetime.now(dt.timezone.utc).isoformat(),
              'run_id': run_id, 'parent_id': parent_id, 'receipt': receipt}
    try:
        db.add(AssistantEvent(session_id=session_id, run_id=run_id,
                              payload={'event': 'workspace_file', 'file': record}))
        db.commit()
    except Exception:
        db.rollback()
        path.unlink(missing_ok=True)
        raise
    return record


def workspace_context(db, session_id: int, user_id: int, run_id: str | None, *, task_code: str | None = None) -> dict | None:
    files = file_list(db, session_id)
    if not run_id:
        return None
    run = db.get(AssistantRun, run_id)
    if not run or run.session_id != session_id or run.user_id != user_id or run.status != 'running':
        return None
    from . import models
    from .assistant_service import task_for_user
    session = db.get(models.AssistantSession, session_id)
    user = db.get(models.User, user_id)
    task = task_for_user(db, user, task_code or (session.task_code if session else None)) if user else None
    if not files and task is None:
        return None
    capability = jwt.encode({'aud': 'assistant-workspace', 'session_id': session_id,
                             'user_id': user_id, 'run_id': run.id, 'exp': run.expires_at},
                            settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)
    from .business_review.review_configuration import read_config
    config = read_config(task) if task else {}
    return {'url': settings.ASSISTANT_WORKSPACE_URL.rstrip('/') + '/execute', 'token': capability,
            'task_code': task.task_code if task else None, 'business_reader_protocol': 1,
            'assistant_fill_enabled': config.get('assistant_fill_enabled') is True and task is not None
                and user.role == models.Role.OPERATOR and task.submitted_by == user.id,
            'files': [{key: item[key] for key in ('id', 'name', 'kind', 'size')} for item in files]}


def json_value(value):
    return value.isoformat() if isinstance(value, (dt.datetime, dt.date, dt.time)) else value


def execute_operation(db, session, user, run_id: str, operation: dict) -> dict:
    # The trusted callback is the only place that restores aliases for a write.
    # Reads leave this boundary as the same case's privacy projection.
    from .assistant_collaboration import run_task_code
    from .assistant_service import task_for_user
    from .business_review.review_configuration import read_config
    from .privacy.projection import load_projection, project_workspace_result
    task = task_for_user(db, user, run_task_code(db, run_id, session))
    if task is not None and read_config(task).get('privacy_enabled') is True:
        operation = load_projection(run_id, task.task_code).transform(operation, restore=True)
    result = _execute_operation_raw(db, session, user, run_id, operation)
    sources = result.pop('_workspace_sources', [])
    if sources:
        result['workspace_evidence'] = _record_read_sources(db, session, user, run_id, task, sources)
    return project_workspace_result(db, session, user, run_id, result)



def _record_read_sources(db, session, user, run_id, task, sources):
    """Only the authorized reader can issue receipts; model input is never used."""
    run = db.get(AssistantRun, run_id)
    if (not run or run.session_id != session.id or run.user_id != user.id
            or run.status != 'running' or task is None):
        raise HTTPException(403, '读取回执不属于当前授权运行')
    events = []
    for source in sources:
        payload = {'event': 'workspace_evidence', 'version': 1, 'user_id': user.id,
                   'task_id': task.id, 'task_code': task.task_code, 'source': source}
        event = AssistantEvent(session_id=session.id, run_id=run_id, payload=payload)
        db.add(event)
        events.append(event)
    db.flush()
    receipts = [{'reference_id': f'W{event.id}',
                 **{key: event.payload['source'].get(key) for key in
                    ('id', 'document_id', 'doc_code', 'page', 'source_range')}} for event in events]
    db.commit()
    return receipts


def _execute_operation_raw(db, session, user, run_id: str, operation: dict) -> dict:
    action = operation.get('action')
    if action in {'fill_case_fields', 'undo_case_fields'}:
        from .assistant_field_writes import execute_field_write
        return execute_field_write(db, session, user, run_id, operation)
    if action == 'list_files':
        return {'files': [{key: item[key] for key in ('id', 'name', 'kind', 'size')}
                          for item in file_list(db, session.id)]}
    if action == 'read_business':
        from .assistant_business_reader import read_business
        from types import SimpleNamespace
        from .assistant_collaboration import run_task_code
        code = run_task_code(db, run_id, session)
        return read_business(db, SimpleNamespace(task_code=code), user, operation)
    record, path = find_file(db, session.id, str(operation.get('file_id', '')))
    if action == 'read_file':
        suffix = Path(record['name']).suffix.lower()
        start = max(0, int(operation.get('start', 0)))
        if suffix == '.xlsx':
            workbook = open_excel(path.read_bytes())
            try:
                sheet = workbook[operation['sheet']] if operation.get('sheet') else workbook.worksheets[0]
                column = max(0, int(operation.get('start_column', 0)))
                end = min(start + 50, sheet.max_row)
                end_column = min(column + 20, sheet.max_column)
                rows = [{'row': row[0].row, 'cells': {cell.coordinate: json_value(cell.value)
                         for cell in row if cell.value is not None},
                         'number_formats': {cell.coordinate: cell.number_format for cell in row
                                            if cell.number_format != 'General'}}
                        for row in sheet.iter_rows(min_row=start + 1, max_row=end,
                                                   min_col=column + 1, max_col=end_column)] if end > start and end_column > column else []
                return {'file_id': record['id'], 'sheets': [
                    {'name': item.title, 'rows': item.max_row, 'columns': item.max_column}
                    for item in workbook.worksheets], 'sheet': sheet.title, 'rows': rows,
                    'merged_ranges': [str(item) for item in sheet.merged_cells.ranges],
                    'named_ranges': [{'name': name, 'target': value.attr_text} for name, value in workbook.defined_names.items()],
                    'next_start': end if end < sheet.max_row else None,
                    'next_column': end_column if end_column < sheet.max_column else None,
                    'note': '公式为原始表达式，未计算；行按原坐标返回，空单元格省略。'}
            finally:
                workbook.close()
        if suffix == '.pdf':
            import pdfplumber
            with pdfplumber.open(path) as pdf:
                if start >= len(pdf.pages):
                    return {'pages': len(pdf.pages), 'text': '', 'next_start': None}
                text = pdf.pages[start].extract_text() or ''
                return {'page': start + 1, 'pages': len(pdf.pages), 'text': text,
                        'next_start': start + 1 if start + 1 < len(pdf.pages) else None,
                        'note': '仅提取文字层；扫描页无文字时需使用已有 OCR，不代表原件无内容。'}
        text = path.read_text(encoding='utf-8-sig')
        return {'text': text[start:start + 20000], 'total_chars': len(text),
                'next_start': start + 20000 if start + 20000 < len(text) else None}
    if action != 'fill_excel' or not record['name'].lower().endswith('.xlsx'):
        raise ValueError('不支持此操作；fill_excel 需要 XLSX 模板')
    edits = operation.get('edits')
    if not isinstance(edits, list) or not edits or len(edits) > 5000:
        raise ValueError('edits 应包含 1–5000 项单元格写入；大表可分批继续填写上次成品')
    workbook = open_excel(path.read_bytes())
    errors, written = [], []
    try:
        for edit in edits:
            try:
                address = str(edit.get('cell', '')).upper()
                if not re.fullmatch(r'[A-Z]{1,3}[1-9][0-9]{0,6}', address):
                    raise ValueError('单元格坐标无效')
                row, column = coordinate_to_tuple(address)
                if row > 1048576 or column > 16384:
                    raise ValueError('单元格超出 Excel 工作表范围')
                cell = workbook[edit['sheet']][address]
                if isinstance(cell, MergedCell):
                    raise ValueError('合并区域请写入左上角单元格')
                value = edit.get('value')
                if isinstance(value, (dict, list)):
                    raise ValueError('单元格值应为文本、数字、布尔值或 null')
                if isinstance(value, str) and len(value) > 32767:
                    raise ValueError('单元格文本超过 Excel 的 32767 字符上限')
                if edit.get('value_type') in ('date', 'datetime'):
                    parsed = (dt.date.fromisoformat(value) if edit['value_type'] == 'date'
                              else dt.datetime.fromisoformat(value))
                    if isinstance(parsed, dt.datetime) and parsed.tzinfo is not None:
                        raise ValueError('Excel 日期不支持时区，请先按业务口径换算为当地时间')
                    cell.value = parsed
                elif edit.get('formula'):
                    if not isinstance(value, str) or not value.startswith('='):
                        raise ValueError('公式必须以 = 开头')
                    cell.value = value
                else:
                    cell.value = value
                    if isinstance(value, str):
                        cell.data_type = 's'
                written.append({'sheet': edit['sheet'], 'cell': address, 'value': value,
                                'source': str(edit.get('source', '未标注来源'))})
            except (ValueError, KeyError, TypeError, AttributeError, IllegalCharacterError) as exc:
                errors.append({'edit': edit, 'reason': str(exc)})
        workbook.calculation = CalcProperties(fullCalcOnLoad=True)
        output = io.BytesIO()
        workbook.save(output)
    finally:
        workbook.close()
    name = str(operation.get('output_name') or Path(record['name']).stem + '-已填写.xlsx')
    if not name.lower().endswith('.xlsx'):
        name += '.xlsx'
    receipt = {'written': written, 'errors': errors, 'missing': operation.get('missing', []),
               'formula_note': '公式已保留；未运行 Excel 计算引擎，打开文件时请求重算。'}
    result = save_file(db, session.id, user.id, name, output.getvalue(), kind='output',
                       run_id=run_id, parent_id=record['id'], receipt=receipt)
    return {'file': {key: result[key] for key in ('id', 'name', 'kind', 'size')}, 'written_count': len(written), 'errors': errors,
            'missing': receipt['missing'], 'formula_note': receipt['formula_note']}
