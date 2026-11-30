import io,json,tempfile,unittest
from pathlib import Path
from datetime import datetime
import numpy as np
import pandas as pd
from workbench.medstat_ui import create_app

class EndpointAudit(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
  self.app=create_app(self.temp.name,'audit-token');self.client=self.app.test_client();self.client.post('/login',data={'token':'audit-token'})
  rng=np.random.default_rng(12);n=60
  self.df=pd.DataFrame({'age':rng.normal(50,10,n),'weight':rng.normal(65,8,n),'group':np.tile([0,1],30),'outcome':rng.binomial(1,.5,n),'stage':np.tile([1,2,3],20),'count':rng.poisson(3,n),'prediction':rng.uniform(.1,.9,n)})
  self.upload(self.df)
 def upload(self,df):
  b=io.BytesIO();df.to_excel(b,index=False)
  r=self.client.post('/api/upload',data={'file':(io.BytesIO(b.getvalue()),'audit.xlsx')});self.assertEqual(r.status_code,200,r.text)
 def call(self,route,data,expected=200):
  r=self.client.post('/api/'+route,json=data)
  self.assertEqual(r.status_code,expected,route+': '+r.data[:600].decode(errors='replace'))
  if r.is_json:
   body=json.loads(r.text,parse_constant=lambda v:self.fail(route+' nonfinite '+v))
   if expected==200:self.assertIsNot(body.get('success'),False,route+str(body))
  return r
 def test_normal_endpoint_matrix(self):
  matrix={
   'missing-analysis':{},'outlier-detection':{},'outlier-details':{'variable':'age'},
   'distribution-diagnostics':{'targets':['age']},'tableone':{'group_by':'group'},'group-analysis':{'group_by':'group'},'correlation-analysis':{},
   'stratified-analysis':{'group_var':'group','outcome_var':'outcome','strata_var':'stage'},
   'sensitivity-analysis':{'outcome_var':'age','group_var':'group','missing_col':'age'},
   'interaction-analysis':{'var1':'group','var2':'weight','outcome_var':'outcome'},
   'categorical-test':{'var_name':'outcome','group_var':'group'},'trend-test':{'group_var':'stage','outcome_var':'outcome'},
   'model-evaluation':{'outcome_var':'outcome','prediction_var':'prediction'},
   'regression/ols':{'y_var':'age','X_vars':['weight']},'regression/logit':{'y_var':'outcome','X_vars':['age','weight']},
   'regression/glm':{'y_var':'count','X_vars':['age'],'type':'poisson'},
   'regression/diagnostics':{},'stats/normality':{'variable':'age'},'stats/ttest':{'type':'independent','continuous_var':'age','group_by':'group'},
   'stats/anova':{'continuous_var':'age','group_var':'stage'},'stats/correlation':{'var1':'age','var2':'weight'},
   'stats/proportion':{'n_success':12,'n_trials':30},'stats/multiple-comparison':{'p_values':[.01,.04,.2]},
   'stats/effect-size':{'type':'eta_squared','f_stat':3,'df_between':2,'df_within':57},
   'mice-impute':{'m':2},'export/data':{'format':'csv'},'export/all':{'format':'zip'},
  }
  for route,payload in matrix.items():
   with self.subTest(route=route): self.call(route,payload,400 if route in ('mice-impute','export/all') else 200)
 def test_mixed_excel_tableone_and_groups(self):
  df=self.df.copy();df['mixed']=pd.Series([datetime(2020,1,1),1,'1']*20,dtype=object)
  self.upload(df)
  for route in ['tableone','group-analysis']:
   r=self.call(route,{'group_by':'group'},400);self.assertEqual(r.json['issues'][0]['variable'],'mixed')
   self.call(route,{'group_by':'group','columns':['age','weight']})
  r=self.client.post('/api/export/data',json={'format':'excel'})
  exported=pd.read_excel(io.BytesIO(r.data));self.assertIsInstance(exported['mixed'].iloc[0],datetime)
  self.assertEqual(exported['mixed'].iloc[1],1)
 def test_excluded_empty_column_retained(self):
  df=self.df.copy();df.loc[0:4,'age']=np.nan;df['m12_其他特殊情况']=np.nan;self.upload(df)
  self.call('mice-impute',{'m':2},400)
  r=self.call('mice-impute',{'m':2,'target_columns':['age'],'predictor_columns':['weight']})
  self.assertIn('m12_其他特殊情况',r.json['excluded_columns'])
  self.assertNotIn('age',r.json['excluded_columns'])
  exported=self.call('export/data',{'format':'excel','use_imputed':True})
  completed=pd.read_excel(io.BytesIO(exported.data));self.assertTrue(completed['age'].notna().all());self.assertTrue(completed['m12_其他特殊情况'].isna().all())
  pd.testing.assert_series_equal(completed.age.iloc[5:],df.age.iloc[5:],check_exact=False)
 def test_empty_and_constant_panels(self):
  df=pd.DataFrame({'age':[5.]*12,'weight':[None]*12,'group':[0]*4+[1]*4+[2]*4});self.upload(df)
  for route,payload in [('tableone',{'group_by':'group'}),('group-analysis',{'group_by':'group'}),('distribution-diagnostics',{'targets':['age']}),('missing-analysis',{}),('outlier-detection',{})]:
   with self.subTest(route=route):self.call(route,payload)
 def test_group_method_is_explicit_not_normality_selected(self):
  for choice,label in [('mean','Welch'),('rank','Mann-Whitney')]:
   result=self.call('group-analysis',{'group_by':'group','columns':['age'],'numeric_method':choice})
   self.assertIn(label,str(result.json))
  self.call('group-analysis',{'group_by':'group','columns':['age'],'numeric_method':'invalid'},400)

 def test_paired_rows_are_not_shifted(self):
  df=pd.DataFrame({'age':[1.,2.,None,4.,5.,6.],'weight':[1.,None,3.,5.,7.,8.]});self.upload(df)
  r=self.call('stats/ttest',{'type':'paired','group1':'age','group2':'weight'})
  from src.analysis.diagnostics import MeanComparisonTests
  expected=MeanComparisonTests.ttest_paired(np.array([1.,4.,5.,6.]),np.array([1.,5.,7.,8.]))
  self.assertAlmostEqual(r.json['results']['p_value'],expected['p_value'])
 def test_visualization_apply_and_invalid_inputs(self):
  for path in ['/api/health','/api/visualize/histogram/age','/api/visualize/boxplot/age?group_var=group','/api/visualize/scatter?x=age&y=weight']:
   with self.subTest(path=path):
    r=self.client.get(path);self.assertEqual(r.status_code,200,r.text[:200]);json.loads(r.text,parse_constant=lambda v:self.fail(v))
  dirty=self.df.copy();dirty.loc[0:4,'age']=np.nan;self.upload(dirty)
  self.call('mice-impute',{'m':2,'target_columns':['age'],'predictor_columns':['weight']});self.call('apply-mice-dataset',{'dataset_index':0})
  for path,payload in [('group-analysis',{'group_by':'absent'}),('tableone',{'group_by':'absent'}),('stats/ttest',{'type':'independent','continuous_var':'age','group1':'group','group2':'group'}),('mice-impute',{'exclude_columns':['absent']})]:
   with self.subTest(path=path):self.call(path,payload,400)
 def test_numeric_dates_are_rejected_with_column_name(self):
  df=self.df.copy();df['age']=pd.Series([datetime(2020,1,1),1,2]*20,dtype=object);self.upload(df)
  with self.client.session_transaction() as session:sid=session['id']
  p=Path(self.temp.name)/sid/'variable_types.json';types=json.loads(p.read_text());types['age']='numeric_continuous';p.write_text(json.dumps(types))
  r=self.call('tableone',{},400);self.assertIn('age',r.json['error']);self.assertIn('日期',r.json['error'])
