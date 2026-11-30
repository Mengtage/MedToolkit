import tempfile
import unittest
import numpy as np
import pandas as pd
from workbench.medstat_ui import create_app

class NormalityContract(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        create_app(self.tmp.name,'normality')

    def test_large_sample_location_scale_invariance_and_correct_calibration(self):
        from src.analysis.diagnostics import NormalityTests
        from src.analysis.distribution_diag import DistributionDiagnostics
        from src.analysis.regression import RegressionDiagnostics
        from statsmodels.stats.diagnostic import lilliefors
        x=np.random.default_rng(2026).normal(size=6000)
        expected=lilliefors(x,dist='norm',pvalmethod='table')
        for values in [x,100+7*x]:
            result=NormalityTests.primary(values)
            self.assertEqual(result['test'],'Lilliefors (normal)')
            self.assertAlmostEqual(result['statistic'],expected[0],places=12)
            self.assertAlmostEqual(result['p_value'],expected[1],places=12)
            dist=DistributionDiagnostics(pd.DataFrame({'x':values}),{'x':'numeric_continuous'}).test_normality('x')
            residual=RegressionDiagnostics(values,np.zeros(len(x))).normality_tests()
            self.assertEqual(dist['primary']['p_value'],residual['summary']['p_value'])
            self.assertNotIn('is_normal_majority',dist)
            self.assertNotIn('kolmogorov_smirnov',residual)

    def test_not_estimable_is_not_non_normal(self):
        from src.analysis.diagnostics import NormalityTests
        from src.analysis.distribution_diag import DistributionDiagnostics
        for x in [[],[1,2],[1]*10,[1,2,np.inf]]:
            primary=NormalityTests.primary(x)
            self.assertIsNone(primary['p_value']);self.assertIsNone(primary['reject_normality'])
        dist=DistributionDiagnostics(pd.DataFrame({'x':[1.,1.,1.]}),{'x':'numeric_continuous'})
        self.assertEqual(dist.get_summary()['inconclusive'],1)

    def test_small_sample_matches_shapiro_without_majority_vote(self):
        from scipy.stats import shapiro
        from src.analysis.diagnostics import NormalityTests
        x=np.array([1.,1.2,1.4,1.9,2.4,8.])
        output=NormalityTests.all_tests(x)
        self.assertEqual(output['summary']['p_value'],shapiro(x).pvalue)
        self.assertNotIn('tests_rejecting_normality',output['summary'])
