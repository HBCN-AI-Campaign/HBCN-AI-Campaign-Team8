"""Explicit SQLite-only execution. Block network; allow Windows loop socketpair."""
import inspect
import json
import os
from pathlib import Path
import socket
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[4]
os.environ.update(BUSINESS_EXECUTION_MODE='isolated_test', DATABASE_URL='sqlite:///:memory:',
                  BUSINESS_REVIEW_C1_ENABLED='false', PYTHONUTF8='1')
sys.path.insert(0, str(ROOT / 'code/backend'))
original_connect, original_connect_ex = socket.socket.connect, socket.socket.connect_ex
attempts = []


def connection_guard(method):
    def guarded(sock, address):
        if any(frame.function == '_fallback_socketpair' for frame in inspect.stack()):
            return method(sock, address)
        attempts.append('blocked')
        raise AssertionError('EXTERNAL_NETWORK_BLOCKED_IN_ISOLATED_TESTS')
    return guarded


modules = sys.argv[1:] or ['tests.test_upload_task_acceptance', 'tests.test_upload_persistence',
    'tests.test_execution_business_adapters', 'tests.test_execution_state_contract',
    'tests.test_task_money', 'tests.test_business_review_read_projection', 'tests.test_task_read_projection']
with patch.object(socket.socket, 'connect', connection_guard(original_connect)), \
     patch.object(socket.socket, 'connect_ex', connection_guard(original_connect_ex)):
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromNames(modules))
report = {'run': result.testsRun, 'failures': len(result.failures), 'errors': len(result.errors),
    'skipped': len(result.skipped), 'external_connection_attempts': len(attempts),
    'database': 'temporary isolated SQLite', 'real_ocr_ai_calls': 0}
print(json.dumps(report))
sys.exit(0 if result.wasSuccessful() and not attempts else 1)
