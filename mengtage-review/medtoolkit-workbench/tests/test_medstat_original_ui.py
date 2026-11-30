import io,json,tempfile,unittest
from pathlib import Path
import pandas as pd
from workbench.medstat_ui import create_app


class OriginalMedStatTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.app=create_app(self.temp.name,'test-access-'+'x'*40)
        self.app.config['TESTING']=True
        self.client=self.app.test_client()
        self.client.post('/login',data={'token':'test-access-'+'x'*40})
        self.df=pd.DataFrame({'group':[1.,1.,1.,2.,2.,2.], 'age':[20.,30.,40.,25.,35.,45.]})

    def upload(self,raw,name,**kwargs):
        result=self.client.post('/api/upload',data={'file':(io.BytesIO(raw),name),**kwargs})
        self.assertEqual(result.status_code,200,result.get_data(as_text=True))
        return result.get_json()

    def test_login_and_original_page(self):
        other=self.app.test_client()
        self.assertEqual(other.get('/api/health').status_code,401)
        self.assertEqual(other.get('/').status_code,302)
        self.assertIn('uploadArea',self.client.get('/').get_data(as_text=True))
        self.assertEqual(self.client.post('/api/upload',headers={'Origin':'https://other.invalid'}).status_code,403)

    def test_csv_excel_xls_sav_equal_tableone_and_export(self):
        import pyreadstat,xlwt
        excel=io.BytesIO()
        with pd.ExcelWriter(excel,engine='openpyxl') as writer:
            pd.DataFrame({'wrong':[999]}).to_excel(writer,sheet_name='skip',index=False)
            self.df.to_excel(writer,sheet_name='analysis',index=False)
        inspect=self.upload(excel.getvalue(),'data.xlsx',inspect='1')
        self.assertEqual(inspect['sheet_names'],['skip','analysis'])
        workbook=xlwt.Workbook();sheet=workbook.add_sheet('analysis')
        for c,name in enumerate(self.df.columns):sheet.write(0,c,name)
        for r,row in enumerate(self.df.itertuples(index=False),1):
            for c,value in enumerate(row):sheet.write(r,c,value)
        old_excel=io.BytesIO();workbook.save(old_excel)
        sav=Path(self.temp.name)/'fixture.sav'
        pyreadstat.write_sav(self.df,str(sav),column_labels={'group':'治疗组','age':'年龄'},
            variable_value_labels={'group':{1:'A',2:'B'}},variable_measure={'group':'nominal','age':'scale'})
        outputs=[]
        for raw,name,args in [(self.df.to_csv(index=False).encode(),'data.csv',{}),
            (excel.getvalue(),'data.xlsx',{'sheet_name':'analysis'}),
            (old_excel.getvalue(),'data.xls',{}),(sav.read_bytes(),'data.sav',{})]:
            data=self.upload(raw,name,**args)
            self.assertEqual(data['row_count'],6)
            self.assertEqual(data['variable_types']['group'],'categorical')
            self.assertEqual([r['age'] for r in data['data']],self.df.age.tolist())
            table=self.client.post('/api/tableone',json={'group_by':'group','pval':True,'smd':True})
            self.assertEqual(table.status_code,200,table.get_data(as_text=True));outputs.append(table.get_json())
            export=self.client.post('/api/export/data',json={'format':'excel'})
            self.assertEqual(export.status_code,200)
            pd.testing.assert_frame_equal(pd.read_excel(io.BytesIO(export.data)),self.df,check_dtype=False)
        for out in outputs:
            self.assertEqual(out['rows'],outputs[0]['rows'])
            self.assertEqual(out['n'],outputs[0]['n'])
            self.assertEqual([float(v) for v in out['headers'][1:3]],[1.,2.])

    def test_sav_missing_labels_retained_and_refresh_keeps_session(self):
        import pyreadstat
        df=self.df.copy();df.loc[0,'age']=999
        path=Path(self.temp.name)/'missing.sav'
        pyreadstat.write_sav(df,str(path),column_labels={'age':'年龄'},missing_ranges={'age':[999]},
            variable_value_labels={'group':{1:'A',2:'B'}},variable_measure={'group':'nominal','age':'scale'})
        data=self.upload(path.read_bytes(),'missing.sav')
        self.assertIsNone(data['data'][0]['age'])
        self.assertEqual(data['data'][0]['group'],1)
        self.assertEqual(data['import_metadata']['variable_labels']['age'],'年龄')
        self.assertIn('age',data['import_metadata']['missing_ranges'])
        self.client.get('/')
        self.assertEqual(self.client.post('/api/tableone',json={'group_by':'group'}).status_code,200)
        saved=list(Path(self.temp.name).glob('*/original-upload.bin'))
        self.assertEqual(saved[0].read_bytes(),path.read_bytes())

    def test_bad_sheet_and_invalid_file_do_not_replace_dataset(self):
        self.upload(self.df.to_csv(index=False).encode(),'valid.csv')
        bad=self.client.post('/api/upload',data={'file':(io.BytesIO(b'not sav'),'bad.sav')})
        self.assertGreaterEqual(bad.status_code,400)
        excel=io.BytesIO();self.df.to_excel(excel,index=False)
        bad_sheet=self.client.post('/api/upload',data={'file':(io.BytesIO(excel.getvalue()),'data.xlsx'),'sheet_name':'absent'})
        self.assertEqual(bad_sheet.status_code,400)
        result=self.client.post('/api/export/data',json={'format':'csv'})
        self.assertEqual(result.status_code,200)
        self.assertEqual(len(pd.read_csv(io.BytesIO(result.data))),6)

    def test_compressed_sav(self):
        import pyreadstat
        path=Path(self.temp.name)/'data.zsav'
        pyreadstat.write_sav(self.df,str(path),compress=True)
        data=self.upload(path.read_bytes(),'data.zsav')
        self.assertEqual(data['row_count'],6)
        self.assertEqual(data['data'][0]['age'],20)
