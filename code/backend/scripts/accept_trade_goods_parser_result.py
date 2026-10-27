"""Replay a real contract/invoice pair into isolated, receipt-bound review APIs.

No inference, gold values, field corrections or fabricated missing documents.
Task-level borrower/amount are labelled test metadata, not verified drawdown facts.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import copy
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import uuid
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models
from app.business_review.contracts import Snapshot
from app.business_review.durability import implementation_digest
from app.business_review.storage import BusinessReviewRun
from app.database import Base, get_db
from app.main import app
from app.parsing.jobs import save_completed
from app.security import create_access_token
from evaluate_parser import implementation_hash
from accept_business_review_parser_result import require, validate_receipt_sources


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-root', required=True)
    parser.add_argument('--contract-result', required=True)
    parser.add_argument('--invoice-result', required=True)
    parser.add_argument('--output-dir', required=True)
    args = parser.parse_args()
    backend = Path(__file__).resolve().parents[1]
    output = Path(args.output_dir).resolve()
    assert output.is_relative_to((backend / 'uploads').resolve()), 'Output must stay in ignored uploads'
    assert not output.exists(), 'Keep prior acceptance evidence; choose a new output directory'
    source_root = Path(args.source_root).resolve()
    parser_before, review_before = implementation_hash(), implementation_digest()
    documents, inputs = [], []
    for kind, filename in [('COMMERCIAL_CONTRACT', args.contract_result), ('PROFORMA_INVOICE', args.invoice_result)]:
        path = Path(filename).resolve()
        raw = json.loads(path.read_text(encoding='utf-8'))
        assert raw['type_code'] == kind
        source = (source_root / raw['source_filename']).resolve()
        assert source.is_relative_to(source_root) and source.is_file()
        assert hashlib.sha256(source.read_bytes()).hexdigest() == raw['source_sha256']
        field = next(f for f in raw['fields'] if f['key'] == 'line_items')
        assert field['status'] == 'accepted' and len(field['value']) > 1
        documents.append(copy.deepcopy(raw))
        inputs.append(dict(type_code=kind, result_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                           source_sha256=raw['source_sha256']))
    with tempfile.TemporaryDirectory(prefix='trade-goods-parser-api-') as temp, ExitStack() as stack:
        private = Path(temp)
        uploads = private / 'uploads'
        batch = uuid.uuid4().hex
        folder = uploads / batch
        folder.mkdir(parents=True)
        for index, doc in enumerate(documents):
            doc.update(doc_code=doc['type_code'] + '-01', pdf_file=f'uploads/{batch}/{index}.pdf')
            shutil.copyfile(source_root / doc['source_filename'], folder / f'{index}.pdf')
        engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
        stack.callback(engine.dispose)
        Base.metadata.create_all(engine)
        sessions = sessionmaker(bind=engine)
        def dependency():
            with sessions() as db:
                yield db
        previous = app.dependency_overrides.copy()
        def restore():
            app.dependency_overrides.clear()
            app.dependency_overrides.update(previous)
        stack.callback(restore)
        app.dependency_overrides[get_db] = dependency
        for target, value in [('app.config.UPLOAD_DIR', uploads), ('app.routers.files.UPLOAD_DIR', uploads),
                              ('app.parsing.jobs.DATA_DIR', private / 'runs')]:
            stack.enter_context(patch(target, value))
        stack.enter_context(patch.dict('os.environ', {'BUSINESS_REVIEW_LLM_ENABLED': 'false'}))
        with sessions() as db:
            for name, role in [('goods-owner', models.Role.OPERATOR), ('goods-reviewer', models.Role.REVIEWER)]:
                db.add(models.User(username=name, display_name='隔离商品行验收', hashed_password='unused', role=role))
            db.commit()
            owner_id = db.query(models.User).filter_by(username='goods-owner').one().id
        (folder / '.owner.json').write_text(json.dumps({'owner_id': owner_id}), encoding='utf-8')
        client = TestClient(app)  # No lifespan against deployment database.
        stack.callback(client.close)
        owner = {'Authorization': 'Bearer ' + create_access_token('goods-owner', 'operator')}
        reviewer = {'Authorization': 'Bearer ' + create_access_token('goods-reviewer', 'reviewer')}
        receipt = save_completed({'documents': documents}, owner_id)
        invoice_fields = {f['key']: f for f in documents[1]['fields']}
        task = require(client.post('/api/tasks', headers=owner, json=dict(
            borrower='隔离商品行测试（未认定实际借款人或提款金额）',
            drawdown_currency=invoice_fields['currency']['value'], drawdown_amount=invoice_fields['amount']['value'],
            documents=[dict(doc_code=d['doc_code'], type_code=d['type_code'], pdf_file=d['pdf_file'],
                            parse_run_id=receipt['parse_run_id'], fields={f['key']: f['value'] for f in d['fields']})
                       for d in documents])), 201)
        base = '/api/tasks/' + task['task_code']
        detail = require(client.get(base, headers=owner))
        stored = {d['doc_code']: d for d in detail['documents']}
        for doc in documents:
            for field in doc['fields']:
                actual = stored[doc['doc_code']]['fields']
                assert actual[field['key']] == field['value']
                assert actual['_parsing']['fields'][field['key']]['machine'] == field
        review = require(client.post(base + '/business-review/run', headers=reviewer))
        assert review['status'] == 'completed' and not review['stale']
        assert not review['report']['ready_to_complete']
        with sessions() as db:
            snapshot = Snapshot.model_validate(db.get(BusinessReviewRun, review['id']).snapshot)
            assert not snapshot.allow_gold
            scalars, source_parts = validate_receipt_sources(snapshot, documents)
        projections = []
        for doc, original in zip(snapshot.documents, documents):
            assert doc.doc_code == original['doc_code']
            meta = doc.fields['_goods_quantity']
            original_rows = next(f for f in original['fields'] if f['key'] == 'line_items')['value']
            assert meta['status'] == 'ready' and meta['collection'] == original_rows
            assert [row['value'] for row in meta['rows']] == original_rows
            projections.append(dict(type_code=doc.type_code, status=meta['status'], rows=len(original_rows),
                row_amount_sum=format(sum(Decimal(r['amount']) for r in original_rows), 'f'),
                row_quantity_sum=format(sum(Decimal(r['quantity']) for r in original_rows), 'f'),
                printed_amount=doc.fields['amount'], printed_quantity=doc.fields['quantity']))
        assert source_parts > 0
        quantity = [f for f in review['report']['findings'] if f['rule_id'] == 'T09']
        assert quantity and all(f['status'] == 'pending' for f in quantity)
        assert all('contract_no' in f['reason'] for f in quantity), 'Unlinked trade must stop before row comparison'
        assert not any(':item:' in f['id'] for f in quantity)
        assert require(client.post(base + '/business-review/run', headers=reviewer))['id'] == review['id']
        require(client.post(base + '/complete', headers=reviewer, json={'comment': '未关联交易与缺材料不能完成'}), 409)
        report = dict(scope='两份实际冻结解析响应进入隔离审核API；不是完整第六套、推理或浏览器验收',
            parser_implementation_sha256=parser_before, review_implementation_sha256=review_before,
            inputs=inputs, projections=projections, verified_scalar_sources=scalars, verified_row_source_parts=source_parts,
            quantity_findings=quantity, counts=review['report']['counts'], gold_enabled=False,
            field_corrections_applied=False, external_models_enabled=False, completion_blocked=True,
            row_quantity_comparison_executed=False, business_total_consistency_rule_executed=False,
            test_task_metadata='以发票金额创建隔离任务；不认定实际提款事实')
    assert parser_before == implementation_hash() and review_before == implementation_digest(), 'Implementation changed during acceptance'
    report['temporary_database_uploads_receipts_removed'] = not private.exists()
    assert report['temporary_database_uploads_receipts_removed']
    output.mkdir(parents=True)
    (output / 'summary.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    (output / 'review.json').write_text(json.dumps(review, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
