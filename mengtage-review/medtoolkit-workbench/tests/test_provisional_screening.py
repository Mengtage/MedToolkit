import copy,json,tempfile,unittest
from unittest.mock import Mock
from workbench.core import Store
from workbench.provisional_screening import screen_batch,validate

class CriterionScreeningTest(unittest.TestCase):
    def setUp(self):
        self.records=[{'report_id':'r1','title':'Pilot study','abstract':'Machine learning for postoperative pain in 12 patients.'}]
        self.protocol={'criteria':{'ai':'ML required','original':'Completed original studies including feasibility'}}
        self.output={'assessments':[{'report_id':'r1','criteria':{
            'ai':{'status':'yes','reason':'ML reported','field':'abstract','quote':'Machine learning'},
            'original':{'status':'yes','reason':'Pilot eligible','field':'title','quote':'Pilot study'}}}]}
    def model_output(self):
        return {'assessments':[{'report_id':'r1','criteria':{
            'ai':{'status':'yes','reason':'ML reported','evidence_id':'abstract:0'},
            'original':{'status':'yes','reason':'Pilot eligible','evidence_id':'title:0'}}}]}
    def test_feasibility_not_an_extra_exclusion_criterion(self):
        self.assertEqual(validate(self.output,self.records,self.protocol)[0]['decision'],'seek_fulltext')
        self.output['assessments'][0]['criteria']['efficacy']={'status':'no'}
        with self.assertRaises(ValueError):validate(self.output,self.records,self.protocol)
    def test_unclear_is_not_excluded(self):
        c=self.output['assessments'][0]['criteria']['ai'];c.update(status='unclear',quote='')
        self.assertEqual(validate(self.output,self.records,self.protocol)[0]['decision'],'uncertain')
    def test_invented_quote_and_missing_evidence_rejected(self):
        for quote in ('invented source',''):
            self.output['assessments'][0]['criteria']['ai']['quote']=quote
            with self.assertRaises(ValueError):validate(self.output,self.records,self.protocol)
    def test_missing_records_or_criteria_rejected(self):
        bad=copy.deepcopy(self.output);bad['assessments']=[]
        with self.assertRaises(ValueError):validate(bad,self.records,self.protocol)
        del self.output['assessments'][0]['criteria']['ai']
        with self.assertRaises(ValueError):validate(self.output,self.records,self.protocol)
    def test_resume_and_protocol_change(self):
        with tempfile.TemporaryDirectory() as d:
            store=Store(d);pid=store.create('test');call=Mock(return_value=self.model_output())
            _,first=screen_batch(store,pid,self.records,self.protocol,'test-provider',call)
            _,second=screen_batch(store,pid,self.records,self.protocol,'test-provider',call)
            self.assertFalse(first['cached']);self.assertTrue(second['cached']);self.assertEqual(call.call_count,1)
            protocol=copy.deepcopy(self.protocol);protocol['criteria']['ai']='Updated AI scope'
            screen_batch(store,pid,self.records,protocol,'test-provider',call)
            self.assertEqual(call.call_count,2)
    def test_failure_is_not_cached(self):
        with tempfile.TemporaryDirectory() as d:
            store=Store(d);pid=store.create('test');call=Mock(side_effect=TimeoutError())
            with self.assertRaises(TimeoutError):screen_batch(store,pid,self.records,self.protocol,'test',call)
            self.assertFalse(list((store.root/pid).glob('provisional-screen-*.json')))
    def test_tampered_cache_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            store=Store(d);pid=store.create('test');call=Mock(return_value=self.model_output())
            _,m=screen_batch(store,pid,self.records,self.protocol,'test',call)
            p=store.artifact(pid,m['artifact']);v=json.loads(p.read_text());v['output']={};p.write_text(json.dumps(v))
            with self.assertRaises(ValueError):screen_batch(store,pid,self.records,self.protocol,'test',call)

    def test_rejected_response_is_not_an_accepted_checkpoint(self):
        with tempfile.TemporaryDirectory() as d:
            store=Store(d);pid=store.create('test')
            bad=self.model_output();bad['assessments'][0]['criteria']['ai']['evidence_id']='invented'
            with self.assertRaises(ValueError):screen_batch(store,pid,self.records,self.protocol,'test',Mock(return_value=bad))
            self.assertFalse(list((store.root/pid).glob('provisional-screen-*.json')))
            self.assertEqual(len(list((store.root/pid).glob('rejected-screen-*.json'))),1)
            _,m=screen_batch(store,pid,self.records,self.protocol,'test',Mock(return_value=self.model_output()))
            self.assertFalse(m['cached'])
    def test_duplicate_id_rejected(self):
        records=self.records+[dict(self.records[0],report_id='r2')]
        bad={'assessments':self.output['assessments']*2}
        with self.assertRaises(ValueError):validate(bad,records,self.protocol)
    def test_date_only_exclusion_stays_pending_adjudication(self):
        record=dict(self.records[0],publication_date='2022-08-01')
        protocol={'criteria':{'date':'December 2022 onward'}}
        output={'assessments':[{'report_id':'r1','criteria':{'date':{
            'status':'no','reason':'Before cutoff','field':'publication_date','quote':'2022-08-01'}}}]}
        self.assertEqual(validate(output,[record],protocol)[0]['decision'],'uncertain')

    def test_source_ids_resolve_to_original_text(self):
        from workbench.provisional_screening import evidence_records,resolve_evidence
        enriched=evidence_records(self.records)
        out=resolve_evidence(self.model_output(),enriched)
        self.assertEqual(out['assessments'][0]['criteria']['ai']['quote'],self.records[0]['abstract'])
        bad=self.model_output();bad['assessments'][0]['criteria']['ai']['evidence_id']='abstract:999'
        with self.assertRaises(ValueError):resolve_evidence(bad,enriched)
