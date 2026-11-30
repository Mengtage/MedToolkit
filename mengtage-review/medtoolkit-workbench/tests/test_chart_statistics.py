import copy
import unittest
from unittest.mock import patch
import test_studies_prisma as fixture
from workbench.chart_statistics import build, check_config, verify_payload
from workbench.pipeline import run_pipeline
from workbench.writer_statistics import load


class ChartStatisticsTest(unittest.TestCase):
    call=fixture.StudyPrismaTests.call
    finish=fixture.StudyPrismaTests.finish
    mapping=fixture.StudyPrismaTests.mapping
    save=fixture.StudyPrismaTests.save
    def setUp(self):
        fixture.StudyPrismaTests.setUp(self)
        self.save(self.mapping([['s1'],['s2']]))
        self.s.charting.extract(self.r,'human',mode='structured',save=True)
        state=self.s.charting.state(self.r,'human')
        for i,row in enumerate(state['charting']):
            row['population']='Adults' if i==0 else 'Trial'
            row['field_evidence']['population']={'status':'verified','sources':[{'locator':row['locator'],'quote':row['quote']}], 'reviewed_by':'human','review_note':'Explicit synthetic test of linkage, not clinical truth'}
        self.s.charting.save(self.r,'human',state['charting'],state['screening_event_hash'],state['mapping_event_hash'],state['charting_event_hash'],True)
        self.plan={'method':'tableone','unit':'study','columns':{'population':{'field':'population','type':'category'}},'parameters':{'variable_types':{'population':'categorical'}}}

    def test_raw_public_and_synthetic_statistics_are_rejected_before_project_creation(self):
        count=len(self.store.projects())
        for classification in ['public','synthetic','deidentified']:
            with self.assertRaisesRegex(ValueError,'未绑定来源'):
                run_pipeline(self.store,{'question':'test','statistics':[{'classification':classification,'rows':[{'value':0.99}]}]})
        self.assertEqual(len(self.store.projects()),count)

    def test_bound_job_executes_and_writer_checks_source_revision(self):
        payload,lineage=build(self.store,self.pid,self.r,self.plan)
        self.assertEqual(payload['rows'],[{'population':'Adults'},{'population':'Trial'}])
        self.assertEqual(len(lineage),2)
        job=self.store.enqueue(self.pid,'statistics',payload);self.store.run(job)
        _,binding=load(self.store,self.pid,job)
        self.assertEqual(binding['charting_source'],payload['_charting_binding'])
        from workbench.writer import WriterService
        from workbench.writer_autopilot import batch_capture_and_freeze_evidence
        writer=WriterService(self.store)
        package=batch_capture_and_freeze_evidence(writer,self.s,self.pid,self.r,'human')
        self.assertTrue(any(item.get('native_statistics',{}).get('charting_source') for item in package['package']['items']))
        state=self.s.charting.state(self.r,'human')
        self.s.charting.save(self.r,'human',state['charting'],state['screening_event_hash'],state['mapping_event_hash'],state['charting_event_hash'],True)
        with self.assertRaisesRegex(ValueError,'版本已失效'):load(self.store,self.pid,job)

    def test_altered_data_cannot_pass_with_real_binding(self):
        payload,_=build(self.store,self.pid,self.r,self.plan)
        payload['rows'][0]['population']='Invented value'
        with self.assertRaisesRegex(ValueError,'不一致'):verify_payload(self.store,self.pid,payload)
        from workbench.adapters import statistics
        with self.assertRaises(ValueError):statistics(self.store,self.pid,payload,'invalid')

    def test_candidate_and_duplicate_studies_cannot_be_statistical_rows(self):
        original=self.s.charting.state(self.r,'human')
        for alteration in ['candidate','duplicate']:
            state=copy.deepcopy(original)
            if alteration=='candidate':state['charting'][0]['field_evidence']['population']['status']='candidate'
            else:state['charting'][1]['study_ids']=state['charting'][0]['study_ids']
            with patch('workbench.charting.DataChartingService.state',return_value=state):
                with self.assertRaises(ValueError):build(self.store,self.pid,self.r,self.plan)

    def test_numeric_narrative_never_silently_parsed(self):
        plan=copy.deepcopy(self.plan);plan['columns']['population']['type']='number'
        with self.assertRaisesRegex(ValueError,'单一数值'):build(self.store,self.pid,self.r,plan)

    def test_parameters_cannot_inject_rows_or_aggregate_table(self):
        for key in ['rows','table','classification','_charting_binding']:
            plan=copy.deepcopy(self.plan);plan['parameters'][key]=[]
            with self.assertRaises(ValueError):check_config({'statistics_from_chart':[plan]})


    def test_standalone_statistics_cannot_enter_automatic_evidence_package(self):
        from workbench.writer import WriterService
        from workbench.writer_autopilot import batch_capture_and_freeze_evidence
        raw={'classification':'public','method':'tableone','rows':[{'x':'A'}],'variable_types':{'x':'categorical'}}
        job=self.store.enqueue(self.pid,'statistics',raw);self.store.run(job)
        with self.assertRaisesRegex(ValueError,'拒绝未绑定'):
            batch_capture_and_freeze_evidence(WriterService(self.store),self.s,self.pid,self.r,'human')


    def test_numeric_value_must_also_occur_in_quoted_source(self):
        import base64
        from workbench.fulltext import snapshot
        state=copy.deepcopy(self.s.charting.state(self.r,'human'))
        for index,row in enumerate(state['charting']):
            number=str(index+12)
            full=snapshot(self.store,self.pid,'numeric.txt',base64.b64encode(('Enrolled '+number+' participants.').encode()).decode())
            record=next(r['record'] for r in state['records'] if r['record_id']==row['record_id'])
            record['fulltext']=full;row['source_sha256']=full['text_sha256']
            row['locator']='p:1';row['quote']='Enrolled '+number+' participants.'
            row['population']=number
            row['field_evidence']['population']['sources']=[{'locator':'p:1','quote':row['quote']}]
        plan=copy.deepcopy(self.plan);plan['columns']['population']['type']='number'
        plan['parameters']['variable_types']['population']='numeric_continuous'
        with patch('workbench.charting.DataChartingService.state',return_value=state):
            payload,_=build(self.store,self.pid,self.r,plan)
            self.assertEqual(payload['rows'],[{'population':12.0},{'population':13.0}])
            state['charting'][0]['population']='120'
            with self.assertRaisesRegex(ValueError,'未出现在'):build(self.store,self.pid,self.r,plan)
