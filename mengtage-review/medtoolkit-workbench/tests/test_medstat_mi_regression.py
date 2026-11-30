import io
import json
import tempfile
import unittest
from pathlib import Path
import numpy as np
import pandas as pd
from scipy import stats
from workbench.medstat_ui import create_app

class MIRegression(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.app=create_app(self.tmp.name,'mi');self.client=self.app.test_client();self.client.post('/login',data={'token':'mi'})

    def test_pooling_against_independent_ols_and_rubin_calculation(self):
        from src.analysis.mice_imputation import MICEImputer
        rng=np.random.default_rng(87);x=np.arange(20.)
        datasets=[pd.DataFrame({'x':x,'y':2+(.5+i*.1)*x+rng.normal(size=20)}) for i in range(3)]
        engine=MICEImputer(datasets[0],{'x':'numeric_continuous','y':'numeric_continuous'});engine.imputed_datasets=datasets
        result=engine.pooled_ols('y',['x']);row=result['coefficients'][1]
        X=np.column_stack([np.ones(20),x]);inverse=np.linalg.inv(X.T@X);estimates=[];variances=[]
        for ds in datasets:
            beta=inverse@X.T@ds.y.to_numpy();residual=ds.y.to_numpy()-X@beta
            estimates.append(beta[1]);variances.append((residual@residual)/18*inverse[1,1])
        q=np.mean(estimates);u=np.mean(variances);b=np.var(estimates,ddof=1);total=u+4/3*b
        fraction=4/3*b/total;old=2/fraction**2;observed=19/21*18*(1-fraction);df=1/(1/old+1/observed)
        self.assertAlmostEqual(row['pooled_estimate'],q)
        self.assertAlmostEqual(row['total_variance'],total)
        self.assertAlmostEqual(row['degrees_of_freedom'],df)
        self.assertAlmostEqual(row['p_value'],2*stats.t.sf(abs(q/np.sqrt(total)),df))
        datasets[1].loc[0,'x']=np.nan
        with self.assertRaisesRegex(ValueError,'第2份'):engine.pooled_ols('y',['x'])

    def test_http_requires_current_imputation_and_tracks_parent(self):
        rng=np.random.default_rng(9);x=np.linspace(0,10,30);y=2+x+rng.normal(size=30);y[::5]=np.nan
        df=pd.DataFrame({'age':x,'weight':y})
        r=self.client.post('/api/upload',data={'file':(io.BytesIO(df.to_csv(index=False).encode()),'mi.csv')});self.assertEqual(r.status_code,200)
        config={'m':3,'target_columns':['weight'],'predictor_columns':['age']}
        r=self.client.post('/api/mice-impute',json=config);self.assertEqual(r.status_code,200,r.text)
        r=self.client.post('/api/mice-regression',json={'outcome':'weight','predictors':['age']});self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json['m'],3);self.assertEqual(r.json['n_obs'],30)
        self.assertEqual(len(r.json['coefficients']),2)
        with self.client.session_transaction() as session:sid=session['id']
        from src.core import result_store
        folder=Path(self.tmp.name)/sid
        self.assertEqual(result_store.status(folder,'mice_regression')['state'],'current')
        self.assertEqual(self.client.post('/api/export/all',json={'format':'zip'}).status_code,200)
        failed=self.client.post('/api/mice-impute',json={'m':3,'target_columns':['missing'],'predictor_columns':['age']})
        self.assertEqual(failed.status_code,400)
        self.assertEqual(result_store.status(folder,'mice_results')['state'],'failed')
        self.assertEqual(result_store.status(folder,'mice_regression')['state'],'stale')
        # Identical deterministic imputation files, but a new parent run must invalidate old pooling.
        self.client.post('/api/mice-impute',json=config)
        self.assertEqual(result_store.status(folder,'mice_regression')['state'],'stale')
        self.assertEqual(self.client.post('/api/export/all',json={'format':'zip'}).status_code,400)
        (folder/'imputed_1.pkl').write_bytes(b'changed')
        r=self.client.post('/api/mice-regression',json={'outcome':'weight','predictors':['age']})
        self.assertEqual(r.status_code,400)
        self.assertEqual(result_store.status(folder,'mice_regression')['state'],'failed')
