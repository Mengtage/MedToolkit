import copy
import unittest
from unittest.mock import patch
import test_studies_prisma as fixture
from workbench.synthesis import validate_claims
from workbench.writer import WriterService
from workbench.writer_autopilot import batch_capture_and_freeze_evidence


class ClaimContractTest(unittest.TestCase):
    def setUp(self):
        self.facts={'f1':{'value':'12名受试者，无外部验证','sources':[], 'evidence_id':'R1','study_ids':['S1']},
                    'f2':{'value':'20名受试者','sources':[], 'evidence_id':'R2','study_ids':['S2']}}
        self.claim={'text':'纳入12名受试者，无外部验证。','kind':'finding','support':['f1']}
    def output(self, claim):
        return {'sections':[{'title':'研究设计','claims':[claim]}]}
    def test_citations_constructed_from_facts(self):
        sections,claims=validate_claims(self.output(self.claim),self.facts)
        self.assertIn('[E:R1]',sections[0]['body']);self.assertNotIn('[E:R2]',sections[0]['body'])
        self.assertEqual(claims[-1]['kind'],'heading')
    def test_removed_evidence_and_changed_number_invalidate_claim(self):
        for facts in ({'f2':self.facts['f2']},{'f1':{**self.facts['f1'],'value':'20名受试者'}}):
            with self.assertRaises(ValueError):validate_claims(self.output(self.claim),facts)
    def test_invented_numbers_citations_and_support_rejected(self):
        for change in ({'text':'144名受试者'},{'text':'研究结果 [E:R2]'},{'support':['absent']},{'support':[]}):
            with self.assertRaises(ValueError):validate_claims(self.output({**self.claim,**change}),self.facts)
    def test_comparison_requires_independent_studies(self):
        c={**self.claim,'kind':'comparison'}
        with self.assertRaises(ValueError):validate_claims(self.output(c),self.facts)
        c['support']=['f1','f2'];validate_claims(self.output(c),self.facts)
        self.facts['f2']['study_ids']=['S1']
        with self.assertRaises(ValueError):validate_claims(self.output(c),self.facts)


class SynthesisIntegrationTest(unittest.TestCase):
    call=fixture.StudyPrismaTests.call
    finish=fixture.StudyPrismaTests.finish
    mapping=fixture.StudyPrismaTests.mapping
    save=fixture.StudyPrismaTests.save
    def setUp(self):
        fixture.StudyPrismaTests.setUp(self)
        self.save()
        self.s.charting.extract(self.r,'human',mode='structured',save=True)
        state=self.s.charting.state(self.r,'human')
        for row in state['charting']:
            row['population']='成人受试者'
            row['field_evidence']['population']={'status':'verified','sources':[{'locator':row['locator'],'quote':row['quote']}],
                'reviewed_by':'human','review_note':'Synthetic fixture: checked population against source.'}
        self.s.charting.save(self.r,'human',state['charting'],state['screening_event_hash'],state['mapping_event_hash'],state['charting_event_hash'],True)
        self.writer=WriterService(self.store)
        self.package=batch_capture_and_freeze_evidence(self.writer,self.s,self.pid,self.r,'human',include_statistics=False)
    def fake(self, instruction, payload):
        if 'claims' in payload:
            return {'checks':[{'claim_id':c['claim_id'],'verdict':'supported','reason':'Supported by fixture excerpt.'} for c in payload['claims']]}
        return {'sections':[{'title':'人群特征','claims':[{'text':'研究纳入成人受试者。','kind':'finding','support':[next(iter(payload['facts']))]}]}]}
    def test_synthesis_export_and_provenance_invalidation(self):
        with patch('workbench.synthesis.call_json',side_effect=self.fake) as call:
            out=self.writer.dispatch('synthesize',{'project':self.pid,'evidence_id':self.package['evidence_id'],'review':self.r,'save_manuscript':True})
        self.assertEqual(call.call_count,2)
        version=out['manuscript']['id']
        self.assertEqual(out['manuscript']['origin'],'model_synthesis')
        self.assertEqual(out['manuscript']['llm_calls'],2)
        self.assertTrue(out['manuscript']['checks']['blockers'])
        self.assertTrue(self.writer.export_word(self.pid,version)['academic_content_base64'])
        with self.assertRaises(ValueError):self.writer.review(self.pid,version,'approved','human','not reviewed',True)
        state=self.s.charting.state(self.r,'human')
        self.s.charting.save(self.r,'human',state['charting'],state['screening_event_hash'],state['mapping_event_hash'],state['charting_event_hash'],True)
        with self.assertRaises(ValueError):self.writer.export(self.pid,version)
    def test_semantic_rejection_saves_audit_not_manuscript(self):
        def reject(instruction,payload):
            if 'claims' in payload:
                return {'checks':[{'claim_id':c['claim_id'],'verdict':'uncertain','reason':'Insufficient support.'} for c in payload['claims']]}
            return self.fake(instruction,payload)
        with patch('workbench.synthesis.call_json',side_effect=reject):
            out=self.writer.synthesize(self.pid,self.package['evidence_id'],self.r,save_manuscript=True)
        self.assertEqual(out['status'],'rejected');self.assertNotIn('manuscript',out)
        self.assertEqual(self.writer.load(self.pid,out['synthesis_id'])['status'],'rejected')
    def test_empty_checker_response_and_upstream_change_block(self):
        def empty(instruction,payload):
            return {'checks':[]} if 'claims' in payload else self.fake(instruction,payload)
        with patch('workbench.synthesis.call_json',side_effect=empty):
            with self.assertRaises(ValueError):self.writer.synthesize(self.pid,self.package['evidence_id'],self.r)
        def changed(instruction,payload):
            if 'claims' in payload:
                self.s.charting.extract(self.r,'human',mode='structured',save=True)
            return self.fake(instruction,payload)
        with patch('workbench.synthesis.call_json',side_effect=changed):
            with self.assertRaises(ValueError):self.writer.synthesize(self.pid,self.package['evidence_id'],self.r)
