from cleaning_test_helpers import missing_policy_request
import io
import unittest
import pandas as pd
from workbench.medstat_ui import create_app

class MissingSemantics(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import tempfile
        cls.tmp=tempfile.TemporaryDirectory()
        cls.app=create_app(cls.tmp.name,'test')
        from src.core.data_import import DataImporter
        from src.analysis.quality_control import MissingDataAnalyzer
        cls.Importer=DataImporter;cls.Analyzer=MissingDataAnalyzer
    @classmethod
    def tearDownClass(cls):cls.tmp.cleanup()
    def test_formats_share_missing_policy_and_keep_meaning(self):
        tokens=['NA',' na ','\t','无','不适用','unknown','none','-','.', '-999','0']
        df=pd.DataFrame({'answer':tokens,'id':['00'+str(i) for i in range(len(tokens))]})
        outputs=[]
        for ext in ['csv','xlsx']:
            buf=io.BytesIO()
            if ext=='csv':buf.write(df.to_csv(index=False).encode())
            else:df.to_excel(buf,index=False)
            buf.seek(0);imp=self.Importer();out=imp.read_file(buf,'test.'+ext)
            self.assertEqual(out.answer.isna().tolist(),[True]*3+[False]*8)
            self.assertEqual(out.answer.iloc[3:].tolist(),tokens[3:])
            self.assertEqual(imp.metadata['text_missing_normalization']['converted_counts']['answer'],3)
            outputs.append(out)
        pd.testing.assert_frame_equal(outputs[0],outputs[1])
    def test_explicit_policy_is_column_specific_and_nonmutating(self):
        df=pd.DataFrame({'a':['无','NA',' '],'b':['无','NA',' ']})
        out=self.Analyzer(df,missing_codes={'a':['无']}).normalized_data()
        self.assertEqual(out.a.isna().tolist(),[True,False,False])
        self.assertEqual(out.b.isna().tolist(),[False,True,True])
        self.assertEqual(df.a.tolist(),['无','NA',' '])
    def test_policy_preview_apply_reset_and_analysis(self):
        client=self.app.test_client();client.post('/login',data={'token':'test'})
        response=client.post('/api/upload',data={'file':(io.BytesIO(b'x,y\n1,3\n2,4\n-999,5\n4,8\n5,9\n6,10\n'),'sample.csv')})
        self.assertEqual(response.status_code,200)
        payload={'columns':['x'],'codes':[-999],'action':'preview'}
        result=missing_policy_request(client,json=payload).get_json()
        self.assertFalse(result['applied']);self.assertEqual(result['changes'][0]['added'],1)
        self.assertEqual(client.get('/api/missing-policy').get_json()['policy'],{})
        payload['action']='apply'
        self.assertTrue(missing_policy_request(client,json=payload).get_json()['applied'])
        fit=client.post('/api/regression/ols',json={'y_var':'y','X_vars':['x']}).get_json()
        self.assertTrue(fit['success'],fit);self.assertEqual(fit['n_obs'],5)
        payload['mode']='reset'
        result=missing_policy_request(client,json=payload).get_json()
        self.assertEqual(result['changes'][0]['after'],0)
        fit=client.post('/api/regression/ols',json={'y_var':'y','X_vars':['x']}).get_json()
        self.assertEqual(fit['n_obs'],6)
        for bad in [dict(columns=['absent'],codes=[]),dict(columns=['x'],codes=[{}])]:
            self.assertEqual(missing_policy_request(client,json=bad).status_code,400)

    def test_imported_text_missing_can_be_restored_from_source(self):
        from pathlib import Path
        import hashlib
        client=self.app.test_client();client.post('/login',data={'token':'test'})
        client.post('/api/upload',data={'file':(io.BytesIO('answer,age\nNA,20\n无,30\nunknown,40\n'.encode()),'source.csv')})
        with client.session_transaction() as session:sid=session['id']
        source=Path(self.tmp.name)/sid/'source_data.pkl'
        original_hash=hashlib.sha256(source.read_bytes()).hexdigest()
        self.assertEqual(pd.read_pickle(source).answer.tolist(),['NA','无','unknown'])
        preview=missing_policy_request(client,json={'columns':['answer'],'codes':[],'mode':'native','action':'preview'}).get_json()
        self.assertEqual(preview['changes'][0]['before'],1)
        self.assertEqual(preview['changes'][0]['after'],0)
        missing_policy_request(client,json={'columns':['answer'],'codes':[],'mode':'native','action':'apply'})
        export=client.post('/api/export/data',json={'format':'csv'})
        data=pd.read_csv(io.BytesIO(export.data),keep_default_na=False)
        self.assertEqual(data.answer.tolist(),['NA','无','unknown'])
        missing_policy_request(client,json={'columns':['answer'],'codes':[],'mode':'reset','action':'apply'})
        missing=client.post('/api/missing-analysis',json={}).get_json()
        row=next(r for r in missing['results']['stats'] if r['variable']=='answer')
        self.assertEqual(row['missing_count'],1)
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(),original_hash)

    def test_numeric_sentinels_and_blank_numeric(self):
        csv=b'x,y\n1,4\nNA,-999\n3,5\n'
        out=self.Importer().read_file(io.BytesIO(csv),'a.csv')
        self.assertTrue(pd.api.types.is_numeric_dtype(out.x))
        self.assertEqual(out.y.iloc[1],-999)
        self.assertTrue(self.Analyzer(out,{'y':[-999]}).normalized_data().y.isna().iloc[1])
if __name__=='__main__':unittest.main()
