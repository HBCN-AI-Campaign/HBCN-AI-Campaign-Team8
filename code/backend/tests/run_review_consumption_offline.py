"""Run the bounded review seam regressions with real network transports denied."""
import inspect
import os
import socket
import unittest
from unittest.mock import patch

os.environ['BUSINESS_EXECUTION_MODE'] = 'isolated_test'
os.environ['DATABASE_URL'] = 'sqlite:///:memory:'
os.environ['BUSINESS_REVIEW_C1_ENABLED'] = 'false'
os.environ['ASSISTANT_RUNTIME_URL'] = ''

import httpx

MODULES = [
    'tests.test_review_consumption_seams', 'tests.test_business_review_bad_case_regressions',
    'tests.test_c1_citation_integrity', 'tests.test_external_citation_receipts',
    'tests.test_c1_diagnostic_display', 'tests.test_c1_facility_context_transport',
    'tests.test_c1_commitment_source_context', 'tests.test_r08s02_amount_boundary',
    'tests.test_task_money.TaskMoneyTests.test_large_cent_difference_is_preserved_in_schema_association_and_rule',
    'tests.test_c1_all_rules', 'tests.test_c1', 'tests.test_rule_field_projection',
]


def main():
    original_connect = socket.socket.connect
    def deny_connect(sock, address):
        caller = inspect.currentframe().f_back
        # Python on Windows implements socketpair with a temporary loopback
        # connection for asyncio's self-pipe; this is not an HTTP/service call.
        if caller.f_code.co_name == '_fallback_socketpair' and caller.f_globals.get('__name__') == 'socket':
            return original_connect(sock, address)
        raise AssertionError('offline only: network connect denied')
    with patch.object(socket.socket, 'connect', deny_connect), \
         patch.object(socket.socket, 'connect_ex', side_effect=AssertionError('offline only')), \
         patch.object(httpx.HTTPTransport, 'handle_request', side_effect=AssertionError('real HTTP denied')), \
         patch.object(httpx.AsyncHTTPTransport, 'handle_async_request', side_effect=AssertionError('real HTTP denied')):
        suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromName(name) for name in MODULES)
        return unittest.TextTestRunner().run(suite).wasSuccessful()


if __name__ == '__main__':
    raise SystemExit(not main())
