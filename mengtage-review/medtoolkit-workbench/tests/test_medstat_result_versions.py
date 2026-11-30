from cleaning_test_helpers import missing_policy_request
import io
import tempfile
import unittest
from pathlib import Path
from workbench.medstat_ui import create_app

class ResultVersions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as tmp:
            create_app(tmp, 'test-loader')

    def test_policy_invalidates_export_and_rerun_keeps_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            app=create_app(tmp,'version-test');client=app.test_client()
            client.post('/login',data={'token':'version-test'})
            client.post('/api/upload',data={'file':(io.BytesIO(b'x,y\n1,2\n2,5\n3,5\n4,9\n-999,10\n6,11\n'),'sample.csv')})
            fit={'y_var':'y','X_vars':['x']}
            self.assertTrue(client.post('/api/regression/ols',json=fit).get_json()['success'])
            old=client.get('/api/result-status').get_json()['results'][0]
            self.assertEqual(old['configuration']['parameters'],fit)
            self.assertTrue(old['started_at'])
            self.assertEqual(len(old['program_revision']),64)
            self.assertEqual(old['state'],'current')
            import zipfile,json
            exported=client.post('/api/export/all',json={'format':'zip'})
            self.assertEqual(exported.status_code,200)
            with zipfile.ZipFile(io.BytesIO(exported.data)) as archive:
                manifest=json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['runs'][0]['result_name'],'ols_regression')
                self.assertEqual(manifest['runs'][0]['run_id'],old['run_id'])

            missing_policy_request(client,json={'columns':['x'],'codes':[-999],'action':'apply'})
            self.assertEqual(client.get('/api/result-status').get_json()['results'][0]['state'],'stale')
            self.assertEqual(client.post('/api/export/all',json={'format':'zip'}).status_code,400)
            self.assertTrue(client.post('/api/regression/ols',json=fit).get_json()['success'])
            new=client.get('/api/result-status').get_json()['results'][0]
            self.assertEqual(new['state'],'current');self.assertNotEqual(old['run_id'],new['run_id'])
            self.assertEqual(len(list(Path(tmp).rglob('analysis_runs/*.json'))),2)
            failed=client.post('/api/regression/ols',json={'y_var':'y','X_vars':['x','x']}).get_json()
            self.assertFalse(failed['success'])
            self.assertEqual(failed['analysis_run']['state'],'failed')
            self.assertEqual(client.get('/api/result-status').get_json()['results'][0]['state'],'failed')
            self.assertEqual(client.post('/api/export/all',json={'format':'zip'}).status_code,400)
            self.assertEqual(len(list(Path(tmp).rglob('analysis_runs/*.json'))),3)

    def test_execution_snapshot_does_not_adopt_changed_policy(self):
        from src.core import result_store as store
        with tempfile.TemporaryDirectory() as tmp:
            initial=store.revision(tmp)
            store.atomic_json(Path(tmp)/'result_missing_policy.json',{'x':[-999]})
            record=store.save(tmp,'ols',{'coefficients':{'x':1}},initial,configuration={'predictors':['x']})
            self.assertEqual(store.status(tmp,'ols')['state'],'stale')
            self.assertEqual(record['configuration'],{'predictors':['x']})

    def test_page_status_refresh_for_success_and_failure_responses(self):
        import subprocess
        html=(Path(__file__).resolve().parents[1]/'modules/MedStat/templates/index.html').read_text()
        start=html.index('        async function refreshAnalysisState()')
        end=html.index('        function formatEstimate',start)
        js="""
const assert=require('node:assert/strict');
const banner={hidden:true,textContent:''};
global.window=globalThis;global.document={getElementById:()=>banner};
let state='stale',calls=0;
global.fetch=async(url)=>{calls++; return url==='/api/result-status'?{ok:true,status:200,json:async()=>({results:state?[{result_name:'ols_regression',state}]:[]})}:{ok:false,status:400,json:async()=>({error:'failed'})};};
"""+html[start:end]+"""
(async()=>{
 await refreshAnalysisState();assert.equal(banner.hidden,false);assert(banner.textContent.includes('已过期'));
 state='failed';const result=await fetch('/api/regression/ols',{method:'POST'});
 assert.equal(result.status,400);assert(banner.textContent.includes('最近运行失败'));assert.equal(calls,3);
 state=null;await refreshAnalysisState();assert.equal(banner.hidden,true);
})().catch(e=>{console.error(e);process.exitCode=1;});
"""
        subprocess.run(['node','-e',js],check=True,capture_output=True,text=True)

    def test_revision_policy_order_and_legacy_state(self):
        from src.core import result_store as store
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);store.atomic_json(p/'result_missing_policy.json',{'b':[], 'a':[]})
            first=store.revision(p)
            store.atomic_json(p/'result_missing_policy.json',{'a':[], 'b':[]})
            self.assertEqual(first,store.revision(p))
            store.atomic_json(p/'result_old.json',{'success':True})
            self.assertEqual(store.status(p,'old')['state'],'unverified')
if __name__=='__main__':unittest.main()
