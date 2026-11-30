import io
import json
from pathlib import Path
import tempfile
import unittest
import pandas as pd
from workbench.medstat_ui import create_app

class SelectedFields(unittest.TestCase):
    def test_unrelated_malformed_column_does_not_block_models(self):
        with tempfile.TemporaryDirectory() as tmp:
            app=create_app(tmp,'selection');client=app.test_client();client.post('/login',data={'token':'selection'})
            df=pd.DataFrame({'age':[0.]*8+[1.]*8,'weight':[1,2,3,4,2,3,2,4,3,5,4,6,4,7,5,6],
                             'event':[0]*6+[1]*2+[0]*2+[1]*6,'坏列':['2020-01-01']+['1']*15,'空列':[None]*16})
            client.post('/api/upload',data={'file':(io.BytesIO(df.to_csv(index=False).encode()),'selected.csv')})
            with client.session_transaction() as session:sid=session['id']
            path=Path(tmp)/sid/'variable_types.json';types=json.loads(path.read_text());types['坏列']='numeric_continuous';types['空列']='numeric_continuous';path.write_text(json.dumps(types))
            for route,y,extra in [('ols','weight',{}),('logit','event',{}),('glm','weight',{'type':'poisson'}),('glm','weight',{'type':'gamma'})]:
                for spec in [{'y_var':y,'X_vars':['age']},{'formula':f'{y} ~ age'}]:
                    with self.subTest(route=route,spec=spec):
                        result=client.post('/api/regression/'+route,json={**spec,**extra}).get_json()
                        self.assertTrue(result.get('success'),result)
                        self.assertEqual(result['n_obs'],16)
                        self.assertFalse(result.get('data_notes'))
            failed=client.post('/api/regression/ols',json={'y_var':'weight','X_vars':['坏列']})
            self.assertEqual(failed.status_code,400)
            self.assertIn('坏列',failed.get_json()['error'])
            data_path=Path(tmp)/sid/'data.pkl'
            source=pd.read_pickle(data_path);source['坏列']=pd.date_range('2020-01-01',periods=16);source.to_pickle(data_path)
            failed=client.post('/api/regression/ols',json={'y_var':'weight','X_vars':['坏列']})
            self.assertEqual(failed.status_code,400)
            self.assertIn('日期',failed.get_json()['error'])

    def test_basic_tests_use_selected_fields_and_correlations_keep_pairs(self):
        import numpy as np
        from scipy.stats import pearsonr, spearmanr
        with tempfile.TemporaryDirectory() as tmp:
            app=create_app(tmp,'selected-tests');client=app.test_client();client.post('/login',data={'token':'selected-tests'})
            df=pd.DataFrame({'age':[1.,2.,None,4.,5.,6.,7.,8.], 'weight':[1.,None,3.,9.,2.,8.,4.,11.],
                             'group':['a','a','a','b','b','b',None,'b'],'bad':['oops']*8})
            client.post('/api/upload',data={'file':(io.BytesIO(df.to_csv(index=False).encode()),'tests.csv')})
            with client.session_transaction() as session:sid=session['id']
            path=Path(tmp)/sid/'variable_types.json';types=json.loads(path.read_text());types['bad']='numeric_continuous';path.write_text(json.dumps(types))
            for method,reference in [('pearson',pearsonr),('spearman',spearmanr)]:
                r=client.post('/api/stats/correlation',json={'var1':'age','var2':'weight','method':method}).get_json()
                pairs=df[['age','weight']].dropna()
                self.assertTrue(r['success'],r);self.assertEqual(r['n_used'],6);self.assertEqual(r['n_dropped'],2)
                self.assertAlmostEqual(r['results']['correlation'],reference(pairs.age,pairs.weight).statistic)
                self.assertFalse(np.isclose(r['results']['correlation'],reference(df.age.dropna(),df.weight.dropna()).statistic))
            for route,payload in [('ttest',{'type':'paired','group1':'age','group2':'weight'}),
                                  ('ttest',{'type':'independent','continuous_var':'age','group_by':'group'}),
                                  ('anova',{'continuous_var':'age','group_var':'group'}),('normality',{'variable':'age'})]:
                response=client.post('/api/stats/'+route,json=payload)
                self.assertEqual(response.status_code,200,response.text)
            response=client.post('/api/stats/correlation',json={'var1':'age','var2':'bad'})
            self.assertEqual(response.status_code,400)

    def test_mixed_categories_are_reported_without_recoding_source(self):
        from datetime import datetime
        with tempfile.TemporaryDirectory() as tmp:create_app(tmp,'types')
        from src.core.analysis_data import prepare_analysis, AnalysisTypeConflict
        df = pd.DataFrame({f'field_{i}': pd.Series([datetime(2020,1,1), 1, '1'], dtype=object) for i in range(20)})
        original = df.copy(deep=True)
        with self.assertRaises(AnalysisTypeConflict) as caught:
            prepare_analysis(df, {c:'categorical' for c in df})
        self.assertEqual(len(caught.exception.issues),20)
        self.assertLess(len(str(caught.exception)),200)
        pd.testing.assert_frame_equal(df, original)
        # Explicit numeric semantics permit numeric strings, with source untouched.
        numeric = pd.DataFrame({'score':pd.Series([1,'2',None],dtype=object)})
        prepared, notes = prepare_analysis(numeric, {'score':'numeric_continuous'})
        self.assertEqual(prepared.score.iloc[:2].tolist(),[1.,2.])
        self.assertEqual(numeric.score.iloc[1],'2')
        self.assertEqual(notes,[])

    def test_formula_dependency_names_and_quoted_names(self):
        with tempfile.TemporaryDirectory() as tmp:create_app(tmp,'loader')
        from src.core.analysis_data import formula_columns
        cols=['y','age','group','中文 变量','unused']
        self.assertEqual(formula_columns('y ~ age * C(group) + I(age ** 2)',cols),['y','age','group'])
        self.assertEqual(formula_columns('y ~ Q("中文 变量")',cols),['y','中文 变量'])
        with self.assertRaises(ValueError):formula_columns('y ~ Q("absent")',cols)
if __name__=='__main__':unittest.main()
