from cleaning_test_helpers import missing_policy_request
import io,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from workbench.medstat_ui import create_app

class AuditGuards(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.app=create_app(self.tmp.name,'test');self.c=self.app.test_client();self.c.post('/login',data={'token':'test'})
  self.c.post('/api/upload',data={'file':(io.BytesIO(b'x,y\n1,2\n2,3\n,4\n4,7\n5,8\n6,10\n'),'data.csv')})
  self.c.post('/api/variable-types',json={'types':{'x':'numeric_continuous','y':'numeric_continuous'}})
 def test_stale_imputation_cannot_replace_dataset(self):
  r=self.c.post('/api/mice-impute',json={'m':2,'target_columns':['x'],'predictor_columns':['y']})
  self.assertEqual(r.status_code,200,r.json)
  source=next(Path(self.tmp.name).rglob('data.pkl'));original=source.read_bytes()
  missing_policy_request(self.c,json={'columns':['y'],'codes':[-999],'action':'apply'})
  r=self.c.post('/api/apply-mice-dataset',json={'dataset_index':0})
  self.assertEqual(r.status_code,400,r.json);self.assertEqual(source.read_bytes(),original)
 def test_current_application_and_invalid_indices(self):
  r=self.c.post('/api/mice-impute',json={'m':2,'target_columns':['x'],'predictor_columns':['y']});self.assertEqual(r.status_code,200,r.json)
  for value in [-1,True,'0',2]:self.assertEqual(self.c.post('/api/apply-mice-dataset',json={'dataset_index':value}).status_code,400)
  source=next(Path(self.tmp.name).rglob('data.pkl'));original=source.read_bytes()
  for _ in range(2):self.assertEqual(self.c.post('/api/apply-mice-dataset',json={'dataset_index':0}).status_code,200)
  self.assertEqual(source.read_bytes(),original)
 def test_frontend_content_participates_in_build_identity(self):
  from src.core.result_store import program_revision
  old=program_revision();reader=Path.read_bytes
  def changed(path):
   data=reader(path)
   return data+b'changed' if path.name=='index.html' else data
  with patch.object(Path,'read_bytes',changed):self.assertNotEqual(program_revision(),old)
  self.assertEqual(self.c.get('/api/health').json['build'],old[:10])

 def test_numeric_group_with_missing_arm_not_silently_dropped(self):
  import pandas as pd
  from src.analysis.group_analysis import GroupAnalyzer
  df=pd.DataFrame({'group':['a','a','b','b','c','c'],'score':[1.,2.,3.,4.,None,None]})
  result=GroupAnalyzer(df,{'group':'categorical','score':'numeric_continuous'},'group').analyze_numeric('score')
  self.assertEqual(len(result['groups']),3)
  self.assertEqual(result['groups']['c']['n'],0)
  self.assertEqual(result['tests']['anova']['status'],'not_estimable')
  self.assertIsNone(result['tests']['anova']['p_value'])
