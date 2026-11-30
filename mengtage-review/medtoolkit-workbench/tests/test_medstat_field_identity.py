import io,tempfile,unittest
from workbench.medstat_ui import create_app
class FieldIdentity(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.client=create_app(self.tmp.name,'t').test_client();self.client.post('/login',data={'token':'t'})
 def upload(self,content):
  r=self.client.post('/api/upload',data={'file':(io.BytesIO(content),'source.csv')});self.assertEqual(r.status_code,200,r.json);return r.json
 def test_duplicates_are_visible_and_rules_cannot_cross_sources(self):
  data=self.upload(b'v,v,v.1\n1,2,3\n4,5,6\n')
  self.assertEqual(list(data['data'][0]),['v〔第1列〕','v〔第2列〕','v.1'])
  fields=data['import_metadata']['fields'];self.assertEqual(len({f['field_id'] for f in fields}),3)
  plan=self.client.get('/api/cleaning-plan').json['plan']
  self.assertEqual(self.client.post('/api/cleaning-plan',json={'plan':plan}).status_code,200)
  self.upload(b'v,v,v.1\n2,1,3\n5,4,6\n')
  self.assertEqual(self.client.post('/api/cleaning-plan',json={'plan':plan}).status_code,400)
 def test_reordered_unique_fields_require_review(self):
  self.upload(b'a,b\n1,2\n3,4\n');plan=self.client.get('/api/cleaning-plan').json['plan']
  self.upload(b'b,a\n2,1\n4,3\n')
  self.assertEqual(self.client.post('/api/cleaning-plan',json={'plan':plan}).status_code,400)
 def test_empty_headers_and_generated_name_collision(self):
  data=self.upload('v,v,v〔第1列〕,\n1,2,3,4\n'.encode())
  fields=data['import_metadata']['fields'];self.assertEqual(len({f['column'] for f in fields}),4)
  self.assertEqual(fields[-1]['original_name'],'');self.assertTrue(fields[-1]['ambiguous_header'])
 def test_explicit_mapping_renames_and_skips_without_touching_other_fields(self):
  self.upload(b'a,b\nBAD,2\n3,4\n');plan=self.client.get('/api/cleaning-plan').json['plan']
  plan['repair_rules']={'a':[{'kind':'mapping','pairs':[['BAD',9]]}]}
  self.upload(b'other,renamed\n2,BAD\n4,3\n')
  body={'plan':plan,'field_mapping':{'a':'renamed','b':None},'mapping_confirmed':True}
  preview=self.client.post('/api/cleaning-plan',json=body).json
  self.assertFalse(preview['blocked'])
  self.assertEqual(self.client.get('/api/cleaning-plan').json['plan']['repair_rules'],{})
  result=self.client.post('/api/cleaning-plan',json={**body,'action':'apply','preview_token':preview['preview_token']})
  self.assertEqual(result.status_code,200,result.json)
  rows=self.client.get('/api/workspace').json['data'];self.assertEqual(rows[0]['renamed'],9);self.assertEqual(rows[0]['other'],2)
 def test_explicit_mapping_requires_unique_targets_and_confirmation(self):
  self.upload(b'a,b\n1,2\n3,4\n');plan=self.client.get('/api/cleaning-plan').json['plan']
  for extra in [{'field_mapping':{'a':'a','b':'b'}},{'field_mapping':{'a':'a','b':'a'},'mapping_confirmed':True},{'field_mapping':{'a':'a'},'mapping_confirmed':True}]:
   self.assertEqual(self.client.post('/api/cleaning-plan',json={'plan':plan,**extra}).status_code,400)
 def test_changed_mapping_invalidates_preview(self):
  self.upload(b'a,b\n1,2\n3,4\n');plan=self.client.get('/api/cleaning-plan').json['plan']
  body={'plan':plan,'field_mapping':{'a':'a','b':'b'},'mapping_confirmed':True}
  preview=self.client.post('/api/cleaning-plan',json=body).json
  body.update(action='apply',preview_token=preview['preview_token'],field_mapping={'a':'b','b':'a'})
  self.assertEqual(self.client.post('/api/cleaning-plan',json=body).status_code,400)
