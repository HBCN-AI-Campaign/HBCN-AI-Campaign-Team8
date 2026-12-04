import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import server


class LoginPrefillTest(unittest.TestCase):
    def test_only_requested_mapped_loan_role_is_returned(self):
        entries = [
            {'shortcut':'maker','loan':{'username':'demo-maker','password':'fixture-maker','role':'operator'},
             'guarantee':{'username':'native-admin','password':'fixture-native'}},
            {'shortcut':'checker','loan':{'username':'demo-checker','password':'fixture-checker','role':'reviewer'},
             'guarantee':{'username':'native-checker','password':'fixture-native-checker'}},
        ]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'identity-map.private.json').write_text(json.dumps(entries), encoding='utf-8')
            with patch.object(server, 'PRIVATE', root):
                self.assertEqual(server.prefill_loan_identity({'shortcut':'maker'}),
                                 {'username':'demo-maker','password':'fixture-maker'})
                self.assertEqual(server.prefill_loan_identity({'shortcut':'checker'}),
                                 {'username':'demo-checker','password':'fixture-checker'})
                for shortcut in ('admin', 'guarantee', 'Maker'):
                    with self.assertRaisesRegex(ValueError, 'shortcut_not_allowed'):
                        server.prefill_loan_identity({'shortcut':shortcut})


if __name__ == '__main__':
    unittest.main()
