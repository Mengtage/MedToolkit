import json
import tempfile
import unittest
from unittest.mock import patch
from workbench.core import Store
from workbench.provisional_review import ProvisionalReview

class ProvisionalReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.store=Store(self.tmp.name);self.project=self.store.create('Fixture')
        self.source=self.store.save(self.project,'source.json',{'method':'deduplication','pending_review_count':0,
           'groups':[{'canonical_record_id':'d1'}],'records':[{'title':'AI pain assessment','pmid':'123'}]})
        self.service=ProvisionalReview(self.store)
        self.artifact=self.service.prepare(self.project,self.source,'User requests provisional continuation')
    def decision(self):return {'report_id':'d1','decision':'seek_fulltext','reason':'Relevant assessment task',
                               'field':'title','quote':'AI pain assessment'}
    def provenance(self):return {'actor':'fixture-AI','method':'current_session_AI','input_artifact':self.artifact,'note':'test-only'}
    def test_no_human_decisions_and_source_bound_retrieval(self):
        name=self.service.decide(self.project,self.artifact,[self.decision()],self.provenance())
        with patch('workbench.open_fulltext.acquire',return_value={'status':'unavailable','reason':'no_open_copy'}) as acquire:
            name,result=self.service.retrieve(self.project,name,'d1')
            self.assertEqual(acquire.call_args.args[2]['pmid'],'123')
        state=self.service.load(self.project,name)
        self.assertFalse(state['human_reviewed'])
        self.assertEqual(state['decisions']['d1']['decision'],'seek_fulltext')
        self.assertEqual(result['status'],'unavailable')
        with self.store.db() as db:
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='screening_events'").fetchone())
    def test_fabricated_evidence_and_final_inclusion_rejected(self):
        for change in ({'quote':'invented'},{'decision':'include'},{'report_id':'unknown'}):
            with self.assertRaises(ValueError):self.service.decide(self.project,self.artifact,[{**self.decision(),**change}],self.provenance())
    def test_source_tampering_and_unassessed_acquisition_rejected(self):
        with self.assertRaises(ValueError):self.service.retrieve(self.project,self.artifact,'d1')
        self.store.artifact(self.project,self.source).write_text('{}')
        with self.assertRaises(ValueError):self.service.load(self.project,self.artifact)

    def test_abstract_rebase_rejects_other_edits(self):
        from workbench.fulltext import json_hash
        source=json.loads(self.store.artifact(self.project,self.source).read_text())
        repaired=json.loads(json.dumps(source))
        repaired.update(source_artifact=self.source,source_sha256=json_hash(source))
        repaired['records'][0]['abstract']='P < 0.001 and n > 20'
        self.store.save(self.project,'repair.json',repaired)
        name=self.service.rebase_abstracts(self.project,self.artifact,'repair.json')
        self.assertIn('P <',self.service.load(self.project,name)['records'][0]['record']['abstract'])
        repaired['records'][0]['pmid']='999'
        self.store.save(self.project,'bad-repair.json',repaired)
        with self.assertRaises(ValueError):self.service.rebase_abstracts(self.project,self.artifact,'bad-repair.json')

    def test_chart_requires_source_quote_and_never_claims_verification(self):
        import base64
        from workbench.fulltext import snapshot
        name=self.service.decide(self.project,self.artifact,[self.decision()],self.provenance())
        doc=snapshot(self.store,self.project,'fixture.txt',base64.b64encode(b'The cohort contained 25 patients.').decode())
        with patch('workbench.open_fulltext.acquire',return_value={'status':'available','snapshot':doc}):
            name,_=self.service.retrieve(self.project,name,'d1')
        field={'field':'sample','value':'25 patients','locator':'p:1','quote':'25 patients'}
        provenance={**self.provenance(),'input_artifact':name}
        with self.assertRaises(ValueError):self.service.chart(self.project,name,'d1',[{**field,'quote':'250 patients'}],provenance)
        new=self.service.chart(self.project,name,'d1',[field],provenance)
        self.assertEqual(self.service.load(self.project,new)['charting']['d1']['status'],'AI_extracted_unverified')
        self.store.artifact(self.project,doc['blob']).write_text('changed')
        with self.assertRaises(ValueError):self.service.chart(self.project,name,'d1',[field],provenance)

    def test_publisher_document_requires_title_and_doi_on_first_page(self):
        import base64
        source=json.loads(self.store.artifact(self.project,self.source).read_text())
        source['records'][0]['doi']='10.1234/example'
        self.store.save(self.project,self.source,source)
        name=self.service.prepare(self.project,self.source,'provisional')
        name=self.service.decide(self.project,name,[self.decision()],{**self.provenance(),'input_artifact':name})
        valid=base64.b64encode(b'AI pain assessment 10.1234/example\fMethods and results').decode()
        saved=self.service.register_public_document(self.project,name,'d1','article.txt',valid,'https://example.org/article')
        self.assertEqual(self.service.load(self.project,saved)['retrieval']['d1']['provider'],'publisher_document')
        for text in [b'Other title 10.1234/example',b'AI pain assessment 10.1234/wrong',b'Other title\fAI pain assessment 10.1234/example']:
            with self.assertRaises(ValueError):self.service.register_public_document(self.project,name,'d1','wrong.txt',base64.b64encode(text).decode(),'https://example.org/article')

class AbstractIntegrityTests(unittest.TestCase):
    def test_html_removal_preserves_inequalities_and_results(self):
        from workbench.adapters import abstract_plaintext
        text='<h4>Results</h4><p>P < 0.001; n > 20; accuracy 80% &amp; specificity 70%.</p>'
        output=abstract_plaintext(text)
        self.assertIn('P < 0.001; n > 20; accuracy 80% & specificity 70%.',output)
        self.assertNotIn('<p>',output)

class AbstractReplayTests(unittest.TestCase):
    def test_replay_changes_only_matching_abstract_and_preserves_original(self):
        import hashlib,re
        from workbench.abstract_repair import repair
        with tempfile.TemporaryDirectory() as tmp:
            store=Store(tmp);project=store.create('Replay fixture')
            raw='<p>P < 0.001; n > 20</p>';old=re.sub(r'<[^>]+>',' ',raw).strip()
            original={'records':[{'pmid':'123','abstract':old},{'pmid':'456','abstract':'untouched'}]}
            store.save(project,'dedup.json',original)
            payload=json.dumps({'resultList':{'result':[{'pmid':'123','abstractText':raw}]}})
            store.save(project,'fixture-source-0.json',{'json':payload,'sha256':hashlib.sha256(payload.encode()).hexdigest()})
            collection={'sources':[{'id':'one'}]}
            source={'metadata':{'database':'Europe PMC'},'original_artifact':'fixture-search.json'}
            with patch('workbench.abstract_repair.SourceService.load',side_effect=[(collection,None),(source,None)]):
                result=repair(store,project,'collection','dedup.json')
            updated=json.loads(store.artifact(project,result['artifact']).read_text())
            self.assertEqual(result['candidate_abstracts_repaired'],1)
            self.assertEqual(updated['records'][0]['abstract'],'P < 0.001; n > 20')
            self.assertEqual(updated['records'][1],original['records'][1])
            self.assertEqual(json.loads(store.artifact(project,'dedup.json').read_text()),original)
