"""Synthetic release/transport fixtures verify contracts, never model accuracy."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace

import httpx

from app.business_review.decision_service import load_release, configured_decision, SCHEMA
from app.business_review.contracts import RULESET_VERSION
from app.business_review.decision import accept_decision, semantic_refs
from app.business_review.graph import run_review
from app.business_review.rules import evaluate
from tests.test_business_review_payment_method import payment_snapshot


def digest(value):return hashlib.sha256(value.encode()).hexdigest()


def write_release(root, *, update=None, calibration_update=None, evaluation_update=None, predictions_update=None):
    """All approval/report data is invented for contract tests only."""
    model=digest('synthetic-model-not-for-production')
    predictions=dict(schema_version=1,model_sha256=model,ruleset=RULESET_VERSION,rows=[dict(family='evaluation-family',
        sample_sha256=digest('held-out-'+str(i)),rule_id='T13',expected='pass' if i<9 else 'fail',
        probabilities=[.95,.05]) for i in range(10)])
    if predictions_update:predictions_update(predictions)
    def save(name,obj):
        data=json.dumps(obj).encode();(root/name).write_bytes(data)
        return dict(path=name,sha256=hashlib.sha256(data).hexdigest())
    calibration=dict(schema_version=1,model_sha256=model,ruleset=RULESET_VERSION,method='sigmoid',
        training_families=['training-family'],calibration_families=['calibration-family'],
        training_sample_sha256=[digest('training')],calibration_sample_sha256=[digest('calibration')],
        reliability_report=save('reliability.json',{'scope':'synthetic fixture only; no calibration quality claim'}))
    evaluation=dict(schema_version=1,model_sha256=model,ruleset=RULESET_VERSION,evaluation_families=['evaluation-family'],
        accepted_classes=[dict(rule_id='T13',verdict='pass',accepted_at_threshold=.9,accepted_count=10,correct_count=9)],
        prediction_report=save('predictions.json',predictions))
    if calibration_update:calibration_update(calibration)
    if evaluation_update:evaluation_update(evaluation)
    release=dict(schema_version=1,origin='https://decision.internal',model_name='review',model_version='test-v1',
        model_sha256=model,input_schema=SCHEMA,ruleset=RULESET_VERSION,business_approved=True,approved_by='synthetic-test-reviewer',
        approval_reference='unit-test-only-not-real-approval',approved_rule_ids=['T13'],minimum_evaluation_families=1,
        calibration=save('calibration.json',calibration),evaluation=save('evaluation.json',evaluation))
    if update:update(release)
    path=root/'release.json';path.write_text(json.dumps(release),encoding='utf-8')
    return path


def online_snapshot(provider):
    s=payment_snapshot('T/T after shipment')
    s.allow_gold=False;s.decision_release_sha256=provider.fingerprint
    for doc in s.documents:
        doc.file_sha256=doc.file_sha256 or digest(doc.doc_code)
        for source in doc.sources.values():
            source.verification='reviewer' if source.field=='trade_terms_scope' else 'ocr'
            source.confidence=.99
    return s


class DecisionReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
    def tearDown(self):self.temp.cleanup()

    def test_loads_actual_hashed_reports_and_recomputes_accepted_class_counts(self):
        provider=load_release(write_release(self.root))
        self.assertEqual(provider.certificate.accepted_precision,.9)
        self.assertEqual(provider.certificate.independent_sample_families,1)
        self.assertEqual(provider.certificate.release_digest,provider.fingerprint)
        self.assertEqual(provider.supported_classes,frozenset({('T13','pass')}))

    def test_approval_must_be_deployment_supplied_strict_and_nonblank(self):
        for change in ({'business_approved':False},{'business_approved':'true'},{'approved_by':' '},
                       {'approval_reference':' '},{'approved_rule_ids':['T13','T13']},{'approved_rule_ids':['UNKNOWN']}):
            with self.subTest(change=change),self.assertRaises(ValueError):
                load_release(write_release(self.root,update=lambda r:r.update(change)))

    def test_remote_https_and_clean_origin_required_loopback_http_allowed(self):
        for origin in ('http://private.internal','https://user:secret@example.com','https://example.com/path',
                       'https://example.com?key=secret','https://example.com#secret','file:///tmp/model','https://x:invalid'):
            with self.subTest(origin=origin),self.assertRaises(ValueError):
                load_release(write_release(self.root,update=lambda r:r.update(origin=origin)))
        for origin in ('http://127.0.0.1:8008','http://[::1]:8008'):
            self.assertTrue(load_release(write_release(self.root,update=lambda r:r.update(origin=origin))))

    def test_report_traversal_digest_tampering_and_empty_reports_rejected(self):
        path=write_release(self.root)
        (self.root/'evaluation.json').write_text('{}')
        with self.assertRaises(ValueError):load_release(path)
        for bad in ('../outside.json',str(self.root.parent/'outside.json')):
            path=write_release(self.root,update=lambda r:r['evaluation'].update(path=bad))
            with self.assertRaises(ValueError):load_release(path)
        path=write_release(self.root)
        (self.root/'reliability.json').write_bytes(b'')
        with self.assertRaises(ValueError):load_release(path)

    def test_family_and_exact_sample_leakage_rejected_across_all_partitions(self):
        changes=[dict(calibration_update=lambda r:r.update(calibration_families=[' Training-Family '])),
                 dict(evaluation_update=lambda r:r.update(evaluation_families=['calibration-family'])),
                 dict(calibration_update=lambda r:r.update(calibration_sample_sha256=[digest('training')])),
                 dict(predictions_update=lambda r:r['rows'][0].update(sample_sha256=digest('training'))),
                 dict(predictions_update=lambda r:r['rows'][0].update(sample_sha256=digest('calibration')))]
        for change in changes:
            with self.subTest(change=tuple(change)),self.assertRaises(ValueError):load_release(write_release(self.root,**change))

    def test_families_cannot_be_padded_or_counted_twice(self):
        for values in (['evaluation-family','padded-family'],['evaluation-family',' Evaluation-Family '],[' ']):
            with self.subTest(values=values),self.assertRaises(ValueError):
                load_release(write_release(self.root,evaluation_update=lambda r:r.update(evaluation_families=values)))
        with self.assertRaises(ValueError):load_release(write_release(self.root,update=lambda r:r.update(minimum_evaluation_families=2)))

    def test_changed_model_unevaluated_rule_and_bogus_aggregate_rejected(self):
        changes=[dict(calibration_update=lambda r:r.update(model_sha256='0'*64)),
                 dict(evaluation_update=lambda r:r.update(model_sha256='0'*64)),
                 dict(predictions_update=lambda r:r.update(model_sha256='0'*64)),
                 dict(update=lambda r:r.update(approved_rule_ids=['T13','A12'])),
                 dict(evaluation_update=lambda r:r['accepted_classes'][0].update(correct_count=10)),
                 dict(evaluation_update=lambda r:r['accepted_classes'][0].update(accepted_count=100)),
                 dict(predictions_update=lambda r:r['rows'].append(deepcopy(r['rows'][0])))]
        changes.extend(dict(**{key:lambda r:r.update(ruleset='wrong-business-rules')})
                       for key in ('update','calibration_update','evaluation_update','predictions_update'))
        for change in changes:
            with self.subTest(change=tuple(change)),self.assertRaises(ValueError):load_release(write_release(self.root,**change))

    def test_90_percent_is_per_approved_rule_label_and_matches_raw_predictions(self):
        with self.assertRaises(ValueError):
            load_release(write_release(self.root,predictions_update=lambda r:r['rows'][8].update(expected='fail'),
                evaluation_update=lambda r:r['accepted_classes'][0].update(correct_count=8)))
        # A high score for pass must not authorize untested fail decisions.
        provider=load_release(write_release(self.root))
        self.assertNotIn(('T13','fail'),provider.supported_classes)

    def test_malformed_probabilities_and_unresolved_labels_cannot_inflate_precision(self):
        for probs in ([.9,.9],[True,0],[-.1,1.1],[.99,float('nan')]):
            with self.subTest(probs=probs),self.assertRaises(ValueError):
                load_release(write_release(self.root,predictions_update=lambda r:r['rows'][0].update(probabilities=probs)))
        with self.assertRaises(ValueError):
            load_release(write_release(self.root,predictions_update=lambda r:r['rows'][8].update(expected='pending'),
                evaluation_update=lambda r:r['accepted_classes'][0].update(correct_count=8)))

    def test_fingerprint_binds_actual_reports_and_approval_and_is_pinned_per_worker(self):
        path=write_release(self.root);first=load_release(path)
        path=write_release(self.root,update=lambda r:r.update(approval_reference='another-synthetic-approval'))
        second=load_release(path);self.assertNotEqual(first.fingerprint,second.fingerprint)
        from app.config import settings
        configured_decision.cache_clear()
        try:
            with patch.object(settings,'BUSINESS_REVIEW_DECISION_RELEASE',str(path)):
                cached=configured_decision()
                write_release(self.root,update=lambda r:r.update(model_version='test-v2'))
                self.assertIs(configured_decision(),cached)
        finally:configured_decision.cache_clear()

    def test_missing_deployment_and_bad_release_are_unavailable_without_leaking_paths(self):
        from app.config import settings
        configured_decision.cache_clear()
        try:
            with patch.object(settings,'BUSINESS_REVIEW_DECISION_RELEASE',str(self.root/'private-missing.json')):
                provider=configured_decision()
                self.assertIsNone(provider.certificate)
                self.assertNotIn('private-missing',provider.unavailable_reason)
        finally:configured_decision.cache_clear()


class DecisionV2Tests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.calls=[];self.change=None;self.probabilities=[.95,.05]
        async def handler(request):
            payload=json.loads(request.content);self.calls.append((request,payload))
            result=dict(id=payload['id'],model_name='review',model_version='test-v1',parameters={'model_sha256':payload['parameters']['model_sha256']},outputs=[dict(
                name='probabilities',shape=[1,2],datatype='FP64',data=self.probabilities)])
            if self.change:self.change(result)
            return httpx.Response(200,json=result)
        self.provider=load_release(write_release(self.root),api_key='synthetic-secret',transport=httpx.MockTransport(handler))
        self.snapshot=online_snapshot(self.provider)
        self.finding=next(f for f in evaluate(self.snapshot) if f.id=='T13')
    async def asyncTearDown(self):self.temp.cleanup()

    async def test_sends_complete_context_using_pinned_v2_protocol_and_server_credentials(self):
        answer=await self.provider.judge(self.snapshot,self.finding)
        self.assertTrue(accept_decision(self.snapshot,self.finding,answer,self.provider.certificate))
        request,payload=self.calls[-1]
        self.assertEqual(request.url.path,'/v2/models/review/versions/test-v1/infer')
        self.assertEqual(request.headers['authorization'],'Bearer synthetic-secret')
        self.assertEqual(payload['inputs'][0]['datatype'],'BYTES')
        context=json.loads(payload['inputs'][0]['data'][0])
        self.assertEqual({f['ref'] for f in context['facts']},semantic_refs(self.snapshot,'T13'))
        self.assertIn('CT1.trade_terms_scope',{f['ref'] for f in context['facts']})
        self.assertEqual(context['input_digest'],self.snapshot.digest)
        self.assertNotIn('file',context['facts'][0])

    async def test_wrong_response_request_model_version_shapes_or_probabilities_abstain(self):
        changes=[lambda r:r.update(id='other-input'),lambda r:r.update(model_name='other-model'),
                 lambda r:r.update(model_version='other-version'),lambda r:r['outputs'][0].update(shape=[True,2]),
                 lambda r:r['outputs'][0].update(datatype='BYTES'),lambda r:r['outputs'][0].update(data=[.9,.9]),
                 lambda r:r['outputs'][0].update(data=[True,0]),lambda r:r.update(outputs=[])]
        changes.append(lambda r:r.update(parameters={'model_sha256':'0'*64}))
        for change in changes:
            self.change=change
            self.assertIsNone(await self.provider.judge(self.snapshot,self.finding))

    async def test_only_tested_verdicts_can_be_used_and_below_90_escalates(self):
        self.probabilities=[.05,.95]
        self.assertIsNone(await self.provider.judge(self.snapshot,self.finding))
        self.probabilities=[.8999,.1001]
        llm=SimpleNamespace(judge=AsyncMock(return_value=None))
        report=await run_review(self.snapshot,decision=self.provider,llm=llm)
        f=next(f for f in report.findings if f.id=='T13')
        self.assertEqual(f.status,'pending');self.assertIn('T13',{c.args[1].id for c in llm.judge.await_args_list})

    async def test_high_probability_accepted_release_digest_is_preserved_without_changing_strong_fail(self):
        llm=SimpleNamespace(judge=AsyncMock(return_value=None))
        report=await run_review(self.snapshot,decision=self.provider,llm=llm)
        f=next(f for f in report.findings if f.id=='T13')
        self.assertEqual((f.status,f.lane),('pass','decision'))
        self.assertEqual(f.model_release_sha256,self.provider.fingerprint)
        self.assertNotIn('T13',{c.args[1].id for c in llm.judge.await_args_list})
        self.assertEqual(next(f for f in report.findings if f.id=='B01').status,'fail')

    async def test_untrusted_incomplete_gold_or_wrong_release_input_never_sends_a_request(self):
        for change in ('gold','release','missing','stale','strong'):
            s=self.snapshot.model_copy(deep=True);f=self.finding.model_copy(deep=True)
            if change=='gold':s.allow_gold=True
            elif change=='release':s.decision_release_sha256='0'*64
            elif change=='missing':s.documents[0].sources['trade_terms_scope'].verification='unknown'
            elif change=='stale':s.documents[0].fields['payment_terms']='unverified edit'
            else:f.status='fail';f.route='none'
            before=len(self.calls)
            self.assertIsNone(await self.provider.judge(s,f));self.assertEqual(len(self.calls),before)

    async def test_http_errors_redirects_oversize_and_timeout_remain_pending(self):
        async def failure(request):raise httpx.ReadTimeout('synthetic-private-details')
        self.provider._transport=httpx.MockTransport(failure)
        report=await run_review(self.snapshot,decision=self.provider,llm=SimpleNamespace(judge=AsyncMock(return_value=None)))
        f=next(f for f in report.findings if f.id=='T13')
        self.assertEqual(f.status,'pending');self.assertTrue(any('失败' in n for n in f.notes))
        self.assertFalse(any('synthetic-private' in n for n in f.notes))
        async def redirect(request):return httpx.Response(302,headers={'Location':'https://other.example'})
        self.provider._transport=httpx.MockTransport(redirect)
        with self.assertRaises(httpx.HTTPStatusError):await self.provider.judge(self.snapshot,self.finding)
        async def large(request):return httpx.Response(200,content=b'x'*65000)
        self.provider._transport=httpx.MockTransport(large)
        self.assertIsNone(await self.provider.judge(self.snapshot,self.finding))

    async def test_actual_loopback_http_carries_pinned_version_and_full_context(self):
        # A real socket stand-in verifies I/O only, not a trained classifier.
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import threading
        received=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                payload=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                received.append(dict(path=self.path,authorization=self.headers.get('Authorization'),payload=payload))
                body=json.dumps(dict(id=payload['id'],model_name='review',model_version='test-v1',
                    parameters={'model_sha256':payload['parameters']['model_sha256']},
                    outputs=[dict(name='probabilities',shape=[1,2],datatype='FP64',data=[.95,.05])])).encode()
                self.send_response(200);self.send_header('Content-Type','application/json')
                self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
        try:
            path=write_release(self.root,update=lambda r:r.update(origin=f'http://127.0.0.1:{server.server_port}'))
            provider=load_release(path,api_key='synthetic-network-key')
            snapshot=online_snapshot(provider)
            report=await run_review(snapshot,decision=provider,llm=SimpleNamespace(judge=AsyncMock(return_value=None)))
            item=next(f for f in report.findings if f.id=='T13')
            self.assertEqual((item.status,item.lane),('pass','decision'))
            self.assertEqual(item.model_release_sha256,provider.fingerprint)
            self.assertEqual(len(received),1)
            self.assertEqual(received[0]['path'],'/v2/models/review/versions/test-v1/infer')
            self.assertEqual(received[0]['authorization'],'Bearer synthetic-network-key')
            context=json.loads(received[0]['payload']['inputs'][0]['data'][0])
            self.assertEqual({f['ref'] for f in context['facts']},semantic_refs(snapshot,'T13'))
            self.assertEqual(next(f for f in report.findings if f.id=='B01').status,'fail')
        finally:
            server.shutdown();server.server_close();worker.join(timeout=5)
            self.assertFalse(worker.is_alive())
