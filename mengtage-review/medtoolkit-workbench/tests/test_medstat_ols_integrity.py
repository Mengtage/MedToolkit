import importlib.util
import json
from pathlib import Path
import subprocess
import unittest
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1] / 'modules/MedStat'
spec = importlib.util.spec_from_file_location('integrity_regression', ROOT/'src/analysis/regression.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

class OLSIntegrityTests(unittest.TestCase):
    def frame(self):
        return pd.DataFrame({'x': np.arange(12.), 'y': [1,3,4,8,8,12,12,16,17,18,22,22], 'unused': [None]*12})

    def test_entrypoints_same_sample_estimates_and_names(self):
        df=self.frame();df.loc[3,'y']=np.nan;df.loc[7,'x']=np.nan
        a=module.LinearRegressionAnalyzer(df).fit_ols(y_var='y', X_vars=['x'])
        b=module.LinearRegressionAnalyzer(df).fit_ols(formula='y ~ x')
        self.assertTrue(a['success']);self.assertTrue(b['success'])
        self.assertEqual(a['included_row_indices'],b['included_row_indices'])
        self.assertEqual(a['excluded_missing_rows'],2)
        self.assertEqual(a['n_obs'],10)
        for field in ['coefficients','std_errors','p_values','conf_int_lower','conf_int_upper']:
            self.assertAlmostEqual(a[field]['x'],b[field]['x'])
        clean=df[['x','y']].dropna();x=clean.x.to_numpy();y=clean.y.to_numpy()
        expected=((x-x.mean())*(y-y.mean())).sum()/((x-x.mean())**2).sum()
        self.assertAlmostEqual(a['coefficients']['x'],expected)
        json.dumps(a,allow_nan=False)
        self.assertTrue(pd.isna(df.loc[3,'y']))

    def test_invalid_designs_are_not_success(self):
        frames=[]
        df=self.frame();df['y']=1;frames.append((df,['x']))
        df=self.frame();df['y']=df.y.astype(float);df.loc[0,'y']=np.inf;frames.append((df,['x']))
        df=self.frame();df['z']=df.x*2;frames.append((df,['x','z']))
        frames.append((self.frame().iloc[:2],['x']))
        df=self.frame();df['y']=np.nan;frames.append((df,['x']))
        for df,xs in frames:
            for kwargs in [dict(y_var='y',X_vars=xs),dict(formula='y ~ '+' + '.join(xs))]:
                with self.subTest(kwargs=kwargs):
                    analyzer=module.LinearRegressionAnalyzer(df)
                    result=analyzer.fit_ols(**kwargs)
                    self.assertFalse(result['success']);self.assertIn('error',result)
                    self.assertIsNone(analyzer.results)

    def test_failed_refit_clears_previous_fit(self):
        analyzer=module.LinearRegressionAnalyzer(self.frame())
        self.assertTrue(analyzer.fit_ols(y_var='y',X_vars=['x'])['success'])
        self.assertFalse(analyzer.fit_ols(y_var='y',X_vars=['x','x'])['success'])
        self.assertIsNone(analyzer.results)

    def test_http_upload_and_ols_missing_sample(self):
        import io
        import tempfile
        from workbench.medstat_ui import create_app
        with tempfile.TemporaryDirectory() as tmp:
            app=create_app(tmp,'integrity-test-token')
            client=app.test_client()
            client.post('/login',data={'token':'integrity-test-token'})
            df=self.frame()[['x','y']];df.loc[3,'y']=np.nan
            upload=client.post('/api/upload',data={'file':(io.BytesIO(df.to_csv(index=False).encode()),'synthetic.csv')})
            self.assertEqual(upload.status_code,200)
            response=client.post('/api/regression/ols',json={'y_var':'y','X_vars':['x']})
            result=response.get_json()
            self.assertTrue(result['success'],result)
            self.assertEqual(result['n_obs'],11)
            self.assertEqual(result['excluded_missing_rows'],1)
            self.assertIn('x',result['coefficients'])
            json.loads(response.text,parse_constant=lambda v:self.fail(v))

    def test_actual_renderers_do_not_invent_significance_or_or(self):
        html=(ROOT/'templates/index.html').read_text()
        def extract(name):
            start=html.index('        function '+name+'(')
            end=html.index('\n        function ',start+1)
            return html[start:end]
        js='\n'.join(extract(n) for n in ['formatEstimate','finiteExp','formatRegressionP','displayOLSResults','displayLogitResults','displayGLMResults'])
        js+='''
const assert=require('node:assert/strict');
const target={innerHTML:''};global.document={getElementById:()=>target};
for(const display of [displayOLSResults,displayLogitResults,displayGLMResults]) {
 display({coefficients:{x:null},p_values:{x:null},conf_int_lower:{x:null},conf_int_upper:{x:null}});
 assert(!target.innerHTML.includes('***'));
 assert(!target.innerHTML.includes('[1.0000, 1.0000]'));
 assert(target.innerHTML.includes('不可估计'));
}
for(const p of [null,undefined,NaN,Infinity,-1,2,'0.01']) assert.equal(formatRegressionP(p),'不可估计');
assert.equal(formatRegressionP(0),'<0.001***');
assert.equal(formatEstimate(0,4),'0.0000');
'''
        subprocess.run(['node','-e',js],check=True,capture_output=True,text=True)

if __name__=='__main__':unittest.main()
