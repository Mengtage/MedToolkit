import tempfile
import unittest
from unittest.mock import patch
import numpy as np
import pandas as pd
from scipy import stats
from workbench.medstat_ui import create_app

class TableoneMethods(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        create_app(self.tmp.name,'tableone')
        self.a=np.array([1.,2.,3.,4.]);self.b=np.array([3.,8.,14.,25.,40.])
        self.df=pd.DataFrame({'value':np.r_[self.a,self.b],'group':['a']*4+['b']*5})
        self.types={'value':'numeric_continuous','group':'categorical'}

    def test_description_does_not_select_inference(self):
        from src.analysis.tableone import TableOne
        variance=self.a.var(ddof=1)/len(self.a)+self.b.var(ddof=1)/len(self.b)
        t=(self.a.mean()-self.b.mean())/np.sqrt(variance)
        df=variance**2/((self.a.var(ddof=1)/len(self.a))**2/(len(self.a)-1)+(self.b.var(ddof=1)/len(self.b))**2/(len(self.b)-1))
        expected=2*stats.t.sf(abs(t),df)
        outputs=[]
        with patch('scipy.stats.shapiro',side_effect=AssertionError('must not select tests via normality')):
            for summary in ['mean_sd','median_iqr']:
                result=TableOne(self.df,self.types,'group',summary=summary,numeric_method='mean').generate()
                self.assertAlmostEqual(result['p_values'][0]['p_value'],expected,places=12)
                self.assertEqual(result['p_values'][0]['test'],'Welch t-test')
                outputs.append(result['table'].display.tolist())
        self.assertNotEqual(*outputs)
        result=TableOne(self.df,self.types,'group',numeric_method='rank').generate()
        self.assertAlmostEqual(result['p_values'][0]['p_value'],stats.mannwhitneyu(self.a,self.b).pvalue)

    def test_no_pvalue_really_skips_tests(self):
        from src.analysis.tableone import TableOne
        with patch.object(TableOne,'_calculate_pvalues',side_effect=AssertionError('must not execute')):
            result=TableOne(self.df,self.types,'group',pval=False).generate()
        self.assertEqual(result['p_values'],[])
        self.assertEqual(len(result['table']),2)

    def test_insufficient_group_is_explicit(self):
        from src.analysis.tableone import TableOne
        df=self.df.copy();df.loc[df.group=='a','value']=np.nan
        result=TableOne(df,self.types,'group').generate()
        self.assertIsNone(result['p_values'][0]['p_value'])
        self.assertIn('有效观测',result['p_values'][0]['error'])
        with self.assertRaises(ValueError):TableOne(self.df,self.types,'group',numeric_method='auto')

    def test_variable_overrides_and_defaults_are_independent(self):
        from src.analysis.tableone import TableOne
        df=self.df.copy();df['second']=df.value*2
        types={**self.types,'second':'numeric_continuous'}
        options={'value':{'summary':'median_iqr','numeric_method':'rank'}}
        result=TableOne(df,types,'group',variable_options=options).generate()
        tests={r['variable']:r['test'] for r in result['p_values']}
        self.assertEqual(tests,{'value':'Mann-Whitney U','second':'Welch t-test'})
        resolved=result['configuration']['resolved_variables']
        self.assertEqual(resolved['value'],options['value'])
        self.assertEqual(resolved['second'],{'summary':'mean_sd','numeric_method':'mean'})
        for bad in [{'missing':{}},{'group':{}},{'value':{'unexpected':1}},{'value':{'summary':'auto'}}]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                TableOne(df,types,'group',variable_options=bad)
