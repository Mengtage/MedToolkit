import io,tempfile,unittest
from openpyxl import Workbook
from workbench.medstat_ui import create_app

class ExcelCells(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.client=create_app(self.tmp.name,'t').test_client();self.client.post('/login',data={'token':'t'})
  w=Workbook();s=w.active;s.append(['x','formula','error']);s.append([1,'=A2*2','#DIV/0!']);s.append([2,None,None]);s.append([None,'=1+2',None]);buf=io.BytesIO();w.save(buf);buf.seek(0)
  response=self.client.post('/api/upload',data={'file':(buf,'cells.xlsx')});self.assertEqual(response.status_code,200)
 def test_source_positions_and_formula_only_row_preserved(self):
  raw=self.client.get('/api/source-data').json
  self.assertEqual(len(raw['data']),3)
  self.assertEqual({x['cell'] for x in raw['excel_cell_issues']},{'B2','C2','B4'})
  self.assertTrue(raw['data'][0]['error'].startswith('【Excel待处理:'))
  stats=self.client.post('/api/missing-analysis',json={}).json['results']['stats']
  counts={x['variable']:x['missing_count'] for x in stats}
  self.assertEqual(counts['formula'],1);self.assertEqual(counts['error'],2)
 def test_selected_field_blocked_unrelated_field_usable_and_explicit_rule(self):
  r=self.client.post('/api/tableone',json={'columns':['error'],'pval':False});self.assertEqual(r.status_code,400);self.assertIn('工作表行号[2]',r.json['error'])
  self.assertEqual(self.client.post('/api/tableone',json={'columns':['x'],'pval':False}).status_code,200)
  marker=self.client.get('/api/source-data').json['data'][0]['error']
  spec={'columns':['error'],'codes':[marker],'action':'preview'};preview=self.client.post('/api/missing-policy',json=spec).json
  spec.update(action='apply',preview_token=preview['preview_token']);self.assertEqual(self.client.post('/api/missing-policy',json=spec).status_code,200)
  self.assertEqual(self.client.get('/api/source-data').json['data'][0]['error'],marker)
