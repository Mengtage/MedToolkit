import io,tempfile,unittest
from workbench.medstat_ui import create_app

class Structural(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.c=create_app(self.tmp.name,'t').test_client();self.c.post('/login',data={'token':'t'})
  csv='x,y\n1,不适用\n2,\n3,3\n4,不适用\n5,5\n6,6\n'
  self.c.post('/api/upload',data={'file':(io.BytesIO(csv.encode()),'test.csv')})
 def apply(self,rule):
  body={'columns':['y'],'rule':rule,'action':'preview'};p=self.c.post('/api/data-repair',json=body);self.assertEqual(p.status_code,200)
  body.update(action='apply',preview_token=p.json['preview_token']);r=self.c.post('/api/data-repair',json=body);self.assertEqual(r.status_code,200);return p.json
 def stats(self):return next(r for r in self.c.post('/api/missing-analysis',json={}).json['results']['stats'] if r['variable']=='y')
 def test_preview_counts_explicit_mark_and_undo(self):
  original=self.c.get('/api/source-data').json
  preview=self.apply({'kind':'structural','code':'不适用'});self.assertEqual(preview['changes'][0]['changed'],2)
  row=self.stats();self.assertEqual((row['missing_count'],row['structural_count'],row['applicable_count'],row['missing_percent']),(1,2,4,25))
  self.assertEqual(self.c.get('/api/source-data').json,original)
  for strategy in ['bayesian_ridge','r_mice']:
   r=self.c.post('/api/mice-impute',json={'target_columns':['y'],'predictor_columns':['x'],'strategy':strategy});self.assertEqual(r.status_code,400);self.assertIn('结构性不适用',r.json['error'])
  self.assertEqual(self.c.post('/api/tableone',json={'columns':['x'],'pval':False}).status_code,200)
  self.apply('undo');self.assertEqual(self.stats()['structural_count'],0)
 def test_rule_roundtrip_and_missing_policy_cannot_erase_structural(self):
  self.apply({'kind':'structural','code':'不适用'});plan=self.c.get('/api/cleaning-plan').json['plan']
  from src.analysis.quality_control import MissingDataAnalyzer
  import pandas as pd
  marker='【结构性不适用】"不适用"'
  self.assertEqual(MissingDataAnalyzer(pd.DataFrame({'y':[marker]}),{'y':[marker]}).normalized_data().iloc[0,0],marker)
  self.apply('undo')
  body={'plan':plan,'action':'preview'};r=self.c.post('/api/cleaning-plan',json=body);self.assertEqual(r.status_code,200)
  body.update(action='apply',preview_token=r.json['preview_token']);self.assertEqual(self.c.post('/api/cleaning-plan',json=body).status_code,200)
  self.assertEqual(self.stats()['structural_count'],2)

 def test_no_applicable_records_is_not_zero_missing_rate(self):
  self.c.post('/api/upload',data={'file':(io.BytesIO('y\n不适用\n不适用\n'.encode()),'all-structural.csv')})
  self.apply({'kind':'structural','code':'不适用'})
  results=self.c.post('/api/missing-analysis',json={}).json['results']
  self.assertIsNone(results['missing_rate'])
  row=results['stats'][0]
  self.assertEqual((row['missing_count'],row['structural_count'],row['applicable_count']),(0,2,0))
  self.assertIsNone(row['missing_percent'])
  self.apply('undo')
  results=self.c.post('/api/missing-analysis',json={}).json['results']
  self.assertEqual(results['missing_rate'],0)
  self.assertEqual(results['stats'][0]['missing_percent'],0)
