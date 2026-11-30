import unittest
import numpy as np
import pandas as pd
from test_medstat_ols_integrity import module

class GeneralizedIntegrity(unittest.TestCase):
    def binary(self):
        return pd.DataFrame({'x':[0.]*8+[1.]*8,'y':[0.]*6+[1.]*2+[0.]*2+[1.]*6})
    def test_logit_names_missing_and_reference(self):
        df=self.binary();df.loc[16]=[None,1]
        results=[]
        for kw in [dict(y_var='y',X_vars=['x']),dict(formula='y ~ x')]:
            r=module.LogisticRegressionAnalyzer(df).fit_logit(**kw)
            self.assertTrue(r['success'],r);self.assertEqual(r['excluded_missing_rows'],1)
            self.assertAlmostEqual(r['coefficients']['x'],np.log(9))
            self.assertAlmostEqual(r['std_errors']['x'],np.sqrt(1/6+1/2+1/2+1/6))
            results.append(r)
        self.assertEqual(results[0]['included_row_indices'],results[1]['included_row_indices'])
    def test_separation_and_invalid_binary(self):
        cases=[pd.DataFrame({'x':range(8),'y':[0]*4+[1]*4}),
               pd.DataFrame({'x':[-1,0,0,1,-1,1],'y':[0,0,1,1,0,1]})]
        for value in [1,.5,2]:
            df=self.binary();df['y']=value;cases.append(df)
        for df in cases:
            for kw in [dict(y_var='y',X_vars=['x']),dict(formula='y ~ x')]:
                a=module.LogisticRegressionAnalyzer(df);r=a.fit_logit(**kw)
                self.assertFalse(r['success'],r);self.assertIsNone(a.results)
    def test_poisson_grouped_solution_and_missing(self):
        df=pd.DataFrame({'x':[0.]*6+[1.]*6+[None],'y':[1,2,3,1,2,3,3,4,5,3,4,5,3]})
        for kw in [dict(y_var='y',X_vars=['x']),dict(formula='y ~ x')]:
            r=module.GLMAnalyzer(df).fit_poisson(**kw)
            self.assertTrue(r['success'],r);self.assertEqual(r['excluded_missing_rows'],1)
            self.assertAlmostEqual(r['coefficients']['x'],np.log(2))
            self.assertAlmostEqual(r['std_errors']['x'],np.sqrt(1/12+1/24),places=5)
            self.assertEqual(r['link'],'Log')
    def test_gamma_entrypoints(self):
        df=pd.DataFrame({'x':np.arange(20.),'y':np.tile([1.,2.,4.,3.],5)})
        a=module.GLMAnalyzer(df).fit_gamma(y_var='y',X_vars=['x'])
        b=module.GLMAnalyzer(df).fit_gamma(formula='y ~ x')
        self.assertTrue(a['success'],a);self.assertTrue(b['success'],b)
        self.assertAlmostEqual(a['coefficients']['x'],b['coefficients']['x'])
    def test_family_domain_rejected_and_old_fit_cleared(self):
        for method,bad in [('fit_poisson',-.1),('fit_poisson',1.5),('fit_gamma',0),('fit_gamma',-1)]:
            df=pd.DataFrame({'x':np.arange(12.),'y':np.tile([1.,2.,4.],4)})
            a=module.GLMAnalyzer(df);self.assertTrue(getattr(a,method)(y_var='y',X_vars=['x'])['success'])
            a.df.loc[0,'y']=bad
            for kw in [dict(y_var='y',X_vars=['x']),dict(formula='y ~ x')]:
                r=getattr(a,method)(**kw);self.assertFalse(r['success'],r);self.assertIsNone(a.results)
if __name__=='__main__':unittest.main()
