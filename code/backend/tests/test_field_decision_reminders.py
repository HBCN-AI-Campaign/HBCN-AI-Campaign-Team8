"""Current AI reminders must not be replaced with older parser diagnostics."""
from copy import deepcopy
from types import SimpleNamespace
import unittest

from app.business_review.verifications import field_decisions


OMITTED = object()


def document(reminder=OMITTED, status='verified'):
    machine = {
        'value': 'Synthetic supported reading', 'effective_value': 'Synthetic supported reading',
        'value_origin': 'ai', 'verification_status': status,
        'issues': ['CONFLICTING_VALUES'], 'reason': 'Current source assessment',
        'evidence_refs': [{'doc_code': 'SYNTHETIC', 'page': 2, 'text': 'Actual fixture source'}],
        'source': {'page': 2}, 'candidates': [{'value': 'Older candidate'}],
        'ai_resolution_history': [{'decision': {'reminder': 'Older uncertainty'}}],
    }
    if reminder is not OMITTED:
        machine['reminder'] = reminder
    return SimpleNamespace(fields={'interest_rate': machine['value'], '_parsing': {'fields': {
        'interest_rate': {'final_value': machine['value'], 'status': status, 'machine': machine}}}},
        field_sources={'interest_rate': {'page': 2}}, field_verifications=[], pdf_file=None)


class FieldDecisionReminderTests(unittest.TestCase):
    def test_explicit_empty_reminder_is_not_an_old_parser_conflict(self):
        for reminder in ('', []):
            with self.subTest(reminder=reminder):
                doc = document(reminder)
                original = deepcopy(vars(doc))
                decision = field_decisions(doc)['interest_rate']
                self.assertEqual(decision['reminder'], reminder)
                self.assertEqual(decision['issues'], ['CONFLICTING_VALUES'])
                self.assertEqual(decision['verification_status'], 'verified')
                self.assertEqual(decision['working_value'], doc.fields['interest_rate'])
                self.assertEqual(decision['evidence_refs'],
                                 doc.fields['_parsing']['fields']['interest_rate']['machine']['evidence_refs'])
                self.assertEqual(vars(doc), original)

    def test_current_needs_review_is_preserved_even_with_no_actionable_reminder(self):
        doc = document([], 'needs_review')
        decision = field_decisions(doc)['interest_rate']
        self.assertEqual(decision['reminder'], [])
        self.assertEqual(decision['verification_status'], 'needs_review')
        self.assertEqual(decision['issues'], ['CONFLICTING_VALUES'])

    def test_nonempty_current_reminder_remains_verbatim(self):
        for reminder in ('Check unresolved source marks', ['Check unresolved source marks']):
            with self.subTest(reminder=reminder):
                doc = document(reminder, 'needs_review')
                decision = field_decisions(doc)['interest_rate']
                self.assertEqual(decision['reminder'], reminder)
                self.assertEqual(decision['verification_status'], 'needs_review')

    def test_legacy_missing_or_null_reminder_keeps_diagnostic_fallback(self):
        for reminder in (OMITTED, None):
            with self.subTest(null=reminder is None):
                self.assertEqual(field_decisions(document(reminder))['interest_rate']['reminder'],
                                 ['CONFLICTING_VALUES'])

    def test_current_receipt_empty_reminder_wins_without_mutating_import_history(self):
        doc = document('Old import reminder', 'needs_review')
        doc.fields['_parsing_current'] = deepcopy(document([]).fields['_parsing'])
        original = deepcopy(vars(doc))
        decision = field_decisions(doc)['interest_rate']
        self.assertEqual(decision['reminder'], [])
        self.assertEqual(decision['verification_status'], 'verified')
        self.assertEqual(vars(doc), original)


if __name__ == '__main__':
    unittest.main()
