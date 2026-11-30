import io,tempfile,unittest
from workbench.medstat_ui import create_app
from cleaning_test_helpers import missing_policy_request
class RunHistory(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.c=create_app(self.tmp.name,'t').test_client();self.c.post('/login',data={'token':'t'})
  self.c.post('/api/upload',data={'file':(io.BytesIO(b'x,y\n1,2\n2,5\n3,5\n4,9\n5,10\n6,11\n'),'data.csv')})
 def test_restore_input_then_rerun_immutable_configuration(self):
  config={'y_var':'y','X_vars':['x']}
  first=self.c.post('/api/regression/ols',json=config);self.assertEqual(first.status_code,200)
  runs=self.c.get('/api/run-history').json['runs'];old=runs[0];self.assertTrue(old['input_snapshot_id'])
  saved=self.c.get('/api/run-history?run_id='+old['run_id']).json['record']
  missing_policy_request(self.c,json={'columns':['x'],'codes':[6],'action':'apply'})
  self.assertEqual(self.c.get('/api/workspace').json['missing_counts']['x'],1)
  restored=self.c.post('/api/run-history',json={'run_id':old['run_id']}).json
  self.assertEqual(self.c.get('/api/workspace').json['missing_counts']['x'],0)
  new=self.c.post(saved['configuration']['endpoint'],json=saved['configuration']['parameters'],headers={'X-Medstat-Revision':restored['current_revision']})
  self.assertEqual(new.status_code,200);self.assertNotEqual(new.json['analysis_run']['run_id'],old['run_id'])
  self.assertEqual(self.c.get('/api/run-history?run_id='+old['run_id']).json['record'],saved)
 def test_changed_input_rejects_replay_and_bad_id(self):
  self.c.post('/api/regression/ols',json={'y_var':'y','X_vars':['x']})
  key=self.c.get('/api/run-history').json['runs'][0]['run_id']
  restored=self.c.post('/api/run-history',json={'run_id':key}).json
  missing_policy_request(self.c,json={'columns':['x'],'codes':[6],'action':'apply'})
  self.assertEqual(self.c.post('/api/regression/ols',json={'y_var':'y','X_vars':['x']},headers={'X-Medstat-Revision':restored['current_revision']}).status_code,409)
  self.assertEqual(self.c.get('/api/run-history?run_id=../other').status_code,400)
