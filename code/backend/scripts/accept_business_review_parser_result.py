"""Exercise real parser responses through isolated task/review APIs.

No OCR inference is performed. Raw PDFs, parser receipts, SQLite and credentials
exist only in a temporary directory. Reports go to the ignored uploads folder.
An optional explicit reviewer correction is a separate, labelled acceptance step.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import ExitStack
import copy
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time
import uuid
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models
from app.business_review.contracts import Snapshot
from app.business_review.dataset import gold_snapshot
from app.business_review.durability import implementation_digest
from app.business_review.rules import identifier
from app.business_review.storage import BusinessReviewRun
from app.database import Base, get_db
from app.main import app
from app.parsing.jobs import save_completed
from app.parsing.normalization import equivalent
from app.security import create_access_token


def require(response, status=200):
    assert response.status_code == status, (response.status_code, response.text)
    return response.json()


def score_annotated_facts(pack, docs, findings):
    """Compare predictions with independent gold; never put gold into the task.

    The existing goods label is partial, not a full transcription. Exclude it
    explicitly instead of counting a longer/shorter description as an OCR error.
    Unknown and wrong accepted values are separate; this is a limited field set.
    """
    actual = {d['type_code']: {f['key']: f for f in d['fields']} for d in docs}
    rows = []
    for doc in gold_snapshot(pack).documents:
        for key, expected in doc.fields.items():
            if key == 'goods_or_service':
                continue
            field = actual.get(doc.type_code, {}).get(key, {})
            accepted = field.get('status') == 'accepted'
            equal = (identifier(field.get('value')) == identifier(expected)
                     if key.endswith('_no') else equivalent(field.get('value'), expected))
            outcome = 'correct' if accepted and equal else 'wrong_accepted' if accepted else 'unresolved'
            rows.append(dict(type_code=doc.type_code, field=key, expected=expected,
                             actual=field.get('value'), parser_status=field.get('status'), outcome=outcome))
    checks = []
    def verified(kind, *keys):
        return all(any(r['type_code'] == kind and r['field'] == key and r['outcome'] == 'correct'
                       for r in rows) for key in keys)
    def check(rule_id, status, *, doc_type=None):
        target = next(d['doc_code'] for d in docs if d['type_code'] == doc_type) if doc_type else None
        finding = next(f for f in findings if f['rule_id'] == rule_id and
                       (target is None or f['id'].endswith(':' + target)))
        checks.append(dict(rule_id=rule_id, doc_type=doc_type, expected=status, actual=finding['status']))
        assert finding['status'] == status, checks[-1]
        return finding
    if all(verified(k, 'currency', 'amount') for k in ('DRAWDOWN_INSTRUCTION', 'PAYMENT_INSTRUCTION')):
        check('B01', 'fail')
    if (verified('COMMERCIAL_CONTRACT', 'seller') and verified('PROFORMA_INVOICE', 'seller')
            and verified('PAYMENT_INSTRUCTION', 'payee')):
        # The 27-fact gold does not annotate waybill/order sellers. It cannot
        # justify a full T05 pass on the three core party facts alone.
        supports=[d for d in docs if d['type_code'] in {'COMMERCIAL_ORDER','WAYBILL'}]
        fields=[next((f for f in d['fields'] if f['key']=='seller'),{}) for d in supports]
        if any(f.get('status')!='accepted' or not isinstance(f.get('value'),str) or not f['value'].strip() for f in fields):
            check('T05','pending')
        else:
            seller=next(r['expected'] for r in rows if r['type_code']=='COMMERCIAL_CONTRACT' and r['field']=='seller')
            if all(f['value']==seller for f in fields):
                finding=check('T05','pass')
                refs={e['ref'] for e in finding['evidence']}
                assert all(d['doc_code']+'.seller' in refs for d in supports)
    if verified('COMMERCIAL_CONTRACT', 'contract_no'):
        for kind in ('PROFORMA_INVOICE', 'CUSTOMS_DECLARATION'):
            if verified(kind, 'contract_no'):
                check('T01', 'fail' if pack == '10' else 'pass', doc_type=kind)
    if pack == '9' and all(verified(k, 'unit_price', 'price_unit', 'currency')
                           for k in ('COMMERCIAL_CONTRACT', 'PROFORMA_INVOICE')):
        price = check('T10', 'pending')
        assert '5000' in price['reason'] and '4903.11' in price['reason'], price
    return dict(scope='独立人工标注的27个数值/编号/主体等事实；不代表全部字段质量',
                excluded_partial_descriptions=2, counts=dict(Counter(r['outcome'] for r in rows)),
                facts=rows, business_expectations_checked=checks)


def score_source_observations(pack, docs):
    """Visible clause transcription and safe missing-identity handling only."""
    path=Path(__file__).resolve().parents[1]/'tests/fixtures/business-review/source_observations.json'
    annotations=json.loads(path.read_text(encoding='utf-8'))
    ct=next(d for d in docs if d['type_code']=='COMMERCIAL_CONTRACT')
    dd=next(d for d in docs if d['type_code']=='DRAWDOWN_INSTRUCTION')
    assert ct['source_sha256']==annotations['contracts'][pack]['sha256']
    assert ct['page_count']==annotations['contracts'][pack]['page_count']
    assert dd['source_sha256']==annotations['shared_drawdown']['sha256']
    assert dd['page_count']==annotations['shared_drawdown']['page_count']
    expected=annotations['contract_payment_clause']['expected_value']
    clause=next(f for f in ct['fields'] if f['key']=='payment_terms')
    clause_outcome='correct' if clause['status']=='accepted' and equivalent(clause['value'],expected) else 'wrong_accepted' if clause['status']=='accepted' else 'unresolved'
    unsafe=[]
    for key in annotations['shared_drawdown']['must_remain_unresolved_fields']:
        field=next(f for f in dd['fields'] if f['key']==key)
        if field['status']=='accepted' or field['value'] is not None:unsafe.append(key)
    assert clause_outcome!='wrong_accepted','Visible payment clause was accepted incorrectly'
    assert not unsafe,'A legal borrower cannot be manufactured from an unidentified original'
    payment = next(d for d in docs if d['type_code'] == 'PAYMENT_INSTRUCTION')
    payment_date = next(f for f in payment['fields'] if f['key'] == 'payment_date')
    return dict(scope='Visible payment line and original missing-borrower safety; not full contract or legal accuracy',
        annotation_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        visible_payment_clause=clause_outcome,missing_borrower_safely_unresolved=not unsafe,
        reverse_terms_supplied=False,
        actual_payment_date_not_resolved=(payment_date['status'] != 'accepted' or payment_date['value'] is None),
        payment_date_prediction=dict(status=payment_date['status'], value=payment_date['value']),
        payment_date_independently_validated=False)


def validate_receipt_sources(snapshot, documents):
    """Count scalar fields and row source parts separately, bound to raw receipts."""
    raw = {d['doc_code']: d for d in documents}
    scalars = parts = 0
    for doc in snapshot.documents:
        assert doc.file_sha256
        fields = {f['key']: f for f in raw[doc.doc_code]['fields']}
        for key, evidence in doc.sources.items():
            assert evidence.verification not in ('gold_manual', 'reviewer')
            if evidence.verification != 'ocr':
                continue
            assert evidence.usable() and evidence.value == doc.fields[key]
            row = re.fullmatch(r'_records\.(\w+)\[(\d+)\]\.(\w+):(\d+)', key)
            if not row:
                assert fields[key]['status'] == 'accepted' and fields[key]['value'] == evidence.value
                scalars += 1
                continue
            collection, index, column, part = row.groups()
            field = fields[collection]
            assert field['status'] == 'accepted' and field['value'] == doc.fields[collection]
            record = field['row_results'][int(index)]
            assert record['status'] == 'accepted' and not record.get('issues')
            cell = record['cells'][column]
            assert not cell.get('issues') and cell['value'] == evidence.value
            source = cell['sources'][int(part)]
            assert (source['page'], source['bbox'], source['text'], source['score']) == (
                evidence.page, evidence.bbox, evidence.quote, evidence.confidence)
            parts += 1
    return scalars, parts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-root', required=True)
    parser.add_argument('--results', default='parser_data/evaluation/set8')
    parser.add_argument('--output-dir', default='uploads/business-review-real/set8')
    parser.add_argument('--pack', choices=['8', '9', '10'], help='Score independent annotated facts without injecting them')
    parser.add_argument('--live-llm',action='store_true',help='Call the configured authorized shared runtime for complete semantic facts; default is offline')
    parser.add_argument('--retry-pending', action='store_true', help='Exercise explicit same-input retry and archived report API')
    parser.add_argument('--recover-persisted-result',action='store_true',
        help='Inject a lost final DB result and recover from the durable graph checkpoint; not a real process kill')
    parser.add_argument('--reviewed-payment-amount', help='Independently read value; not a parser prediction')
    parser.add_argument('--review-note')
    parser.add_argument('--review-quote')
    args = parser.parse_args()
    if args.reviewed_payment_amount and (not args.review_note or not args.review_quote):
        parser.error('An explicit review note and original quote are required for correction')
    run_path = Path(args.results) / 'run.json'
    raw = json.loads(run_path.read_text(encoding='utf-8'))
    assert not raw.get('implementation_changed_during_run'), 'Parser changed during inference; rerun baseline'
    docs = copy.deepcopy(raw['documents'])
    assert len(docs) == 7, 'This acceptance expects one complete seven-document pack'
    source_root = Path(args.source_root).resolve()
    out = Path(args.output_dir).resolve()
    # Acceptance artefacts contain business facts and must remain under ignored uploads.
    uploads_root = (Path(__file__).resolve().parents[1] / 'uploads').resolve()
    assert out.is_relative_to(uploads_root), 'Output must stay under backend/uploads'
    out.mkdir(parents=True, exist_ok=True)
    summary = dict(scope='真实解析响应重放→隔离业务审核API；不是新OCR推理或浏览器验收',
                   review_implementation_sha256=implementation_digest(),
                   parser_result_sha256=hashlib.sha256(run_path.read_bytes()).hexdigest(),
                   parser_implementation_sha256=raw.get('implementation_sha256'),
                   documents=7, pages=sum(d.get('page_count', 0) for d in docs),
                   parser_status_counts=dict(Counter(f['status'] for d in docs for f in d['fields'])),
                   external_models_enabled=args.live_llm)
    if raw.get('assembled_from_real_runs'):
        summary['parser_assembly']={key:raw[key] for key in ('assembly_schema_version','assembly_note',
            'component_runs','document_origins','new_ocr_calls','new_semantic_calls')}
    model_calls=[]
    with tempfile.TemporaryDirectory(prefix='business-real-acceptance-') as temp, ExitStack() as stack:
        private = Path(temp)
        uploads = private / 'uploads'
        batch = uuid.uuid4().hex
        folder = uploads / batch
        folder.mkdir(parents=True)
        sequence = Counter()
        for index, doc in enumerate(docs, 1):
            source = (source_root / doc['source_filename']).resolve()
            assert source.is_relative_to(source_root) and source.is_file()
            assert hashlib.sha256(source.read_bytes()).hexdigest() == doc['source_sha256']
            sequence[doc['type_code']] += 1
            doc['doc_code'] = f"{doc['type_code']}-{sequence[doc['type_code']]:02d}"
            shutil.copyfile(source, folder / f'{index}.pdf')
            doc['pdf_file'] = f'uploads/{batch}/{index}.pdf'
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
        stack.enter_context(patch.dict('os.environ', {'BUSINESS_REVIEW_LLM_ENABLED': 'true' if args.live_llm else 'false'}))
        if args.live_llm:
            from app.assistant_execution import execute_events as original_execute
            from app.business_review.llm import SharedAIJudgment
            from app.config import settings
            from app.assistant_readiness import runtime_readiness
            import asyncio
            import httpx
            async def check_runtime():
                async with httpx.AsyncClient(timeout=5) as client:
                    return await runtime_readiness(client,settings.ASSISTANT_RUNTIME_URL,settings.ASSISTANT_RUNTIME_TOKEN)
            readiness=asyncio.run(check_runtime())
            assert readiness['ready'],'Authorized shared runtime must be ready before live acceptance'
            summary['runtime']={key:readiness.get(key) for key in ('ready','code','model')}
            model_outputs=[]
            async def observed_execute(*arguments,**options):
                async for event in original_execute(*arguments,**options):
                    if event.get('event') in {'assistant_result','warning','step','tool'}:
                        # Contains business text: keep only in the ignored result directory.
                        model_outputs.append(event)
                        (out/'live-model-output.json').write_text(json.dumps(model_outputs,ensure_ascii=False,indent=2),encoding='utf-8')
                    yield event
            stack.enter_context(patch('app.assistant_execution.execute_events',observed_execute))
            original_judge=SharedAIJudgment.judge
            async def observed_judge(provider,snapshot,finding):
                began=time.monotonic()
                record=dict(rule_id=finding.rule_id,finding_id=finding.id)
                model_calls.append(record)
                try:
                    answer=await original_judge(provider,snapshot,finding)
                    record.update(validated_answer=answer is not None,status=answer.status if answer else None,
                        model_version=answer.model_version if answer else None)
                    return answer
                except Exception as exc:
                    record.update(validated_answer=False,error_type=type(exc).__name__)
                    raise
                finally:record['seconds']=round(time.monotonic()-began,3)
            stack.enter_context(patch.object(SharedAIJudgment,'judge',observed_judge))
        with sessions() as db:
            for name, role in [('accept-owner', models.Role.OPERATOR), ('accept-reviewer', models.Role.REVIEWER)]:
                db.add(models.User(username=name, display_name=name, hashed_password='unused', role=role))
            db.commit()
            owner = db.query(models.User).filter_by(username='accept-owner').one().id
        (folder / '.owner.json').write_text(json.dumps({'owner_id': owner}), encoding='utf-8')
        # Do not enter TestClient lifespan: it initializes the deployment database.
        client = TestClient(app)
        stack.callback(client.close)
        owner_headers = {'Authorization': 'Bearer ' + create_access_token('accept-owner', 'operator')}
        reviewer_headers = {'Authorization': 'Bearer ' + create_access_token('accept-reviewer', 'reviewer')}
        receipt = save_completed({'documents': docs}, owner)
        drawdown = next(d for d in docs if d['type_code'] == 'DRAWDOWN_INSTRUCTION')
        values = {f['key']: f['value'] for f in drawdown['fields'] if f['status'] == 'accepted'}
        task = require(client.post('/api/tasks', headers=owner_headers, json=dict(
            borrower=values.get('borrower') if isinstance(values.get('borrower'),str) and values['borrower'].strip() else '隔离验收任务（法定借款主体仍待核实）',
            drawdown_currency=values['currency'], drawdown_amount=values['amount'],
            documents=[dict(doc_code=d['doc_code'], type_code=d['type_code'], pdf_file=d['pdf_file'],
                            parse_run_id=receipt['parse_run_id'],
                            fields={f['key']: f['value'] for f in d['fields']}) for d in docs])), 201)
        base = '/api/tasks/' + task['task_code']
        require(client.post(base + '/complete', headers=reviewer_headers, json={'comment': '未审核不得完成'}), 409)
        baseline = require(client.post(base + '/business-review/run', headers=reviewer_headers))
        assert baseline['status'] == 'completed' and not baseline['stale']
        assert not baseline['report']['ready_to_complete']
        with sessions() as db:
            persisted = db.get(BusinessReviewRun, baseline['id'])
            snapshot = Snapshot.model_validate(persisted.snapshot)
            assert not snapshot.allow_gold
            verified, row_parts = validate_receipt_sources(snapshot, docs)
            summary['verified_row_source_parts'] = row_parts
            assert verified > 0
            if snapshot.facility_assessment is not None:
                summary['facility_assessment']=snapshot.facility_assessment.model_dump(mode='json',exclude={'evidence'})
        repeated = require(client.post(base + '/business-review/run', headers=reviewer_headers))
        assert repeated['id'] == baseline['id']
        require(client.post(base + '/complete', headers=reviewer_headers, json={'comment': '未决项不能放行'}), 409)
        findings = baseline['report']['findings']
        payment = next(d for d in docs if d['type_code'] == 'PAYMENT_INSTRUCTION')
        payment_amount = next(f for f in payment['fields'] if f['key'] == 'amount')
        coverage = next(f for f in findings if f['rule_id'] == 'B01')
        if payment_amount['status'] != 'accepted':
            assert coverage['status'] == 'pending', 'Unresolved OCR must not become a manual-gold verdict'
        summary.update(verified_ocr_fields=verified, counts=baseline['report']['counts'],
                       ruleset=baseline['report']['ruleset'],
                       payment_coverage_status=coverage['status'], gold_enabled=False,
                       source_hashes_verified=True, idempotency_verified=True, completion_blocked=True)
        (out / 'baseline.json').write_text(json.dumps(baseline, ensure_ascii=False, indent=2), encoding='utf-8')
        if args.pack:
            scores = score_annotated_facts(args.pack, docs, findings)
            (out / 'annotated-fact-scores.json').write_text(json.dumps(scores, ensure_ascii=False, indent=2), encoding='utf-8')
            summary['annotated_fact_scores'] = {k: v for k, v in scores.items() if k != 'facts'}
            observations=score_source_observations(args.pack,docs)
            summary['source_observation_checks']=observations
            (out/'source-observation-checks.json').write_text(json.dumps(observations,ensure_ascii=False,indent=2),encoding='utf-8')
        if args.recover_persisted_result:
            # Fault injection only in this temporary DB, after a real graph run.
            # The separate subprocess test covers an actual os._exit mid-graph.
            with sessions() as db:
                row=db.get(BusinessReviewRun,baseline['id'])
                row.report=None;row.status='running'
                db.get(models.ReviewTask,row.task_id).status=models.TaskStatus.AI_REVIEWING
                db.commit()
            with patch('app.business_review.graph.evaluate',side_effect=AssertionError('Completed rules must not rerun')):
                recovered=require(client.post(base+'/business-review/recover',headers=reviewer_headers,json=dict(
                    input_digest=baseline['input_digest'],revision=baseline['revision'],mode='resume',
                    reason='隔离故障注入：检查点完成但最终结果未写回，验证恢复原报告')))
            assert recovered['status']=='completed' and recovered['revision']==baseline['revision']
            assert recovered['report']==baseline['report']
            audits=require(client.get(base+'/business-review/audit',headers=reviewer_headers))
            assert any(a['kind']=='recovery_requested' and a['data']['mode']=='resume' for a in audits)
            require(client.post(base+'/complete',headers=reviewer_headers,json={'comment':'恢复后仍有阻断不能完成'}),409)
            summary['durable_recovery']=dict(scope='临时库故障注入，非本套材料进程强杀',
                report_exactly_preserved=True,completed_rules_not_repeated=True,audit_verified=True,
                revision=recovered['revision'],completion_blocked=True)
            (out/'recovered.json').write_text(json.dumps(recovered,ensure_ascii=False,indent=2),encoding='utf-8')
        if args.retry_pending:
            previous=baseline
            baseline=require(client.post(base+'/business-review/retry',headers=reviewer_headers,json=dict(
                input_digest=previous['input_digest'],revision=previous['revision'],
                reason='隔离验收重试同一材料未决项，验证结论保留与历史追溯')))
            assert baseline['status']=='completed' and baseline['revision']==previous['revision']+1
            fixed={f['id']:f for f in previous['report']['findings'] if f['status']!='pending'}
            current={f['id']:f for f in baseline['report']['findings']}
            assert all(current[k]==v for k,v in fixed.items())
            audits=require(client.get(base+'/business-review/audit',headers=reviewer_headers))
            archive=next(a for a in audits if a['kind']=='retry_started')
            assert archive['data']['previous_report']==previous['report']
            require(client.post(base+'/complete',headers=reviewer_headers,json={'comment':'重试后仍有未决项不能完成'}),409)
            summary['explicit_pending_retry']=dict(previous_report_archived=True,resolved_findings_preserved=True,
                revision=baseline['revision'],counts=baseline['report']['counts'],completion_blocked=True)
            (out/'retry.json').write_text(json.dumps(baseline,ensure_ascii=False,indent=2),encoding='utf-8')
        if args.reviewed_payment_amount:
            correction = require(client.post(base + '/business-review/correct', headers=reviewer_headers, json=dict(
                input_digest=baseline['input_digest'], doc_code=payment['doc_code'], field='amount',
                value=args.reviewed_payment_amount, page=1, quote=args.review_quote, reason=args.review_note)))
            assert correction['requires_rerun']
            stale = require(client.get(base + '/business-review', headers=reviewer_headers))
            assert stale['stale'] and stale['current_input_digest'] != baseline['input_digest']
            corrected = require(client.post(base + '/business-review/run', headers=reviewer_headers))
            assert corrected['input_digest'] != baseline['input_digest']
            coverage = next(f for f in corrected['report']['findings'] if f['rule_id'] == 'B01')
            assert coverage['status'] == 'fail', 'Reviewed payment must expose the known funding shortfall'
            audit = require(client.get(base + '/business-review/audit', headers=reviewer_headers))
            assert any(a['kind'] == 'field_correction' for a in audit)
            require(client.post(base + '/complete', headers=reviewer_headers, json={'comment': '资金差异不能完成'}), 409)
            summary['explicit_reviewer_correction'] = dict(scope='工程核读后的审核员角色模拟，非机器识别',
                stale_version_blocked=True, audit_verified=True, payment_coverage_status=coverage['status'],
                counts=corrected['report']['counts'], completion_blocked=True)
            (out / 'reviewer-corrected.json').write_text(json.dumps(corrected, ensure_ascii=False, indent=2), encoding='utf-8')
    if args.live_llm:summary['live_model_calls']=model_calls
    (out / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if args.pack:
        assert not scores['counts'].get('wrong_accepted'), 'Wrong accepted field(s); inspect annotated-fact-scores.json'


if __name__ == '__main__':
    main()
