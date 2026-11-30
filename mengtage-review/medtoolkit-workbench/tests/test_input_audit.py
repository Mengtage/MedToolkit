import tempfile
import unittest
from workbench.input_audit import audit_inputs
from workbench.core import Store
from workbench.pipeline import run_pipeline


class InputAuditTests(unittest.TestCase):
    def config(self):
        return {'question':'Input audit','imports':[{'metadata':{'database':'Fixture','kind':'database',
            'query':'test','searched_at':'2026-11-23','total_hits':1,'complete':True,'coverage_note':'test declaration'},
            'records':[{'title':'One report'}]}]}

    def test_import_count_does_not_claim_study_count_or_verified_coverage(self):
        report=audit_inputs(self.config())
        self.assertEqual(report['imported_record_count'],1)
        self.assertEqual(report['imports'][0]['assurance'],'human_declared_not_independently_verified')
        self.assertNotIn('study_count',report)

    def test_public_or_source_like_fields_do_not_verify_statistics(self):
        config=self.config();config['statistics']=[{'method':'tableone','classification':'public',
            'rows':[{'auroc':0.99,'pmid':'123','verified':True}]},{'classification':'synthetic','table':[[1,2]]}]
        report=audit_inputs(config)
        self.assertIn('synthetic_statistics_present',report['issues'])
        self.assertTrue(all(s['evidence_link_status']=='not_verified_by_pipeline_input_contract' for s in report['statistics']))
        self.assertNotIn('0.99',str(report))

    def test_unknown_total_not_inferred_from_file_length(self):
        config=self.config();item=config['imports'][0];item.pop('records');item.update(filename='test.ris',content='TY  - JOUR\nTI  - One\nER  -\n');item['metadata']['total_hits']=None
        with tempfile.TemporaryDirectory() as directory:
            store=Store(directory)
            with self.assertRaises(ValueError):run_pipeline(store,config)
            self.assertEqual(store.projects(),[])

    def test_pipeline_returns_audit_and_resume_retains_it(self):
        with tempfile.TemporaryDirectory() as directory:
            store=Store(directory);out=run_pipeline(store,self.config())
            self.assertEqual(out['status'],'needs_title_abstract_review')
            again=run_pipeline(store,{'project_id':out['project_id'],'resume_run_id':out['run_id'],'expected_revision':out['run_revision']})
            self.assertEqual(again['input_audit'],out['input_audit'])
