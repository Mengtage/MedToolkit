import io
import unittest
from datetime import time
from test_medstat_data_repair import DataRepair

class CleaningWorkflow(DataRepair):
    def apply_rule(self,rule):
        body={'columns':['x'],'rule':rule,'action':'preview'}
        preview=self.client.post('/api/data-repair',json=body).get_json()
        self.assertFalse(preview['blocked'])
        body.update(action='apply',preview_token=preview['preview_token'])
        response=self.client.post('/api/data-repair',json=body)
        self.assertEqual(response.status_code,200,response.get_json())
        return response.get_json()

    def test_mapping_chain_undo_and_source(self):
        self.apply_rule('trim')
        self.apply_rule({'kind':'mapping','pairs':[['BAD','5']]})
        self.apply_rule('numeric')
        data=self.client.post('/api/missing-analysis',json={}).get_json()['analysis_data']
        self.assertEqual(data[1]['x'],5)
        self.assertEqual(self.client.get('/api/source-data').get_json()['data'][1]['x'],'BAD')
        self.apply_rule('undo'); self.apply_rule('undo')
        self.assertEqual(self.client.get('/api/data-repair').get_json()['rules']['x'],['trim'])

    def test_missing_preview_required_and_stale(self):
        body={'columns':['x'],'codes':['BAD'],'action':'apply'}
        self.assertEqual(self.client.post('/api/missing-policy',json=body).status_code,400)
        body['action']='preview';preview=self.client.post('/api/missing-policy',json=body).get_json()
        self.apply_rule('trim')
        body.update(action='apply',preview_token=preview['preview_token'])
        self.assertEqual(self.client.post('/api/missing-policy',json=body).status_code,400)

    def test_history_restores_observations_and_rules(self):
        self.apply_rule({'kind':'mapping','pairs':[['BAD','5']]})
        entries=self.client.get('/api/cleaning-history').get_json()['versions']
        self.client.post('/api/cleaning-history',json={'id':entries[-1]['id']})
        self.assertEqual(self.client.get('/api/data-repair').get_json()['rules'],{})
        self.assertEqual(self.client.get('/api/source-data').get_json()['data'][1]['x'],'BAD')

    def test_time_serialization_and_favicon(self):
        with self.app.app_context():
            self.assertIn('08:30:00',self.app.json.dumps({'time':time(8,30)}))
        self.assertEqual(self.client.get('/favicon.ico').status_code,404)

    def test_date_parser_reports_failure_without_losing_value(self):
        from src.core.data_repair import repair
        import pandas as pd
        frame=pd.DataFrame({'x':['08:30','bad']})
        result,report=repair(frame,{'x':[{'kind':'time','format':'%H:%M'}]})
        self.assertEqual(result.x.iloc[0],time(8,30))
        self.assertEqual(result.x.iloc[1],'bad')
        self.assertTrue(report[0]['blocked'])
