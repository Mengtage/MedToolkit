import importlib.util
from pathlib import Path
import unittest
import numpy as np
import pandas as pd

path=Path(__file__).resolve().parents[1]/'scripts/validation/normal_parameter_draw.py'
spec=importlib.util.spec_from_file_location('normal_parameter_draw_reference',path)
reference=importlib.util.module_from_spec(spec);spec.loader.exec_module(reference)

class NormalReference(unittest.TestCase):
    def test_predictive_covariance_includes_shared_parameter_uncertainty(self):
        rng=np.random.default_rng(53);x=np.linspace(-1,1,40);y=2+.8*x+rng.normal(size=40)
        frame=pd.DataFrame({'x':np.r_[x,4.,4.],'y':np.r_[y,np.nan,np.nan]})
        original=frame.copy(deep=True)
        draws=reference.impute_one_normal(frame,m=3000,seed=400)
        inserted=np.array([d.y.iloc[-2:].to_numpy() for d in draws])
        X=np.column_stack([np.ones(40),x]);beta=np.linalg.lstsq(X,y,rcond=None)[0]
        residual=y-X@beta;nu=38;xm=np.array([[1.,4.],[1.,4.]])
        expected_cov=(residual@residual)/(nu-2)*(np.eye(2)+xm@np.linalg.inv(X.T@X)@xm.T)
        np.testing.assert_allclose(np.cov(inserted,rowvar=False),expected_cov,rtol=.12)
        np.testing.assert_allclose(inserted.mean(axis=0),xm@beta,atol=.1)
        self.assertGreater(np.cov(inserted,rowvar=False)[0,1],.5)
        pd.testing.assert_frame_equal(frame,original)
        np.testing.assert_array_equal(draws[0].y.iloc[:40],y)
        pd.testing.assert_frame_equal(draws[0],reference.impute_one_normal(frame,m=2,seed=400)[0])

    def test_unsupported_designs_rejected(self):
        for data in [pd.DataFrame({'x':[1.,None,3.],'y':[None,2.,3.]}),
                     pd.DataFrame({'x':[1.]*10,'y':[1.,2.,3.,4.,5.,6.,7.,8.,None,None]}),
                     pd.DataFrame({'x':[1.,2.,3.,4.],'y':[1.,2.,None,None]})]:
            with self.subTest(data=data.shape),self.assertRaises(ValueError):reference.impute_one_normal(data)
