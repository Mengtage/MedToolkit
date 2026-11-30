import unittest
from test_medstat_data_repair import DataRepair

class CleaningPlan(DataRepair):
    def test_roundtrip_preview_apply_and_undo_history(self):
        source=self.client.get('/api/source-data').get_json()['data']
        original=self.client.get('/api/cleaning-plan').get_json()['plan']
        plan={**original,'repair_rules':{'x':[{'kind':'mapping','pairs':[['BAD','5']]},'numeric']},'missing_policy':{'x':[]}}
        body={'plan':plan,'action':'preview'}
        preview=self.client.post('/api/cleaning-plan',json=body).get_json()
        self.assertFalse(preview['blocked'])
        self.assertEqual(self.client.get('/api/cleaning-plan').get_json()['plan'],original)
        body.update(action='apply',preview_token=preview['preview_token'])
        self.assertEqual(self.client.post('/api/cleaning-plan',json=body).status_code,200)
        self.assertEqual(self.client.get('/api/cleaning-plan').get_json()['plan'],plan)
        self.assertEqual(self.client.get('/api/source-data').get_json()['data'],source)
        self.assertEqual(self.client.post('/api/cleaning-plan',json=body).status_code,400)
        history=self.client.get('/api/cleaning-history').get_json()['versions']
        self.client.post('/api/cleaning-history',json={'id':history[-1]['id']})
        self.assertEqual(self.client.get('/api/cleaning-plan').get_json()['plan'],original)

    def test_invalid_and_missing_columns_never_apply(self):
        original=self.client.get('/api/cleaning-plan').get_json()['plan']
        for plan in [{**original,'columns':['absent']},{**original,'repair_rules':{'x':['unknown']}},
                     {**original,'repair_rules':{'x':['numeric_invalid_missing']}},
                     {**original,'missing_policy':{'x':[{}]}},{**original,'schema_version':True}]:
            self.assertEqual(self.client.post('/api/cleaning-plan',json={'plan':plan}).status_code,400)
            self.assertEqual(self.client.get('/api/cleaning-plan').get_json()['plan'],original)

    def test_blocked_numeric_plan_is_not_saved(self):
        original=self.client.get('/api/cleaning-plan').get_json()['plan']
        plan={**original,'repair_rules':{'x':['numeric']}}
        preview=self.client.post('/api/cleaning-plan',json={'plan':plan}).get_json()
        self.assertTrue(preview['blocked']);self.assertEqual(preview['changes'][0]['failures'][0]['row'],3)
        response=self.client.post('/api/cleaning-plan',json={'plan':plan,'action':'apply','preview_token':preview['preview_token']})
        self.assertEqual(response.status_code,400)
        self.assertEqual(self.client.get('/api/cleaning-plan').get_json()['plan'],original)
