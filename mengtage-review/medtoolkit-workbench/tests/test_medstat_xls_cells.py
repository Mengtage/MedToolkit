import io,tempfile,unittest
from workbench.medstat_ui import create_app
try:import xlwt
except ImportError:xlwt=None

@unittest.skipIf(xlwt is None,'xls fixture writer unavailable')
class LegacyCells(unittest.TestCase):
 def test_sheet_scope_formula_tail_and_error_preservation(self):
  with tempfile.TemporaryDirectory() as folder:
   client=create_app(folder,'t').test_client();client.post('/login',data={'token':'t'})
   w=xlwt.Workbook();other=w.add_sheet('other');other.write(0,0,'unused');other.row(1).set_cell_error(0,'#REF!')
   s=w.add_sheet('chosen')
   for c,v in enumerate(['x','error','formula']):s.write(0,c,v)
   s.write(1,0,1);s.row(1).set_cell_error(1,'#DIV/0!');s.write(1,2,xlwt.Formula('A2*2'))
   s.write(2,0,2);s.write(3,2,xlwt.Formula('1+2'))
   buf=io.BytesIO();w.save(buf);buf.seek(0)
   response=client.post('/api/upload',data={'file':(buf,'legacy.xls'),'sheet_name':'chosen'});self.assertEqual(response.status_code,200)
   raw=client.get('/api/source-data').json;self.assertEqual(len(raw['data']),3)
   self.assertEqual({x['cell'] for x in raw['excel_cell_issues']},{'B2','C2','C4'})
   self.assertEqual(len(raw['excel_formulas']),2)
   self.assertTrue(raw['data'][0]['error'].startswith('【Excel待处理:'))
   r=client.post('/api/tableone',json={'columns':['formula'],'pval':False});self.assertEqual(r.status_code,400)
   self.assertEqual(client.post('/api/tableone',json={'columns':['x'],'pval':False}).status_code,200)

 def test_numeric_formula_cache_and_formula_error(self):
  import struct
  from unittest.mock import patch
  from xlwt.Cell import FormulaCell
  tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);create_app(tmp.name,'t')
  from src.core.data_import import DataImporter
  w=xlwt.Workbook();sheet=w.add_sheet('cached')
  for c,v in enumerate(['x','cached','error']):sheet.write(0,c,v)
  sheet.write(1,0,21);sheet.write(1,1,xlwt.Formula('A2*2'));sheet.write(1,2,xlwt.Formula('1/0'))
  original=FormulaCell.get_biff_data
  def with_cache(cell):
   data=original(cell)
   cache=struct.pack('<d',42.0) if cell.colx==1 else bytes([2,0,7,0,0,0,255,255])
   return data[:10]+cache+data[18:]
  buf=io.BytesIO()
  with patch.object(FormulaCell,'get_biff_data',with_cache):w.save(buf)
  buf.seek(0);imp=DataImporter();df=imp.read_file(buf,'cached.xls')
  self.assertEqual(df.cached.iloc[0],42)
  self.assertEqual(len(imp.metadata['excel_cell_issues']),1)
  self.assertEqual(imp.metadata['excel_cell_issues'][0]['reason'],'公式计算错误')
  self.assertIn('#DIV/0!',df.error.iloc[0])
