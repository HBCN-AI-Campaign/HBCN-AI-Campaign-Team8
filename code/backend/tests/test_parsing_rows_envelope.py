"""Rows DTO transport compatibility; no model, OCR or database required."""
from copy import deepcopy
import unittest

from app.parsing.contracts import validate_field_resolution


class RowsEnvelopeTests(unittest.TestCase):
    def item(self, value, **changes):
        return dict(value=value, value_origin='ai', verification_status='needs_review',
                    confidence=None, evidence_refs=[dict(doc_code='DOC-1', page=2)],
                    reason='Source needs review', reminder=['Check source'], **changes)

    def validate(self, item, data_type='rows'):
        return validate_field_resolution(item, dict(data_type=data_type), 'DOC-1')

    def test_wrapped_rows_equal_direct_rows_without_mutating_input(self):
        rows=[dict(row_id='r1', name='Example', unit='USD', source_ids=['b1']),
              dict(row_id='r2', nested=dict(value=None))]
        wrapped=self.item(dict(rows=rows))
        before=deepcopy(wrapped)
        result=self.validate(wrapped)
        self.assertEqual(result, self.validate(self.item(rows)))
        self.assertEqual(wrapped,before)
        self.assertEqual(result['verification_status'],'needs_review')
        for key in ('confidence','evidence_refs','reason','reminder','value_origin'):
            self.assertEqual(result[key],before[key])

    def test_empty_and_null_follow_existing_normalizer(self):
        for value in (None, [], {'rows': []}):
            with self.subTest(value=value):
                self.assertIsNone(self.validate(self.item(value))['value'])

    def test_other_envelopes_and_bad_row_types_still_rejected(self):
        for value in ({'rows':[{}], 'extra':True}, {'items':[{}]},
                      {'rows':None}, {'rows':{}}, {'rows':'x'},
                      {'rows':[None]}, {'rows':['x']}, {'rows':[[{}]]},
                      {'rows':{'rows':[{}]}}, {}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.validate(self.item(value))

    def test_other_data_types_do_not_unwrap(self):
        for kind in ('list','text','money','decimal','date'):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                self.validate(self.item({'rows':[{}]}),kind)

    def test_row_serializability_still_checked(self):
        for value in (float('nan'),float('inf'),object()):
            with self.subTest(kind=type(value).__name__), self.assertRaises((ValueError,TypeError)):
                self.validate(self.item({'rows':[{'value':value}]}))

    def test_other_dto_checks_still_apply(self):
        for change in (dict(value_origin='code'), dict(verification_status='invalid'),
                       dict(confidence=True), dict(confidence=1.1),
                       dict(evidence_refs='bad'), dict(evidence_refs=[{'doc_code':'OTHER'}]),
                       dict(reason=None), dict(reminder=None)):
            item=self.item({'rows':[{}]})
            item.update(change)
            with self.subTest(fields=list(change)), self.assertRaises(ValueError):
                self.validate(item)


if __name__=='__main__':
    unittest.main()
