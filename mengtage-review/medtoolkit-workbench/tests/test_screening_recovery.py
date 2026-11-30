"""Exercise partial failure and cache invalidation without external model calls."""
import copy
import tempfile
import unittest
from unittest.mock import Mock
from workbench.core import Store
from workbench.provisional_screening import screen_batch


class ScreeningRecoveryTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(self.temp.name)
        self.project = self.store.create('recovery-test')
        self.protocol = {'criteria': {'ai': 'Machine learning required'}}
        self.provider = {'model': 'test-model', 'base_url': 'https://example.invalid'}
        self.records = [{'report_id': 'r1', 'title': 'First report', 'abstract': 'Machine learning study.'}]

    def response(self, instruction, request):
        return {'assessments': [{'report_id': row['report_id'], 'criteria': {
            'ai': {'status': 'yes', 'reason': 'ML reported', 'evidence_id': 'abstract:0'}}}
            for row in request['records']]}

    def run_batch(self, records=None, call=None, provider=None, protocol=None):
        return screen_batch(self.store, self.project, records or self.records,
                            protocol or self.protocol, provider or self.provider,
                            call or Mock(side_effect=self.response))

    def test_partial_failure_retries_only_failed_batch(self):
        second = [dict(self.records[0], report_id='r2')]
        first_call = Mock(side_effect=self.response)
        self.run_batch(call=first_call)
        with self.assertRaises(TimeoutError):
            self.run_batch(records=second, call=Mock(side_effect=TimeoutError()))
        retry = Mock(side_effect=self.response)
        _, cached = self.run_batch(call=retry)
        _, fresh = self.run_batch(records=second, call=retry)
        self.assertTrue(cached['cached'])
        self.assertFalse(fresh['cached'])
        self.assertEqual(retry.call_count, 1)

    def test_changed_abstract_invalidates_cache(self):
        self.run_batch()
        revised = [dict(self.records[0], abstract='Machine learning study. Revised results.')]
        call = Mock(side_effect=self.response)
        _, meta = self.run_batch(records=revised, call=call)
        self.assertFalse(meta['cached'])
        self.assertEqual(call.call_count, 1)

    def test_changed_model_invalidates_cache(self):
        self.run_batch()
        call = Mock(side_effect=self.response)
        _, meta = self.run_batch(provider=dict(self.provider, model='different-model'), call=call)
        self.assertFalse(meta['cached'])
        self.assertEqual(call.call_count, 1)

    def test_changed_criterion_text_invalidates_cache(self):
        self.run_batch()
        call = Mock(side_effect=self.response)
        _, meta = self.run_batch(protocol={'criteria': {'ai': 'Revised AI boundary'}}, call=call)
        self.assertFalse(meta['cached'])
        self.assertEqual(call.call_count, 1)

    def test_truncated_checkpoint_never_silently_reused(self):
        _, meta = self.run_batch()
        self.store.artifact(self.project, meta['artifact']).write_text('{')
        call = Mock(side_effect=self.response)
        with self.assertRaises(ValueError):
            self.run_batch(call=call)
        call.assert_not_called()

    def test_concurrent_same_batch_calls_model_once(self):
        from concurrent.futures import ThreadPoolExecutor
        call = Mock(side_effect=self.response)
        with ThreadPoolExecutor(max_workers=2) as pool:
            tasks = [pool.submit(self.run_batch, call=call) for _ in range(2)]
            results = [task.result() for task in tasks]
        self.assertEqual(call.call_count, 1)
        self.assertEqual(sorted(meta['cached'] for _, meta in results), [False, True])

    def test_existing_export_rejected_before_any_model_call(self):
        import importlib.util
        import json
        import os
        from pathlib import Path
        from unittest.mock import patch
        path = Path(__file__).resolve().parents[1] / 'scripts/provisional_llm_screen.py'
        spec = importlib.util.spec_from_file_location('screen_runner', path)
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        root = Path(self.temp.name)
        config = root / 'config.json'
        config.write_text(json.dumps({'OPENAI_API_KEY': 'test-placeholder',
            'OPENAI_BASE_URL': 'https://example.invalid', 'OPENAI_MODEL': 'test-model'}))
        config.chmod(0o600)
        pointer = root / 'pointer.json'
        pointer.write_text(json.dumps({'project_id': self.project, 'artifact': 'fixture'}))
        protocol = root / 'protocol.json'
        protocol.write_text(json.dumps(self.protocol))
        ids = root / 'ids.json'
        ids.write_text(json.dumps(['r1']))
        output = root / 'existing-export'
        output.mkdir()
        sentinel = output / 'summary.json'
        sentinel.write_text('keep previous result')
        argv = ['screen', '--store', str(root), '--pointer', str(pointer),
                '--protocol', str(protocol), '--ids', str(ids), '--config', str(config), '--output', str(output)]
        with patch.object(runner, 'ProvisionalReview') as service, patch.object(runner, 'call_json') as call, \
             patch('sys.argv', argv), patch.dict(os.environ):
            service.return_value.load.return_value = {'records': [{'report_id': 'r1', 'record': self.records[0]}]}
            with self.assertRaisesRegex(SystemExit, '输出目录已存在'):
                runner.main()
            call.assert_not_called()
        self.assertEqual(sentinel.read_text(), 'keep previous result')
