import unittest
from test_medstat_data_repair import DataRepair

class WorkspaceResume(DataRepair):
    def test_resume_saved_rules_and_isolate_other_browser(self):
        initial=self.client.get('/api/workspace').get_json()
        self.assertTrue(initial['loaded']);self.assertEqual(initial['row_count'],3)
        plan=self.client.get('/api/cleaning-plan').get_json()['plan']
        plan['repair_rules']={'x':[{'kind':'mapping','pairs':[['BAD','9']]},'numeric']}
        preview=self.client.post('/api/cleaning-plan',json={'plan':plan}).get_json()
        self.client.post('/api/cleaning-plan',json={'plan':plan,'action':'apply','preview_token':preview['preview_token']})
        resumed=self.client.get('/api/workspace').get_json()
        self.assertEqual(resumed['workspace_id'],initial['workspace_id'])
        self.assertEqual(resumed['data'][1]['x'],9)
        self.assertEqual(self.client.get('/api/source-data').get_json()['data'][1]['x'],'BAD')
        other=self.app.test_client();self.assertEqual(other.get('/api/workspace').status_code,401)
        other.post('/login',data={'token':'test'})
        self.assertFalse(other.get('/api/workspace').get_json()['loaded'])
