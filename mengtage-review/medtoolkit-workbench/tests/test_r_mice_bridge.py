import importlib.util
import os
from pathlib import Path
import tempfile
import unittest

import numpy as np
import pandas as pd

SOURCE = Path(__file__).resolve().parents[1] / 'modules/MedStat/src/analysis/r_mice_bridge.py'
spec = importlib.util.spec_from_file_location('r_mice_bridge', SOURCE)
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)


class BridgeTests(unittest.TestCase):
    def test_missing_policy_selection_and_input_unchanged(self):
        frame = pd.DataFrame({'中文 数值': ['1', '2', ' NA ', '  '], '预测': [3, 5, 7, 9], '全空': [None]*4})
        original = frame.copy(deep=True)
        req = bridge.build_request(frame, {'中文 数值': 'numeric', '预测': 'numeric'}, {'中文 数值': 'pmm'}, {'中文 数值': ['预测']})
        self.assertEqual(req['columns'][0]['values'], [1., 2., None, None])
        self.assertEqual(len(req['columns']), 2)
        pd.testing.assert_frame_equal(frame, original)

    def test_invalid_inputs_rejected_by_field(self):
        for values, kind, method, message in [
            ([None, 'NA', ' '], 'numeric', 'pmm', '全缺失'),
            ([1, pd.Timestamp('2020-01-01'), None], 'numeric', 'pmm', '非法类型'),
            ([1, '1', None], 'categorical', 'logreg', '混合'),
            (['low', 'high', None], 'ordered', 'polr', '顺序'),
            ([1, 2, None], 'numeric', 'logreg', '不匹配'),
            ([1, 1, None], 'numeric', 'pmm', '变异'),
        ]:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                bridge.build_request(pd.DataFrame({'目标': values, 'x': [1, 2, 3]}), {'目标': kind, 'x': 'numeric'}, {'目标': method}, {'目标': ['x']})
        with self.assertRaisesRegex(ValueError, '预测字段也有缺失'):
            bridge.build_request(pd.DataFrame({'y': [1, None, 3], 'x': [1, 2, None]}), {'y': 'numeric', 'x': 'numeric'}, {'y': 'pmm'}, {'y': ['x']})

    @unittest.skipUnless(os.environ.get('MEDSTAT_TEST_RSCRIPT'), 'requires explicitly configured R runtime')
    def test_collinearity_diagnostics_and_rank_deficient_pool_refusal(self):
        import hashlib
        rng = np.random.default_rng(55)
        x = np.linspace(-2,2,60)
        y = 2+x+rng.normal(size=60)
        y[::7] = np.nan
        frame = pd.DataFrame({'y':y,'x':x,'duplicate_x':2*x})
        req = bridge.build_request(frame, dict.fromkeys(frame.columns,'numeric'),
                                   {'y':'norm'}, {'y':['x','duplicate_x']},m=3,maxit=5)
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            result=bridge.run_mice(req,folder/'impute',os.environ['MEDSTAT_TEST_RSCRIPT'])
            self.assertTrue(result['logged_events'])
            self.assertNotEqual(result['requested_predictors'],result['effective_predictors'])
            parent={'artifacts':[{'path':p.relative_to(folder).as_posix(),
                                  'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
                                 for p in (folder/'impute').iterdir() if p.is_file()]}
            with self.assertRaisesRegex(ValueError,'未合并部分成功模型'):
                bridge.pooled_ols(parent,folder,folder/'pool',os.environ['MEDSTAT_TEST_RSCRIPT'],
                                  'y',['x','duplicate_x'])
            self.assertFalse((folder/'pool/result.json').exists())

    @unittest.skipUnless(os.environ.get('MEDSTAT_TEST_RSCRIPT'), 'requires explicitly configured R runtime')
    def test_real_r_multitype_roundtrip(self):
        rng = np.random.default_rng(17)
        n = 160
        frame = pd.DataFrame({
            '连续': rng.normal(size=n), '二分类': rng.choice(['是', '否'], n),
            '无序': rng.choice(['A', 'B', 'C'], n), '有序': rng.choice(['低', '中', '高'], n),
            '完整预测': rng.normal(size=n), '未选全缺失': [None]*n,
        })
        for i, name in enumerate(['连续', '二分类', '无序', '有序']):
            frame.loc[np.arange(i, n, 9), name] = np.nan
        original = frame.copy(deep=True)
        types = {'连续': 'numeric', '二分类': 'categorical', '无序': 'categorical', '有序': 'ordered', '完整预测': 'numeric'}
        methods = {'连续': 'pmm', '二分类': 'logreg', '无序': 'polyreg', '有序': 'polr'}
        predictors = {k: [v for v in types if v != k] for k in methods}
        req = bridge.build_request(frame, types, methods, predictors, levels={'有序': ['低', '中', '高']}, m=3, maxit=5)
        with tempfile.TemporaryDirectory() as tmp:
            result = bridge.run_mice(req, Path(tmp)/'run', os.environ['MEDSTAT_TEST_RSCRIPT'])
            self.assertEqual(len(result['completed']), 3)
            self.assertEqual(result['mice'], os.environ.get('MEDSTAT_TEST_MICE_VERSION', '3.19.0'))
            self.assertEqual(result['requested_method'], result['effective_method'])
            self.assertTrue((Path(tmp)/'run/imputations.rds').is_file())
            repeated = bridge.run_mice(req, Path(tmp)/'repeat', os.environ['MEDSTAT_TEST_RSCRIPT'])
            self.assertEqual(result['completed'], repeated['completed'])
            bad = dict(req, columns=[dict(c) for c in req['columns']])
            bad['columns'][0]['method'] = 'unknown_method'
            with self.assertRaisesRegex(RuntimeError, '未回退'):
                bridge.run_mice(bad, Path(tmp)/'rejected', os.environ['MEDSTAT_TEST_RSCRIPT'])
            self.assertFalse((Path(tmp)/'rejected/result.json').exists())
        pd.testing.assert_frame_equal(frame, original)

@unittest.skipUnless(os.environ.get('MEDSTAT_TEST_RSCRIPT'), 'requires explicitly configured R runtime')
class RHTTPTests(unittest.TestCase):
    def test_http_r_pooling_export_integrity(self):
        import io
        import zipfile
        import json
        from workbench.medstat_ui import create_app
        rng = np.random.default_rng(63)
        df = pd.DataFrame({'age': rng.normal(45, 8, 80), 'weight': rng.normal(70, 9, 80)})
        df.loc[::7, 'weight'] = np.nan
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(tmp, 'test')
            app.config['MEDSTAT_RSCRIPT'] = os.environ['MEDSTAT_TEST_RSCRIPT']
            client = app.test_client()
            client.post('/login', data={'token': 'test'})
            upload = client.post('/api/upload', data={'file': (io.BytesIO(df.to_csv(index=False).encode()), 'sample.csv')})
            self.assertEqual(upload.status_code, 200, upload.text)
            config = {'strategy': 'r_mice', 'm': 3, 'max_iter': 5,
                      'target_columns': ['weight'], 'predictor_columns': ['age'], 'methods': {'weight': 'pmm'}}
            response = client.post('/api/mice-impute', json=config)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json['engine'], 'r_mice')
            self.assertEqual(response.json['validation_status'],'experimental_pmm_undercoverage_observed')
            self.assertEqual(response.json['after_missing'], 0)
            self.assertTrue(response.json['artifacts'])
            with client.session_transaction() as session: sid = session['id']
            from src.core import result_store
            folder = Path(tmp)/sid
            self.assertEqual(result_store.status(folder, 'mice_results')['state'], 'current')
            exported = client.post('/api/export/all', json={'format': 'zip'})
            self.assertEqual(exported.status_code, 200, exported.text[:100] if exported.status_code != 200 else '')
            with zipfile.ZipFile(io.BytesIO(exported.data)) as archive:
                self.assertTrue(any(n.endswith('/imputations.rds') for n in archive.namelist()))
                manifest = json.loads(archive.read('manifest.json'))
                self.assertTrue(any(f['kind'] == 'runtime_artifact' for f in manifest['files']))
            pooled = client.post('/api/mice-regression', json={'outcome': 'weight', 'predictors': ['age']})
            self.assertEqual(pooled.status_code, 200, pooled.text)
            body = pooled.json
            self.assertEqual(body['engine'], 'r_mice')
            self.assertEqual(body['m'], 3)
            self.assertEqual(body['n_obs'], 80)
            from scipy.stats import t
            for row in body['r_results']['pooled']:
                fits = body['r_results']['individual_fits']
                estimates = np.array([f['coefficients'][row['term']] for f in fits])
                variances = np.array([f['variances'][row['term']] for f in fits])
                q, u, b = estimates.mean(), variances.mean(), estimates.var(ddof=1)
                total = u + (1+1/len(fits))*b
                lam = max((1+1/len(fits))*b/total,1e-4)
                old = (len(fits)-1)/lam**2
                dfcom = fits[0]['residual_df']
                obs = (dfcom+1)/(dfcom+3)*dfcom*(1-lam)
                degrees = old*obs/(old+obs)
                self.assertAlmostEqual(row['estimate'],q)
                self.assertAlmostEqual(row['t'],total)
                self.assertAlmostEqual(row['df'],degrees)
                stat = next(r for r in body['r_results']['summary'] if r['term']==row['term'])
                self.assertAlmostEqual(stat['p.value'],2*t.sf(abs(q/np.sqrt(total)),degrees))
                self.assertAlmostEqual(stat['conf.low'],q-t.ppf(.975,degrees)*np.sqrt(total))
            self.assertEqual(result_store.status(folder, 'mice_regression')['state'], 'current')
            exported = client.post('/api/export/all', json={'format':'zip'})
            self.assertEqual(exported.status_code,200)
            with zipfile.ZipFile(io.BytesIO(exported.data)) as archive:
                self.assertTrue(any(n.endswith('/pooled.rds') for n in archive.namelist()))
            bad = client.post('/api/mice-regression',json={'outcome':'weight','predictors':['weight']})
            self.assertEqual(bad.status_code,400)
            self.assertEqual(result_store.status(folder,'mice_regression')['state'],'failed')
            rerun = client.post('/api/mice-regression',json={'outcome':'weight','predictors':['age']})
            self.assertEqual(rerun.status_code,200)
            newer = client.post('/api/mice-impute',json=config)
            self.assertEqual(newer.status_code,200)
            self.assertEqual(result_store.status(folder,'mice_regression')['state'],'stale')
            response = newer
            artifact = next(a for a in response.json['artifacts'] if a['path'].endswith('imputations.rds'))
            (folder/artifact['path']).write_bytes(b'changed')
            self.assertEqual(result_store.status(folder, 'mice_results')['state'], 'stale')
