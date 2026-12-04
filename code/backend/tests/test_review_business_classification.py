"""Rule-set selection does not by itself select a guarantee workflow."""
from copy import deepcopy
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from fastapi import HTTPException

from app.business_review.review_configuration import read_config, freeze_config, is_guarantee, snapshot_for_task
from app.business_review.execution import enqueue_review
from app.rule_engine.runner import run_all


def task(config):
    return NS(association_data={'_review_config':config},documents=[],association_confirmation_required=True)


class ReviewBusinessClassificationTests(unittest.TestCase):
    def test_legacy_default_and_arbitrary_empty_sets_keep_payment_workflow(self):
        for config in ({}, {'rule_set_id':'credit_checks'},
                       {'rule_set_id':'guarantee_custom','business_stage':'disbursement'},
                       {'rule_set_id':'empty_pre_loan','business_stage':'pre_loan','definition':{}},
                       {'rule_set_id':'after_loan','business_stage':'post_loan'}):
            with self.subTest(config=config):
                case=task(config)
                self.assertFalse(is_guarantee(case))
                with self.assertRaises(HTTPException) as result:
                    enqueue_review(Mock(),case,1)
                self.assertEqual(result.exception.status_code,409)

    def test_old_team9_and_explicit_guarantee_definitions_are_compatible(self):
        for config in ({'rule_set_id':'guarantee_corporate'}, {'rule_set_id':'guarantee_personal'},
                       {'rule_set_id':'custom','business_stage':'pre_loan',
                        'definition':{'subject_roles':['corporate_guarantee']}},
                       {'rule_set_id':'custom','definition':{'document_types':[{'code':'PG_NOTE'}]}}):
            with self.subTest(config=config):
                self.assertTrue(is_guarantee(task(config)))
                if 'business_stage' not in config:
                    self.assertNotIn('business_stage',read_config(task(config)))
        # An explicit different business stage takes precedence over name/code.
        self.assertFalse(is_guarantee(task({'rule_set_id':'guarantee_corporate','business_stage':'post_loan'})))
        self.assertFalse(is_guarantee(task({'rule_set_id':'custom','business_stage':'disbursement',
            'definition':{'document_types':[{'code':'CGT_GUARANTEE'}]}})))

    def test_freeze_retains_stage_without_reading_live_catalog_later(self):
        row={'id':'custom','name':'Custom','business_stage':'post_loan','enabled':True,'version':2,'definition':{}}
        with patch('app.rule_management.rule_sets.get_rule_set',return_value=row):
            config=freeze_config(Mock(),'custom')
        self.assertEqual(config['business_stage'],'post_loan')
        self.assertEqual(read_config(task(config))['business_stage'],'post_loan')
        self.assertEqual(freeze_config(Mock())['business_stage'],'disbursement')

    def test_custom_disbursement_snapshot_has_no_guarantee_subjects_and_only_its_rules_run(self):
        config={'rule_set_id':'custom_checks','business_stage':'disbursement','definition':{}}
        snap={'rule_set_id':'custom_checks','definition':{},'rules':{'my_check':{
            'rule_id':'my_check','title':'Custom check','enabled':True,'execution_kind':'declarative_then_sdk',
            'dependencies':[],'source_rule':{'operator':'ai_review','inputs':[]}}}}
        with patch('app.rule_management.service.capture_snapshot',return_value=deepcopy(snap)) as capture, \
             patch('app.business_review.subject_groups.subject_view',side_effect=AssertionError('No guarantee subjects')):
            actual=snapshot_for_task(Mock(),task(config))
        capture.assert_called_once()
        self.assertEqual(capture.call_args.args[1],'custom_checks')
        self.assertNotIn('subjects',actual)
        self.assertEqual([r.rule_id for r in run_all([],rule_snapshot=actual)],['my_check'])


if __name__=='__main__':unittest.main()
