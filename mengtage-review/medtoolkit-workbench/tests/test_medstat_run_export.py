import importlib.util
import csv
import io
import hashlib
import json
from pathlib import Path
import unittest
import zipfile

path=Path(__file__).resolve().parents[1]/'modules/MedStat/src/utils/run_export.py'
spec=importlib.util.spec_from_file_location('run_export',path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)

class RunExport(unittest.TestCase):
    def test_all_runs_figures_tables_and_hashes(self):
        records=[{'run_id':'run1','result_name':'ols_regression','result':{'coefficients':{'x':2}}},
                 {'run_id':'run2','result_name':'mice_results','result':{'table':[{'variable':'x','estimate':2}],
                  'charts':[{'data':[{'x':[1,2],'y':[2,4],'type':'scatter'}],'layout':{'title':{'text':'Example'}}}]}}]
        with zipfile.ZipFile(module.export_runs(records)) as z:
            manifest=json.loads(z.read('manifest.json'))
            self.assertEqual(len(manifest['runs']),2)
            self.assertEqual(manifest['runs'][1]['figure_count'],1)
            self.assertEqual(manifest['runs'][1]['table_count'],1)
            self.assertEqual(set(z.namelist()),{'manifest.json'}|{f['path'] for f in manifest['files']})
            for f in manifest['files']:
                self.assertEqual(hashlib.sha256(z.read(f['path'])).hexdigest(),f['sha256'])
            html=z.read(next(f['path'] for f in manifest['files'] if f['kind']=='figure_html')).decode()
            self.assertIn('Plotly.newPlot',html)
            self.assertNotIn('<script src="https://cdn.plot.ly',html)
    def test_header_rows_table_preserves_extra_cells_and_escapes_formula(self):
        record={'run_id':'table','result_name':'tableone','result':{'headers':['变量','总体'],'rows':[['=x','30','extra'],['y','2']]}}
        with zipfile.ZipFile(module.export_runs([record])) as z:
            manifest=json.loads(z.read('manifest.json'))
            self.assertEqual(manifest['runs'][0]['table_count'],1)
            name=next(n for n in z.namelist() if n.endswith('.csv'))
            rows=list(csv.reader(io.StringIO(z.read(name).decode('utf-8-sig'))))
            self.assertEqual(rows,[['变量','总体','附加列3'],["'=x",'30','extra'],['y','2','']])
            source=json.loads(z.read(name.replace('.csv','.source.json')))
            self.assertEqual(source['representation'],'headers_rows')

    def test_empty_and_invalid_chart_fail_explicitly(self):
        with self.assertRaises(ValueError):module.export_runs([])
        with self.assertRaises(ValueError):module.export_runs([{'run_id':'run','result_name':'bad','result':{'data':['invalid_trace'],'layout':{}}}])
if __name__=='__main__':unittest.main()
