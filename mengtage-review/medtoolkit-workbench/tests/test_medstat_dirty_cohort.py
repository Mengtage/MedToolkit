from cleaning_test_helpers import missing_policy_request
import io,json,tempfile,unittest
from datetime import datetime
from pathlib import Path
import numpy as np
import pandas as pd
from workbench.medstat_ui import create_app

class DirtyCohort(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.app=create_app(self.tmp.name,'t');self.client=self.app.test_client();self.client.post('/login',data={'token':'t'})
 def upload(self,df):
  raw=io.BytesIO();df.to_excel(raw,index=False)
  r=self.client.post('/api/upload',data={'file':(io.BytesIO(raw.getvalue()),'dirty.xlsx')});self.assertEqual(r.status_code,200,r.text)
  return r.json
 def test_many_mixed_columns_and_text_strata(self):
  n=80;df=pd.DataFrame({'age':np.arange(n,dtype=float)+20,'group':[0,1]*40})
  for i in range(35):df[f'测量_{i}']=np.arange(n,dtype=float)+i/10
  for i in range(15):df[f'整列缺失_{i}']=np.nan
  # >10 unique levels: inferred TEXT, still selectable as an explicit grouping.
  df['mixed_text_group']=pd.Series(([datetime(2020,1,j+1) for j in range(10)]+list(range(10)))*4,dtype=object)
  df['mixed_category']=pd.Series([datetime(2021,1,1),1,'1',None]*20,dtype=object)
  data=self.upload(df);self.assertEqual(data['variable_types']['mixed_text_group'],'text')
  for route in ['tableone','group-analysis']:
   r=self.client.post('/api/'+route,json={'group_by':'mixed_text_group'})
   self.assertEqual(r.status_code,400,r.text[:700]);self.assertEqual(len(r.json['issues']),2)
   r=self.client.post('/api/'+route,json={'group_by':'group','columns':['age']})
   self.assertEqual(r.status_code,200,r.text[:700])
 def test_mice_missing_codes_numeric_misclassification_and_exclusion(self):
  df=pd.DataFrame({'age':[20.,30.,None,40.,50.,60.], 'weight':[50.,60.,65.,70.,80.,90.], '全空':[None]*6,'隐含缺失':['unknown']*6,'错误数值':[datetime(2020,1,1),1,2,3,4,5]})
  data=self.upload(df);self.assertEqual(data['missing_counts']['隐含缺失'],0)
  policy=missing_policy_request(self.client,json={'columns':['隐含缺失'],'codes':['unknown'],'action':'apply'}).get_json()
  self.assertEqual(policy['changes'][0]['after'],6)
  with self.client.session_transaction() as sess:sid=sess['id']
  typesfile=Path(self.tmp.name)/sid/'variable_types.json';types=json.loads(typesfile.read_text());types['错误数值']='numeric_continuous';typesfile.write_text(json.dumps(types))
  r=self.client.post('/api/mice-impute',json={'m':2,'target_columns':['age'],'predictor_columns':['weight','错误数值']})
  self.assertEqual(r.status_code,400);self.assertIn('错误数值',r.json['error'])
  r=self.client.post('/api/mice-impute',json={'m':2,'target_columns':['age'],'predictor_columns':['weight']})
  self.assertEqual(r.status_code,200,r.text);self.assertEqual(r.json['m'],2)
 def test_model_string_labels_and_complete_case_mapping(self):
  df=pd.DataFrame({'结局':['是','否']*10,'prediction':np.linspace(.1,.9,20),'无关错误列':[datetime(2020,1,1),1]*10})
  df.loc[0,'prediction']=None;self.upload(df)
  r=self.client.post('/api/model-evaluation',json={'outcome_var':'结局','prediction_var':'prediction','positive_label':'是'})
  self.assertEqual(r.status_code,200,r.text);self.assertEqual(r.json['n_used'],19);self.assertEqual(r.json['n_dropped'],1)
  self.assertEqual(self.client.post('/api/model-evaluation',json={'outcome_var':'结局','prediction_var':'prediction'}).status_code,400)
 def test_guide_versions_sources_and_build(self):
  text=self.client.get('/').text
  for expected in ['IterativeImputer','sample_posterior=True','10.18637','Barnard','statsmodels','evalPositiveLabel','buildIdentity']:
   # JSS article link is canonical rather than its DOI
   if expected=='10.18637':expected='v045i03'
   self.assertIn(expected,text)
  self.assertEqual(len(self.client.get('/api/health').json['build']),10)

 def test_model_nonzero_binary_codes_and_boolean(self):
  for labels,positive in [([1.,2.]*10,'2'),([True,False]*10,'true')]:
   self.upload(pd.DataFrame({'result':labels,'prob':np.linspace(.1,.9,20)}))
   r=self.client.post('/api/model-evaluation',json={'outcome_var':'result','prediction_var':'prob','positive_label':positive})
   self.assertEqual(r.status_code,200,r.text)
