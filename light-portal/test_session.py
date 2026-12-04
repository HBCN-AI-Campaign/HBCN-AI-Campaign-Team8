import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import server


class ExplicitMappingTest(unittest.TestCase):
    def verify(self, loan_id=7, account='native-a', person='person-a', actions=None):
        entry={'shortcut':'maker','label':'Maker','loan':{'username':'loan-user','password':'private','user_id':7,'role':'operator'},
               'guarantee':{'username':'native-user','password':'private','account_id':'native-a','person_id':'person-a','business_role':'BCO','required_actions':['case:read']}}
        primary=MagicMock();primary.__enter__.return_value=primary
        primary.post.return_value.json.return_value={'access_token':'token'}
        primary.get.return_value.json.return_value={'user_id':loan_id,'role':'operator'}
        native=MagicMock();native.get.return_value.json.return_value={'csrf':'prelogin'}
        native.post.return_value.json.return_value={'authenticated':True,'csrf':'signed',
            'user':{'accountId':account,'personId':person,'businessRole':'BCO'},'allowed_actions':actions or ['case:read']}
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);(root/'identity-map.private.json').write_text(json.dumps([entry]),encoding='utf-8')
            with patch.object(server,'PRIVATE',root),patch.object(server.httpx,'Client',side_effect=[primary,native]):
                return server.login_identity({'shortcut':'maker'}),primary,native

    def test_primary_identity_must_match_even_with_valid_shortcut(self):
        with self.assertRaisesRegex(ValueError,'identity_not_mapped'):
            self.verify(loan_id=99)

    def test_native_account_and_person_must_match_not_only_role(self):
        for changes in ({'account':'another-account'},{'person':'another-person'}):
            with self.assertRaisesRegex(ValueError,'native_identity_mismatch'):
                self.verify(**changes)

    def test_expected_actions_and_independent_credentials_are_kept(self):
        result,primary,native=self.verify()
        self.assertEqual(result['loan_token'],'token')
        self.assertEqual(primary.post.call_args.kwargs['data']['username'],'loan-user')
        self.assertEqual(native.post.call_args.kwargs['json']['username'],'native-user')
        with self.assertRaisesRegex(ValueError,'native_identity_mismatch'):
            self.verify(actions=['unrelated:read'])
