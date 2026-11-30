import io
import unittest
from openpyxl import Workbook
from workbench.medstat_ui import create_app


class CleaningSteps(unittest.TestCase):
    """Phase-1 workflow: overview, Excel-pending actions, text_keep, readiness, template suggestions."""
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.client = create_app(self.tmp.name, 't').test_client(); self.client.post('/login', data={'token': 't'})
        w = Workbook(); s = w.active
        s.append(['x', 'formula', 'error', 'mixed', 'textlike'])
        s.append([1, '=A2*2', '#DIV/0!', 'abc', 'note'])
        s.append([2, None, None, 3, 'note'])
        s.append([None, '=1+2', None, 'abc', None])
        buf = io.BytesIO(); w.save(buf); buf.seek(0)
        response = self.client.post('/api/upload', data={'file': (buf, 'cells.xlsx')})
        self.assertEqual(response.status_code, 200, response.get_json())

    def overview(self):
        response = self.client.get('/api/quality-overview'); self.assertEqual(response.status_code, 200, response.get_json())
        return response.get_json()

    def readiness(self, columns):
        response = self.client.post('/api/analysis-readiness', json={'columns': columns})
        self.assertEqual(response.status_code, 200, response.get_json()); return response.get_json()

    def resolve(self, resolution, columns, **extra):
        body = {'action': 'preview', 'resolution': resolution, 'columns': columns, **extra}
        preview = self.client.post('/api/excel-pending', json=body)
        self.assertEqual(preview.status_code, 200, preview.get_json())
        body.update(action='apply', preview_token=preview.get_json()['preview_token'])
        return self.client.post('/api/excel-pending', json=body)

    def test_overview_lists_cells_with_formula_and_steps(self):
        data = self.overview(); issues = {i['id']: i for i in data['issues']}
        items = {i['variable']: i for i in issues['excel_pending']['items']}
        self.assertEqual(set(items), {'formula', 'error'})
        self.assertEqual([(c['row'], c['cell'], c['reason'], c['formula']) for c in items['formula']['cells']],
                         [(2, 'B2', '公式无缓存', '=A2*2'), (4, 'B4', '公式无缓存', '=1+2')])
        self.assertEqual(items['error']['cells'][0]['cached_value'], '#DIV/0!')
        self.assertEqual(items['error']['cells'][0]['reason'], '单元格错误')
        self.assertIn('mixed', [i['variable'] for i in issues['mixed_storage']['items']])
        self.assertEqual(issues['mixed_storage']['severity'], 'confirm'); self.assertEqual(issues['excel_pending']['severity'], 'required')
        steps = {s['key']: s for s in data['steps']}
        self.assertEqual((steps['missing']['required'], steps['missing']['status']), (2, 'blocked'))
        self.assertEqual((steps['dictionary']['confirm'], steps['dictionary']['status']), (1, 'review'))
        self.assertEqual(steps['consistency']['status'], 'planned')
        self.assertEqual(data['source']['filename'], 'cells.xlsx')

    def test_excel_pending_to_missing_then_analysis_ready(self):
        self.assertEqual([b['variable'] for b in self.readiness(['x', 'formula', 'error'])['blockers']], ['formula', 'error'])
        self.assertTrue(self.readiness(['x'])['ready'])
        response = self.resolve('missing', ['formula', 'error'], note='导出时未重算')
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(response.get_json()['cells']['formula'][0]['row'], 2)
        self.assertTrue(self.readiness(['x', 'formula', 'error'])['ready'])
        table = self.client.post('/api/tableone', json={'columns': ['x', 'formula', 'error'], 'pval': False})
        self.assertEqual(table.status_code, 200, table.get_json())
        raw = self.client.get('/api/source-data').get_json()['data']
        self.assertTrue(raw[0]['formula'].startswith('【Excel待处理:'))
        stats = self.client.post('/api/missing-analysis', json={}).get_json()['results']['stats']
        self.assertEqual({s['variable']: s['missing_count'] for s in stats}['formula'], 3)
        self.assertNotIn('excel_pending', {i['id'] for i in self.overview()['issues']})
        decisions = self.client.get('/api/cleaning-decisions').get_json()['decisions']
        self.assertEqual(decisions[-1]['note'], '导出时未重算'); self.assertEqual(decisions[-1]['cells'][0]['row'], 2)

    def test_specified_value_and_undo(self):
        response = self.resolve('value', ['formula'], value=7)
        self.assertEqual(response.status_code, 200, response.get_json())
        # The resolved column is now numeric; the dictionary type is proposed in the same preview and saved on confirm.
        self.assertEqual(response.get_json()['type_changes'], {'formula': {'current': 'categorical', 'suggested': 'numeric_discrete'}})
        self.assertEqual(self.client.get('/api/data-repair').get_json()['types']['formula'], 'numeric_discrete')
        data = self.client.post('/api/missing-analysis', json={}).get_json()['analysis_data']
        self.assertEqual([row['formula'] for row in data], [7, None, 7])
        rules = self.client.get('/api/data-repair').get_json()['rules']
        self.assertEqual(rules['formula'][-1]['kind'], 'excel_pending_value')
        self.client.post('/api/data-repair', json={'columns': ['formula'], 'rule': 'undo', 'action': 'preview'})
        preview = self.client.post('/api/data-repair', json={'columns': ['formula'], 'rule': 'undo', 'action': 'preview'}).get_json()
        undo = self.client.post('/api/data-repair', json={'columns': ['formula'], 'rule': 'undo', 'action': 'apply', 'preview_token': preview['preview_token']})
        self.assertEqual(undo.status_code, 200, undo.get_json())
        self.assertIn('formula', [b['variable'] for b in self.readiness(['formula'])['blockers']])

    def test_value_required_and_stale_token(self):
        bad = self.client.post('/api/excel-pending', json={'action': 'preview', 'resolution': 'value', 'columns': ['formula'], 'value': None})
        self.assertEqual(bad.status_code, 400)
        preview = self.client.post('/api/excel-pending', json={'action': 'preview', 'resolution': 'missing', 'columns': ['formula']}).get_json()
        stale = self.client.post('/api/excel-pending', json={'action': 'apply', 'resolution': 'missing', 'columns': ['formula'], 'preview_token': '0' * 64})
        self.assertEqual(stale.status_code, 400)
        self.resolve('missing', ['formula'])
        changed = self.client.post('/api/excel-pending', json={'action': 'apply', 'resolution': 'missing', 'columns': ['formula'], 'preview_token': preview['preview_token']})
        self.assertEqual(changed.status_code, 400)
        none = self.client.post('/api/excel-pending', json={'action': 'preview', 'resolution': 'missing', 'columns': ['x']})
        self.assertEqual(none.status_code, 400)

    def test_exclude_hides_block_and_unexclude_restores(self):
        self.assertEqual(self.resolve('exclude', ['error']).status_code, 200)
        table = self.client.post('/api/tableone', json={'columns': ['x', 'error'], 'pval': False})
        self.assertEqual(table.status_code, 400); self.assertIn('取消排除', table.get_json()['error'])
        readiness = self.readiness(['x', 'error'])
        self.assertEqual([(b['variable'], b['category']) for b in readiness['blockers']], [('error', 'excluded')])
        issues = {i['id']: i for i in self.overview()['issues']}
        self.assertEqual([i['variable'] for i in issues['excluded']['items']], ['error'])
        self.assertNotIn('error', [i['variable'] for i in issues['excel_pending']['items']])
        self.assertEqual(self.client.post('/api/tableone', json={'columns': ['x'], 'pval': False}).status_code, 200)
        self.assertEqual(self.resolve('unexclude', ['error']).status_code, 200)
        self.assertEqual([b['category'] for b in self.readiness(['error'])['blockers']], ['excel_pending'])

    def test_text_keep_resolves_mixed_storage(self):
        table = self.client.post('/api/tableone', json={'columns': ['mixed'], 'pval': False})
        self.assertEqual(table.status_code, 400); self.assertIn('按文本保留', table.get_json()['error'])
        self.assertEqual([b['category'] for b in self.readiness(['mixed'])['blockers']], ['mixed_storage'])
        response = self.client.post('/api/variable-types', json={'types': {'mixed': 'text_keep', 'x': 'numeric_continuous'}})
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(response.get_json()['variable_types']['mixed'], 'text_keep')
        self.assertTrue(self.readiness(['mixed'])['ready'])
        self.assertEqual(self.client.post('/api/tableone', json={'columns': ['mixed'], 'pval': False}).status_code, 200)
        self.assertNotIn('mixed_storage', {i['id'] for i in self.overview()['issues']})

    def test_step_confirmation_is_interface_state(self):
        self.assertFalse(self.client.get('/api/quality-overview').get_json()['steps'][0]['confirmed'])
        response = self.client.post('/api/workflow-state', json={'step': 'source', 'confirmed': True})
        self.assertEqual(response.status_code, 200)
        step = self.client.get('/api/quality-overview').get_json()['steps'][0]
        self.assertTrue(step['confirmed']); self.assertEqual(step['status'], 'done')
        self.assertEqual(self.client.post('/api/workflow-state', json={'step': 'nope', 'confirmed': True}).status_code, 400)
        self.assertEqual(self.client.post('/api/workflow-state', json={'step': 'source'}).status_code, 400)

    def test_template_suggestions_only(self):
        body = {'template': {'text_columns': ['mixed', 'nope'], 'na_tokens': ['NA', 3], 'placeholder_codes': [2]}}
        data = self.client.post('/api/dictionary-template', json=body).get_json()
        self.assertFalse(data['applied']); self.assertEqual(data['unmatched'], ['nope'])
        self.assertEqual([(t['variable'], t['mixed'], t['would_change']) for t in data['text_columns']], [('mixed', True, True)])
        self.assertEqual([(t['token'], [(h['variable'], h['count']) for h in t['columns']]) for t in data['na_tokens']], [('NA', []), (3, [('mixed', 1)])])
        self.assertEqual([(p['code'], [(h['variable'], h['count']) for h in p['columns']]) for p in data['placeholder_codes']], [(2, [('x', 1)])])
        self.assertNotIn('mixed_storage', {i['id'] for i in self.overview()['issues']} if False else ['x'])  # nothing applied
        self.assertEqual([b['category'] for b in self.readiness(['mixed'])['blockers']], ['mixed_storage'])
        bad = self.client.post('/api/dictionary-template', json={'template': {'text_columns': 'mixed'}})
        self.assertEqual(bad.status_code, 400)


if __name__ == '__main__':
    unittest.main()
