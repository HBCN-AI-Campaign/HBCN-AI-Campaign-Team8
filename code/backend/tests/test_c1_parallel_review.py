"""Offline behavior checks for configurable review dispatch, never live SDK."""
import json
import threading
import time
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

from app.business_review.c1 import C1Client, Question, ReviewInputMismatch, review_batches
from app.business_review.c1_rule_review import review_rules
from app.business_review.incremental import batch_rule_dependencies
from app.config import Settings
from pydantic import ValidationError


class ParallelReviewTests(unittest.TestCase):
    def test_dispatch_setting_validates_range_without_fixing_capacity_to_eight(self):
        for count in (1, 2, 4, 6, 8, 12, 32):
            self.assertEqual(Settings(_env_file=None,
                BUSINESS_REVIEW_GROUP_CONCURRENCY=count).BUSINESS_REVIEW_GROUP_CONCURRENCY, count)
        for count in (0, 33, 2.5):
            with self.assertRaises(ValidationError):
                Settings(_env_file=None, BUSINESS_REVIEW_GROUP_CONCURRENCY=count)

    def test_configured_dispatch_changes_overlap_without_changing_inputs_or_results(self):
        docs = [SimpleNamespace(id=i, doc_code=f'D{i}', type_code=f'T{i}',
            fields={'amount': str(i + 1)}, field_sources={}, field_verifications=[])
            for i in range(6)]
        task = SimpleNamespace(id=1, documents=docs)
        findings = [{'finding_id': str(i), 'rule_id': str(i), 'status': 'needs_review'}
                    for i in range(12)]
        runs = []
        for workers in (2, 6):
            lock, first_wave = threading.Lock(), threading.Event()
            active, peak = 0, 0
            inputs, clients = {}, []

            def execute(state, questions, client):
                nonlocal active, peak
                with lock:
                    active += 1
                    peak = max(peak, active)
                    clients.append(client)
                    inputs[questions[0].id] = state
                    if active == workers:
                        first_wave.set()
                self.assertTrue(first_wave.wait(3), 'Configured first wave must overlap')
                self.assertEqual(len(client.authorized_documents), 6)
                time.sleep(.02)
                with lock:
                    active -= 1
                return {'items': {q.id: {'status': 'needs_review', 'reason': f'fixture {q.id}'}
                                  for q in questions}}

            with patch('app.business_review.c1_rule_review.settings.BUSINESS_REVIEW_GROUP_CONCURRENCY', workers), \
                    patch('app.business_review.service.input_fingerprint', return_value='same'), \
                    patch('app.business_review.c1_rule_review._source_rule', side_effect=lambda rid: {
                        'source_definition': {'docs': [f'T{int(rid) // 2}']}}), \
                    patch('app.business_review.c1_rule_review.decide', side_effect=execute):
                result = review_rules(task, deepcopy(findings), C1Client())
            self.assertEqual(peak, workers)
            self.assertEqual(result['execution']['max_workers'], workers)
            self.assertEqual(result['execution']['groups'], 6)
            self.assertEqual(set(result['items']), {str(i) for i in range(12)})
            self.assertEqual([b['group_execution']['index'] for b in result['batches']], list(range(6)))
            self.assertEqual(len({id(client) for client in clients}), 6)
            runs.append((inputs, result['items']))
        self.assertEqual(runs[0], runs[1], 'Dispatch must not alter prompts, evidence, grouping or conclusions')

    def test_material_overlap_scope_and_single_limit_cover_each_instance_once(self):
        pending = []
        for scope in ('one', 'two'):
            for index in range(26):
                key = f'{scope}-{index}'
                docs = ['PAY', 'CONTRACT'] if index % 2 else ['PAY', 'CONTRACT', 'INVOICE']
                pending.append((Question(key, 'fixture'), {'source_definition': {'docs': docs},
                    'transaction_scope': {'scope_id': scope}}))
        batches = list(review_batches({}, pending))
        self.assertEqual([[q.id for q, _ in b] for b, _ in batches],
                         [[q.id for q, _ in b] for b, _ in review_batches({}, pending)])
        ids = [q.id for batch, _ in batches for q, _ in batch]
        self.assertEqual(ids, [q.id for q, _ in pending])
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual([len(batch) for batch, _ in batches], [12, 12, 2] * 2)
        for batch, _ in batches:
            self.assertEqual(len({r['transaction_scope']['scope_id'] for _, r in batch}), 1)

    def test_four_overlap_refill_stable_merge_and_independent_errors(self):
        docs = [SimpleNamespace(id=i, doc_code=f'D{i}', type_code=f'T{i}', fields={},
            field_sources={}, field_verifications=[]) for i in range(6)]
        task = SimpleNamespace(id=1, documents=docs)
        findings = [{'finding_id': str(i), 'rule_id': str(i), 'status': 'needs_review'} for i in range(6)]
        original = deepcopy(findings)
        lock = threading.Lock()
        first_four = threading.Event()
        active, peak = 0, 0
        starts, ends, clients = {}, {}, []

        def execute(state, questions, client):
            nonlocal active, peak
            index = int(questions[0].id)
            with lock:
                active += 1
                peak = max(peak, active)
                clients.append(client)
                starts[index] = time.perf_counter()
                if len(starts) == 4:
                    first_four.set()
            self.assertTrue(first_four.wait(3), 'Four requests must overlap')
            self.assertEqual(findings, original, 'Workers must not apply findings')
            payload = json.loads(state)
            self.assertEqual(payload['visible_document_codes'], [f'D{index}'])
            self.assertEqual(len(client.authorized_documents), 6)
            client.authorized_documents[0]['fields']['private'] = index
            client.calls.append({'group': index})
            time.sleep(.08 if index == 0 else .16)
            with lock:
                active -= 1
                ends[index] = time.perf_counter()
            if index == 4:
                raise RuntimeError('private error')
            if index == 5:
                raise ReviewInputMismatch('wrong version')
            return {'items': {q.id: {'status': 'needs_review', 'reason': f'original {index}'} for q in questions}}

        parent = C1Client()
        progress = []
        started = time.perf_counter()
        with patch('app.execution.progress.report_progress', side_effect=lambda *args, **kw: progress.append(deepcopy(kw))), \
                patch('app.business_review.c1_rule_review.settings.BUSINESS_REVIEW_GROUP_CONCURRENCY', 4), \
                patch('app.business_review.service.input_fingerprint', return_value='same'), \
                patch('app.business_review.c1_rule_review._source_rule', side_effect=lambda rid: {
                    'source_definition': {'docs': [f'T{rid}']}}), \
                patch('app.business_review.c1_rule_review.decide', side_effect=execute):
            result = review_rules(task, findings, parent)
        elapsed = time.perf_counter() - started
        self.assertEqual(peak, 4)
        self.assertTrue(any(0 < p.get('completed', 0) < 6 for p in progress))
        self.assertTrue(any(p.get('active') for p in progress))
        self.assertEqual(progress[-1]['completed'], 6)
        self.assertEqual(progress[-1]['active'], [])
        self.assertGreaterEqual(starts[4], min(ends[i] for i in range(4)))
        self.assertEqual([c['group'] for c in parent.calls], list(range(6)))
        self.assertEqual(len({id(c) for c in clients}), 6)
        self.assertNotIn('private', parent.authorized_documents[0]['fields'])
        self.assertNotIn('private', docs[0].fields)
        self.assertEqual([b['group_execution']['index'] for b in result['batches']], list(range(6)))
        self.assertEqual(result['items']['3']['reason'], 'original 3')
        self.assertEqual(result['items']['4']['service_error'], 'c1_batch_failed')
        self.assertEqual(result['items']['5']['service_error'], 'c1_input_mismatch')
        self.assertNotIn('private error', str(result))
        self.assertLess(elapsed, .8, 'Six serial waits would require .88 seconds')
        print(f'four-worker mock: peak={peak}, wall={elapsed:.3f}s, serial_wait=.88s')

    def test_saved_plan_subset_keeps_group_identity_and_union_dependencies(self):
        findings = [{'finding_id': str(i), 'rule_id': str(i), 'status': 'needs_review'} for i in range(14)]
        with patch('app.business_review.c1_rule_review._source_rule', return_value={
                'source_definition': {'docs': ['PAY']}}):
            dependencies = batch_rule_dependencies(findings, None)
        self.assertNotEqual(dependencies['0']['group_id'], dependencies['13']['group_id'])
        selected = [0, 13]
        pending = [(Question(str(i), ''), {'source_definition': {'docs': ['PAY']},
            '_review_group_id': dependencies[str(i)]['group_id']}) for i in selected]
        self.assertEqual(len(list(review_batches({}, pending))), 2)
        self.assertEqual(len(dependencies['0']['peers']), 12)

    def test_edited_dependencies_are_included_in_visible_union(self):
        task = SimpleNamespace(id=1, documents=[SimpleNamespace(id=i, doc_code=kind,
            type_code=kind, fields={}, field_sources={}, field_verifications=[])
            for i, kind in enumerate(('PAY', 'CONTRACT', 'INVOICE'))])
        findings = [{'finding_id': str(i), 'rule_id': str(i), 'status': 'needs_review'} for i in range(2)]
        def source(rid):
            return {'source_definition': {'docs': ['PAY', 'CONTRACT'] if rid == '0'
                                          else ['PAY', 'CONTRACT', 'INVOICE']}}
        seen = []
        def execute(state, questions, client):
            seen.append(json.loads(state)['visible_document_codes'])
            return {'items': {q.id: {'status': 'needs_review', 'reason': 'fixture'} for q in questions}}
        with patch('app.business_review.service.input_fingerprint', return_value='same'), \
                patch('app.business_review.c1_rule_review._source_rule', side_effect=source), \
                patch('app.business_review.c1_rule_review.decide', side_effect=execute):
            review_rules(task, findings, C1Client())
        self.assertEqual(seen, [['CONTRACT', 'INVOICE', 'PAY']])
