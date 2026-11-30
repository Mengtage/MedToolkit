import io
import tempfile
import unittest
from datetime import datetime
import pandas as pd
from workbench.medstat_ui import create_app

class DataRepair(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.app=create_app(self.tmp.name,'test')
        self.client=self.app.test_client()
        self.client.post('/login',data={'token':'test'})
        self.client.post('/api/upload',data={'file':(io.BytesIO(b'x,y\n1,2\nBAD,4\n3,6\n'),'data.csv')})
    def tearDown(self):self.tmp.cleanup()
    def test_preview_apply_stale_and_reset(self):
        body=dict(columns=['x'],rule='numeric',action='preview')
        r=self.client.post('/api/data-repair',json=body).get_json()
        self.assertTrue(r['blocked']);self.assertEqual(r['changes'][0]['invalid'],1)
        body.update(rule='numeric_invalid_missing')
        r=self.client.post('/api/data-repair',json=body).get_json()
        self.assertEqual(self.client.get('/api/data-repair').get_json()['rules'],{})
        body.update(action='apply',preview_token=r['preview_token'])
        self.assertEqual(self.client.post('/api/data-repair',json=body).status_code,200)
        self.assertEqual(self.client.post('/api/data-repair',json=body).status_code,400)
        body.update(action='preview',rule='reset')
        r=self.client.post('/api/data-repair',json=body).get_json()
        body.update(action='apply',preview_token=r['preview_token'])
        self.assertEqual(self.client.post('/api/data-repair',json=body).status_code,200)
        self.assertEqual(self.client.get('/api/data-repair').get_json()['rules'],{})
    def test_dates_never_become_numeric_and_source_unchanged(self):
        from src.core.data_repair import repair
        source=pd.DataFrame({'x':[datetime(2020,1,1),' 2 ', 'bad',None]})
        saved=source.copy(deep=True)
        result, changes=repair(source,{'x':'numeric_invalid_missing'})
        self.assertEqual(changes[0]['invalid'],2)
        self.assertTrue(pd.isna(result.x.iloc[0]));self.assertEqual(result.x.iloc[1],2)
        pd.testing.assert_frame_equal(source,saved)

    def test_type_changes_do_not_overwrite_observations(self):
        from pathlib import Path
        with self.client.session_transaction() as session:
            sid=session['id']
        paths=list(Path(self.tmp.name).rglob('data.pkl'))
        self.assertEqual(len(paths),1)
        original=paths[0].read_bytes()
        body=dict(columns=['x'],rule='numeric_invalid_missing',action='preview')
        preview=self.client.post('/api/data-repair',json=body).get_json()
        body.update(action='apply',preview_token=preview['preview_token'])
        self.client.post('/api/data-repair',json=body)
        response=self.client.post('/api/variable-types',json={'types':{'x':'numeric_continuous'}})
        self.assertEqual(response.status_code,200)
        self.assertEqual(paths[0].read_bytes(),original)
        refreshed=self.client.post('/api/missing-analysis',json={}).get_json()
        self.assertIsNone(refreshed['analysis_data'][1]['x'])
        self.assertEqual(refreshed['analysis_data'][0]['x'],1)
