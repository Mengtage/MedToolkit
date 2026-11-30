import io
import json
import tempfile
import unittest
import zipfile
from workbench.medstat_ui import create_app

class BasicRegistry(unittest.TestCase):
    def test_basic_outputs_are_versioned_and_exported(self):
        with tempfile.TemporaryDirectory() as tmp:
            app=create_app(tmp,'basic');client=app.test_client();client.post('/login',data={'token':'basic'})
            client.post('/api/upload',data={'file':(io.BytesIO(b'age,weight,group\n1,3,a\n2,5,a\n3,4,a\n4,8,b\n5,7,b\n6,12,b\n'),'basic.csv')})
            calls={'normality':{'variable':'age'},'ttest':{'type':'paired','group1':'age','group2':'weight'},
                   'anova':{'continuous_var':'age','group_var':'group'},'correlation':{'var1':'age','var2':'weight'},
                   'proportion':{'n_success':5,'n_trials':10},'multiple-comparison':{'p_values':[.01,.2]},
                   'effect-size':{'type':'eta_squared','f_stat':3,'df_between':1,'df_within':4}}
            ids=set()
            for route,payload in calls.items():
                response=client.post('/api/stats/'+route,json=payload)
                body=response.get_json();self.assertTrue(body.get('success'),body)
                self.assertEqual(body['analysis_run']['state'],'current');ids.add(body['analysis_run']['run_id'])
            exported=client.post('/api/export/all',json={'format':'zip'})
            self.assertEqual(exported.status_code,200)
            with zipfile.ZipFile(io.BytesIO(exported.data)) as archive:
                manifest=json.loads(archive.read('manifest.json'))
                self.assertEqual({r['run_id'] for r in manifest['runs']},ids)
                for item in manifest['files']:
                    if item['kind']=='run_record':
                        record=json.loads(archive.read(item['path']))
                        self.assertTrue(record['result']['success'])
                        self.assertTrue(record['configuration']['parameters'])
            failure=client.post('/api/stats/correlation',json={'var1':'age','var2':'absent'}).get_json()
            self.assertEqual(failure['analysis_run']['state'],'failed')
            self.assertEqual(client.post('/api/export/all',json={'format':'zip'}).status_code,400)
if __name__=='__main__':unittest.main()
