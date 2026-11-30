import io,json,os,subprocess,sys,tempfile,unittest
from pathlib import Path
from workbench.medstat_ui import create_app

class DatasetConcurrency(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.app=create_app(self.tmp.name,'t');self.c=self.app.test_client();self.c.post('/login',data={'token':'t'})
  self.c.post('/api/upload',data={'file':(io.BytesIO(b'x,y\n1,2\n3,4\n'),'a.csv')})
  with self.c.session_transaction() as session:self.folder=Path(self.tmp.name)/session['id']
 def test_busy_conflict_readonly_source_and_release(self):
  from src.core.dataset_lock import acquire,release
  lock=acquire(self.folder)
  try:
   result=self.c.post('/api/missing-policy',json={'columns':['x'],'codes':[1],'action':'preview'})
   self.assertEqual(result.status_code,409);self.assertEqual(result.json['code'],'dataset_busy')
   self.assertEqual(self.c.get('/api/source-data').status_code,200)
   other=self.app.test_client();other.post('/login',data={'token':'t'})
   self.assertFalse(other.get('/api/workspace').json['loaded'])
  finally:release(lock)
  self.assertEqual(self.c.get('/api/workspace').status_code,200)
 def test_exception_rolls_back_both_files(self):
  from src.core.cleaning_history import transaction
  from src.core.result_store import atomic_json
  with self.assertRaises(RuntimeError):
   with transaction(self.folder,'测试失败'):
    atomic_json(self.folder/'result_repair_rules.json',{'x':['trim']})
    atomic_json(self.folder/'result_missing_policy.json',{'y':[2]})
    raise RuntimeError('interrupted')
  plan=self.c.get('/api/cleaning-plan').json['plan']
  self.assertEqual(plan['repair_rules'],{});self.assertEqual(plan['missing_policy'],{})
 def test_process_death_recovers_before_next_read(self):
  import src.core.cleaning_history as history
  module_root=Path(history.__file__).parents[2]
  code="""import os,sys
from pathlib import Path
from src.core.dataset_lock import acquire
from src.core.cleaning_history import transaction
from src.core.result_store import atomic_json
folder=Path(sys.argv[1]);handle=acquire(folder)
with transaction(folder,'故障注入'):
 atomic_json(folder/'result_repair_rules.json',{'x':['trim']})
 os._exit(23)
"""
  result=subprocess.run([sys.executable,'-c',code,str(self.folder)],env={**os.environ,'PYTHONPATH':str(module_root)},capture_output=True)
  self.assertEqual(result.returncode,23,result.stderr.decode())
  self.assertTrue((self.folder/'.cleaning_pending.json').exists())
  plan=self.c.get('/api/cleaning-plan').json['plan']
  self.assertEqual(plan['repair_rules'],{});self.assertEqual(plan['missing_policy'],{})
  self.assertFalse((self.folder/'.cleaning_pending.json').exists())
