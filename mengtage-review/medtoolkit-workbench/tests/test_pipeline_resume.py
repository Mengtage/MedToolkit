import base64
import fcntl
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from workbench.core import Store
from workbench.pipeline import run_pipeline
from workbench.screening_http import ScreeningService
from workbench.screening_autopilot import suggest_study_mappings


class ResumeTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.store=Store(self.tmp.name)
        self.out=run_pipeline(self.store,{'question':'adult postoperative pain trial', 'screening_mode':'rule_based', 'retrieve_open_access':True, 'synthesize':True, 'statistics_from_chart':[{'method':'tableone','unit':'study','columns':{'population':{'field':'population','type':'category'}},'parameters':{'variable_types':{'population':'categorical'}}}],
            'imports':[{'metadata':{'database':'Fixture','kind':'database','query':'pain','searched_at':'2026-11-22',
                'total_hits':1,'complete':True,'coverage_note':'synthetic isolated test'},
                'records':[{'title':'Adult postoperative pain clinical trial','abstract':'12 adult patients after surgery.'}]}]}, output_dir=str(Path(self.tmp.name)/'output'))
        self.s=ScreeningService(self.store)
    def resume(self):
        self.out=run_pipeline(self.store,{'project_id':self.out['project_id'],'resume_run_id':self.out['run_id'],'expected_revision':self.out['run_revision']})
        return self.out
    def finish_review(self,review,full=False,decision='include'):
        actor='researcher-owner'
        self.s.ledger.approve(review,actor,True)
        self.resume() # Model ballot only; human decision below is explicit test input.
        ballot=self.s.ledger.ballot(review,actor)
        decisions=[{'record_id':r['record_id'],'decision':decision,'reason':'Explicit synthetic test adjudication',
                    'locator':'p:1' if full else 'title',**({'reason_code':'population'} if decision=='exclude' else {}),**({'quote':'12 adult participants.'} if full else {})}
                   for r in ballot['records']]
        self.s.ledger.submit(review,actor,decisions,{'type':'human_manual'})
        self.s.ledger.reveal(review,actor)
        for d in decisions:self.s.ledger.adjudicate(review,actor,**d)
    def test_restart_keeps_ids_and_requires_revision(self):
        first=dict(self.out);self.resume()
        self.assertEqual(first['ta_review_id'],self.out['ta_review_id'])
        self.assertEqual(len(self.store.projects()),1)
        with self.assertRaises(ValueError):run_pipeline(self.store,{'project_id':first['project_id'],'resume_run_id':first['run_id'],'expected_revision':first['run_revision']})
        other=self.store.create('Other')
        with self.assertRaises(ValueError):run_pipeline(self.store,{'project_id':other,'resume_run_id':first['run_id'],'expected_revision':self.out['run_revision']})
    def test_end_to_end_resume_to_extraction_and_export(self):
        ta=self.out['ta_review_id'];self.finish_review(ta)
        self.assertEqual(self.resume()['status'],'needs_fulltext')
        self.s.fulltext.register(ta,'r000001','retrieved','Explicit test file','researcher-owner',filename='fixture.txt',
            content_base64=base64.b64encode(b'12 adult participants. Postoperative pain study.').decode())
        self.assertEqual(self.resume()['status'],'needs_fulltext_review')
        ft=self.out['ft_review_id'];self.finish_review(ft,full=True)
        self.assertEqual(self.resume()['status'],'needs_study_mapping')
        suggestions=suggest_study_mappings(self.s.studies,ft,'researcher-owner')
        self.s.studies.save(ft,'researcher-owner',suggestions['suggestions'],suggestions['screening_event_hash'],suggestions['mapping_event_hash'],True)
        self.assertEqual(self.resume()['status'],'needs_charting_review')
        chart=self.s.charting.state(ft,'researcher-owner')
        original_hash=chart['charting_event_hash'];self.resume()
        self.assertEqual(self.s.charting.state(ft,'researcher-owner')['charting_event_hash'],original_hash)
        for row in chart['charting']:
            for path,meta in row['field_evidence'].items():
                meta.update(status='not_applicable',reviewed_by='researcher-owner',review_note='Explicit synthetic fixture, not real research.')
        self.s.charting.save(ft,'researcher-owner',chart['charting'],chart['screening_event_hash'],chart['mapping_event_hash'],chart['charting_event_hash'],True)
        # Resolve a real field in this synthetic test, then exercise model orchestration.
        chart=self.s.charting.state(ft,'researcher-owner')
        row=chart['charting'][0];row['population']='12名成人受试者'
        row['field_evidence']['population']={'status':'verified','reviewed_by':'researcher-owner',
            'review_note':'Test source checked','sources':[{'locator':'p:1','quote':'12 adult participants.'}]}
        self.s.charting.save(ft,'researcher-owner',chart['charting'],chart['screening_event_hash'],chart['mapping_event_hash'],chart['charting_event_hash'],True)
        def model(instruction,payload):
            if 'claims' in payload:
                return {'checks':[{'claim_id':c['claim_id'],'verdict':'supported','reason':'Matches test source'} for c in payload['claims']]}
            return {'sections':[{'title':'研究人群','claims':[{'text':'纳入12名成人受试者。','kind':'finding','support':[next(iter(payload['facts']))]}]}]}
        with patch('workbench.synthesis.call_json',side_effect=model) as calls:
            with patch('workbench.writer.WriterService.export_word',side_effect=OSError('test export failure')):
                with self.assertRaisesRegex(OSError,'test export failure'):self.resume()
            self.assertEqual(calls.call_count,2)
            self.assertEqual(self.resume()['status'],'needs_author_review')
            self.assertTrue((Path(self.tmp.name)/'output'/'manuscript.docx').is_file())
            self.assertEqual(len(self.out['statistics_jobs']),1)
            self.assertEqual(self.out['statistics_jobs'][0]['lineage'][0]['cells']['population']['sources'][0]['quote'],'12 adult participants.')
            version=self.out['manuscript_version'];self.assertTrue(self.out['checks']['blockers'])
            self.resume();self.assertEqual(self.out['manuscript_version'],version)
            self.assertEqual(calls.call_count,2)
        # A later chart revision must invalidate cached results rather than return them.
        chart=self.s.charting.state(ft,'researcher-owner')
        self.s.charting.save(ft,'researcher-owner',chart['charting'],chart['screening_event_hash'],chart['mapping_event_hash'],chart['charting_event_hash'],True)
        with self.assertRaises(ValueError):self.resume()
    def test_zero_inclusions_stays_empty(self):
        self.finish_review(self.out['ta_review_id'],decision='exclude')
        self.assertEqual(self.resume()['status'],'no_eligible_records')
        self.assertNotIn('ft_review_id',self.out)

    def test_lock_prevents_concurrent_resume(self):
        path=self.store.artifact(self.out['project_id'],'pipeline-'+self.out['run_id']+'.lock')
        with path.open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with self.assertRaisesRegex(ValueError,'正在续跑'):self.resume()

    def test_dedup_descendant_can_resume_and_unrelated_source_cannot(self):
        from workbench.fulltext import json_hash
        out=run_pipeline(self.store,{'question':'Dedup test',
            'human_reviewer':'dedup-human','llm_reviewer':'dedup-model',
            'imports':[{'metadata':{'database':'Fixture','kind':'database','query':'same','searched_at':'2026-11-22',
                'total_hits':2,'complete':True,'coverage_note':'Synthetic fixture'},
                'records':[{'title':'Same title','pmid':'111'},{'title':'Same title','pmid':'222'}]}]})
        self.assertEqual(out['status'],'needs_dedup_review')
        project=out['project_id'];name=out['dedup_artifact']
        data=json.loads(self.store.artifact(project,name).read_text())
        self.store.save(project,'unrelated.json',{'records':[]})
        args={'project_id':project,'resume_run_id':out['run_id'],'expected_revision':out['run_revision']}
        with self.assertRaises(ValueError):run_pipeline(self.store,{**args,'dedup_artifact':'unrelated.json'})
        while data['pending_review_count']:
            idx=next(i for i,c in enumerate(data['review_candidates']) if not c.get('resolution'))
            job=self.store.enqueue(project,'dedup_review',{'source_artifact':name,'source_sha256':json_hash(data),
                'candidate_index':idx,'decision':'keep','reason':'Explicit test review'})
            name=self.store.run(job)['artifact'];data=json.loads(self.store.artifact(project,name).read_text())
        resumed=run_pipeline(self.store,{**args,'dedup_artifact':name})
        self.assertEqual(resumed['status'],'needs_title_abstract_review')
        self.assertIn('ta_review_id',resumed)

    def test_open_access_retrieval_advances_without_inventing_review(self):
        from workbench.fulltext import snapshot
        self.finish_review(self.out['ta_review_id'])
        document=snapshot(self.store,self.out['project_id'],'oa.txt',base64.b64encode(b'12 adult participants.').decode())
        acquired={'status':'available','snapshot':document,'source_url':'https://www.ebi.ac.uk/europepmc/webservices/rest/PMC456/fullTextXML','xml_sha256':'a'*64}
        with patch('workbench.open_fulltext.acquire',return_value=acquired) as network:
            self.assertEqual(self.resume()['status'],'needs_fulltext_review')
            self.resume();self.assertEqual(network.call_count,1)
        with self.store.db() as db:
            events=self.s.ledger._events(db,self.out['ft_review_id'])
        self.assertEqual([e['kind'] for e in events],['prepared'])

    def test_open_access_failure_stays_pending(self):
        self.finish_review(self.out['ta_review_id'])
        with patch('workbench.open_fulltext.acquire',side_effect=ValueError('wrong article identity')):
            self.assertEqual(self.resume()['status'],'needs_fulltext')
        self.assertEqual(self.out['retrieval']['records'][0]['status'],'pending')
        self.assertEqual(self.out['open_fulltext_attempts'][0]['status'],'error')
