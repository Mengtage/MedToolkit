import math
import tempfile
import unittest
import numpy as np
import pandas as pd
from workbench.medstat_ui import create_app

class CategoricalPolicy(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        create_app(self.tmp.name,'category')

    def test_sparse_rxc_against_exhaustive_fixed_margin_distribution(self):
        from src.analysis.categorical_tests import CategoricalTestSelector
        table=np.array([[0,1,3],[2,2,0]])
        col=table.sum(axis=0);n=int(table[0].sum());den=math.comb(int(table.sum()),n)
        def mass(row):return math.prod(math.comb(int(c),int(x)) for c,x in zip(col,row))/den
        observed=mass(table[0]);exact=0.
        for a in range(int(col[0])+1):
            for b in range(int(col[1])+1):
                c=n-a-b
                if 0<=c<=col[2]:
                    p=mass([a,b,c])
                    if p<=observed+1e-14:exact+=p
        r=CategoricalTestSelector.select_test(table)
        self.assertTrue(r['p_value_is_approximate'])
        self.assertLess(abs(r['p_value']-exact),.02)
        self.assertEqual(r['p_value'],CategoricalTestSelector.select_test(table)['p_value'])
        self.assertEqual(r['n_resamples'],19999)

    def test_tableone_and_group_use_same_table_and_metadata(self):
        from src.analysis.tableone import TableOne
        from src.analysis.group_analysis import GroupAnalyzer
        table=[[0,1,3],[2,2,0]]
        rows=[{'g':str(i),'c':str(j)} for i,row in enumerate(table) for j,n in enumerate(row) for _ in range(n)]
        df=pd.DataFrame(rows);types={'g':'categorical','c':'categorical'}
        t=TableOne(df,types,'g').generate()['p_values'][0]
        g=GroupAnalyzer(df,types,'g').analyze_categorical('c')['tests']['selected_method']
        for key in ['p_value','n_resamples','random_seed','selection_policy','expected']:
            self.assertEqual(t[key],g[key])
        df.loc[df.g=='0','c']=None
        t=TableOne(df,types,'g').generate()['p_values'][0]
        self.assertIsNone(t['p_value']);self.assertIn('零边际',t['error'])

    def test_two_by_two_boundaries_and_pearson(self):
        from src.analysis.categorical_tests import CategoricalTestSelector
        r=CategoricalTestSelector.select_test([[0,4],[5,1]])
        self.assertIn('Fisher',r['method']);self.assertTrue(r['odds_ratio_boundary'])
        r=CategoricalTestSelector.select_test([[5,5],[5,5]])
        self.assertIn('Pearson',r['method']);self.assertEqual(r['p_value'],1.)
