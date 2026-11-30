import json
import tempfile
import unittest
from pathlib import Path
from workbench.screening_audit import audit_run, export_audit
from workbench.provisional_screening import validate


class ScreeningAuditTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.protocol = {'criteria': {'ai': 'AI required'}}
        self.records = [{'report_id': 'r1', 'title': '=unsafe', 'abstract': 'AI study'}]
        self.rows = [{'report_id': 'r1', 'criteria': {'ai': {
            'status': 'yes', 'reason': 'AI reported', 'field': 'abstract', 'quote': 'AI study'}}}]
        self.batch = {'assessments': self.rows, 'decisions': validate({'assessments': self.rows}, self.records, self.protocol)}
        (self.root / 'input.json').write_text(json.dumps({'records': self.records, 'protocol': self.protocol}))
        self.write_batch()

    def write_batch(self, name='batch-000.json'):
        (self.root / name).write_text(json.dumps(self.batch))

    def test_export_leaves_human_fields_empty_and_escapes_formula(self):
        summary, rows = audit_run(self.root)
        self.assertEqual(summary['technical_status'], 'pass')
        self.assertEqual(rows[0]['human_status'], '')
        export_audit(self.root, self.root / 'out')
        self.assertIn("'=unsafe", (self.root / 'out/review-worksheet.csv').read_text())
        with self.assertRaises(FileExistsError):
            export_audit(self.root, self.root / 'out')

    def test_missing_batch_is_retryable(self):
        (self.root / 'batch-000.json').unlink()
        summary, rows = audit_run(self.root)
        self.assertEqual(summary['retry_ids'], ['r1'])
        self.assertEqual(rows, [])

    def test_duplicate_batch_invalidates_record(self):
        self.write_batch('batch-001.json')
        summary, _ = audit_run(self.root)
        self.assertEqual(summary['duplicate_ids'], ['r1'])
        self.assertEqual(summary['retry_ids'], ['r1'])

    def test_forged_quote_and_decision_rejected(self):
        self.batch['assessments'][0]['criteria']['ai']['quote'] = 'invented'
        self.write_batch()
        self.assertEqual(audit_run(self.root)[0]['retry_ids'], ['r1'])
        self.batch['assessments'][0]['criteria']['ai']['quote'] = 'AI study'
        self.batch['decisions'][0]['decision'] = 'exclude_provisional'
        self.write_batch()
        self.assertEqual(audit_run(self.root)[0]['retry_ids'], ['r1'])

    def test_malformed_json_reported(self):
        (self.root / 'batch-000.json').write_text('{')
        summary, _ = audit_run(self.root)
        self.assertEqual(len(summary['batch_errors']), 1)
        self.assertEqual(summary['technical_status'], 'incomplete')
