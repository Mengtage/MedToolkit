import io
import json
import tempfile
import unittest
from pathlib import Path
import numpy as np
import pandas as pd
from workbench.medstat_ui import create_app

class TrialRegressionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.app=create_app(self.tmp.name,'test-token');self.client=self.app.test_client()
        self.client.post('/login',data={'token':'test-token'})

    def upload(self, df):
        response=self.client.post('/api/upload',data={'file':(io.BytesIO(df.to_csv(index=False).encode()),'trial.csv')})
        self.assertEqual(response.status_code,200)
        return response.get_json()

    def test_names_bool_string_and_small_continuous_samples(self):
        from src.core.variable_types import VariableTypeDetector
        df=pd.DataFrame({'triglyceride':[1.2,2.3,3.4], 'stage':[1,2,3], 'dosage':[.2,.3,.4],
            'flag':pd.Series([True,False,True],dtype='boolean'), 'treatment_date':pd.date_range('2020-01-01',periods=3),
            'label':pd.Series(['a','b','a'],dtype='str'), 'patient_id':[1,2,3], 'empty':[None]*3})
        actual=VariableTypeDetector(df).get_types()
        self.assertEqual(actual,dict(triglyceride='numeric_continuous',stage='categorical',dosage='numeric_continuous',
            flag='boolean',treatment_date='datetime',label='categorical',patient_id='text',empty='text'))

    def test_strict_json_and_null_display_contract(self):
        raw=self.app.json.dumps({'values':[float('nan'),float('inf'),np.float64('-inf'),pd.NA,np.int64(4)]})
        self.assertEqual(json.loads(raw,parse_constant=lambda x:self.fail(x)),{'values':[None,None,None,None,4]})
        self.upload(pd.DataFrame({'age':[20.,21.,22.]}))
        response=self.client.post('/api/distribution-diagnostics',json={'targets':['age']})
        self.assertEqual(response.status_code,200,response.text)
        payload=json.loads(response.text,parse_constant=lambda x:self.fail(x))
        self.assertIsNone(payload['results'][0]['kurtosis'])

    def test_object_numeric_and_nullable_tableone(self):
        from src.analysis.tableone import TableOne
        for dtype in ['object','Float64']:
            df=pd.DataFrame({'age':pd.Series([1.,2.,3.,4.,5.,6.],dtype=dtype),'group':['a']*3+['b']*3})
            result=TableOne(df,{'age':'numeric_continuous','group':'categorical'},'group').generate()
            self.assertEqual(len(result['table']),2)
            self.assertTrue(np.isfinite(result['table']['sd']).all())

    def test_empty_and_constant_tableone(self):
        self.upload(pd.DataFrame({'group':[1,1,2,2,3,3], 'age':[5]*6,'empty':[None]*6}))
        response=self.client.post('/api/tableone',json={'group_by':'group'})
        self.assertEqual(response.status_code,200,response.text)
        self.assertIn('不可估计',response.text)
        self.upload(pd.DataFrame({'empty':[None,None]}))
        response=self.client.post('/api/tableone',json={})
        self.assertEqual(response.status_code,200,response.text)

    def test_partial_type_update_preserves_saved_and_rejects_bad(self):
        self.upload(pd.DataFrame({'a':[1,2,3],'b':[3,4,5],'text':['a','b','c']}))
        self.client.post('/api/variable-types',json={'types':{'a':'categorical'}})
        response=self.client.post('/api/variable-types',json={'types':{'b':'numeric_continuous'}})
        self.assertEqual(response.get_json()['variable_types']['a'],'categorical')
        self.assertEqual(self.client.post('/api/variable-types',json={'types':{'text':'numeric_continuous'}}).status_code,400)
        self.assertEqual(self.client.post('/api/variable-types',json={'types':{'a':'nonsense'}}).status_code,400)

    def test_imputation_names_empty_columns(self):
        self.upload(pd.DataFrame({'age':[20.,30.,40.],'空列':[None]*3}))
        self.client.post('/api/variable-types',json={'types':{'空列':'numeric_continuous'}})
        response=self.client.post('/api/mice-impute',json={'m':2,'target_columns':['空列'],'predictor_columns':['age']})
        self.assertEqual(response.status_code,400)
        self.assertIn('空列',response.get_json()['error'])
