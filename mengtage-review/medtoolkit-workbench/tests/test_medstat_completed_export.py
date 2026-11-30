import io,tempfile,unittest
from pathlib import Path
import pandas as pd
from workbench.medstat_ui import create_app

class CompletedExport(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.c=create_app(self.tmp.name,'t').test_client();self.c.post('/login',data={'token':'t'})
  frame=pd.DataFrame({'x':range(1,21),'y':[None if i%5==0 else i*2+i%3 for i in range(1,21)]})
  self.c.post('/api/upload',data={'file':(io.BytesIO(frame.to_csv(index=False).encode()),'sample.csv')})
  self.c.post('/api/variable-types',json={'types':{'x':'numeric_continuous','y':'numeric_continuous'}})
  r=self.c.post('/api/mice-impute',json={'m':2,'max_iter':3,'strategy':'bayesian_ridge','target_columns':['y'],'predictor_columns':['x']});self.assertEqual(r.status_code,200)
 def export(self,index):return self.c.post('/api/export/data',json={'use_imputed':True,'imputation_index':index,'format':'csv'})
 def test_each_index_matches_preview_no_original_fallback(self):
  for i in [0,1]:
   r=self.export(i);self.assertEqual(r.status_code,200)
   frame=pd.read_csv(io.BytesIO(r.data));self.assertEqual(frame.y.isna().sum(),0)
   preview=self.c.post('/api/apply-mice-dataset',json={'dataset_index':i}).json
   pd.testing.assert_frame_equal(frame,pd.DataFrame(preview['data']),check_dtype=False,rtol=1e-12)
  for i in [-1,2,'0',True]:self.assertEqual(self.export(i).status_code,400)
 def test_changed_input_rejects_completed_export(self):
  self.c.post('/api/variable-types',json={'types':{'x':'numeric_discrete','y':'numeric_continuous'}})
  self.assertEqual(self.export(0).status_code,400)
 def test_missing_completed_file_never_falls_back(self):
  with self.c.session_transaction() as session:sid=session['id']
  (Path(self.tmp.name)/sid/'imputed_1.pkl').unlink()
  self.assertEqual(self.export(1).status_code,400)
