import json
import unittest
from unittest.mock import patch
from workbench.screening_autopilot import generate_screening_decisions

class ScreeningEvidenceContract(unittest.TestCase):
    def test_explicit_llm_does_not_fall_back_without_configuration(self):
        with patch.dict('os.environ', {}, clear=True), self.assertRaises(ValueError):
            generate_screening_decisions({'protocol':{},'records':[]}, mode='llm')

    def test_batches_preserve_every_record_and_call(self):
        from workbench.screening_autopilot import _call_batched_llm_screener
        records=[{'record_id':str(i),'record':{'abstract':'x'*6000}} for i in range(40)]
        seen=[]
        def call(ballot):
            seen.extend(ballot['records'])
            return ([{'record_id':r['record_id']} for r in ballot['records']],
                    {'model':'fixture','parameters':{},'prompt':'full prompt','raw_response':'full response','run_id':str(len(seen))})
        with patch('workbench.screening_autopilot._call_configured_llm_screener',side_effect=call):
            decisions,provenance=_call_batched_llm_screener({'records':records,'protocol':{}})
        self.assertEqual(seen,records)
        self.assertEqual(len(decisions),40)
        self.assertGreater(provenance['parameters']['batches'],1)
        self.assertEqual(len(json.loads(provenance['prompt'])),provenance['parameters']['batches'])

    def test_fulltext_tail_and_actual_quote_are_preserved(self):
        text='x'*1300+' Relevant evidence at the end.'
        ballot={'protocol':{'stage':'full_text','question':'q','inclusion':'i','exclusion':'e'},
            'records':[{'record_id':'r','record':{'title':'t','abstract':'a'*1500,
            'fulltext':{'pages':[{'page':1,'text':text}]}}}]}
        decision={'record_id':'r','decision':'include','reason':'supported','locator':'p:1','quote':'Relevant evidence at the end.'}
        from contextlib import contextmanager
        @contextmanager
        def respond(req, **kwargs):
            body=json.loads(req.data)
            self.assertIn(text, body['messages'][0]['content'])
            self.assertIn('a'*1500, body['messages'][0]['content'])
            class Response:
                def read(self, size=-1):
                    return json.dumps({'choices':[{'message':{'content':json.dumps({'decisions':[decision]})}}]}).encode()
            yield Response()
        with patch.dict('os.environ',{'LLM_API_KEY':'test-only'}, clear=True), patch('urllib.request.urlopen',respond):
            rows,_=generate_screening_decisions(ballot,mode='llm')
            self.assertEqual(rows[0]['quote'],decision['quote'])
            decision['quote']='invented evidence'
            with self.assertRaises(ValueError):generate_screening_decisions(ballot,mode='llm')

class SourceCapacityContract(unittest.TestCase):
    def test_native_search_capacity_can_be_registered(self):
        from workbench.sources import records_valid
        records_valid([{'title':f'Public record {i}'} for i in range(5000)])
        with self.assertRaises(ValueError):records_valid([{'title':'x'}]*5001)
        with self.assertRaises(ValueError):records_valid([{'title':'x','abstract':'x'*100001}])

    def test_multidatabase_collection_deduplicates_above_old_limit(self):
        from workbench.deduplication import deduplicate
        records=[{'title':f'Unique public record {i}','pmid':str(i+1)} for i in range(1001)]
        result=deduplicate(records+[records[0]])
        self.assertEqual(result['input_count'],1002)
        self.assertEqual(result['unique_count'],1001)
        self.assertEqual(result['duplicates_removed'],1)
        with self.assertRaises(ValueError):deduplicate([{}]*10001)


class PreparationRetryContract(unittest.TestCase):
    def test_failed_search_retry_keeps_history_and_reuses_success(self):
        import tempfile
        from workbench.core import Store
        from workbench.pipeline import _run_preparation_job
        with tempfile.TemporaryDirectory() as tmp:
            store=Store(tmp);pid=store.create('test-only retry fixture')
            payload={'query':'fixture','database':'pubmed','limit':1}
            with patch('workbench.adapters.search',side_effect=RuntimeError('fixture')):
                with self.assertRaises(RuntimeError):_run_preparation_job(store,pid,'search',payload)
            with patch('workbench.adapters.search',return_value={'artifact':'fixture.json'}) as adapter:
                self.assertEqual(_run_preparation_job(store,pid,'search',payload)['artifact'],'fixture.json')
                self.assertEqual(_run_preparation_job(store,pid,'search',payload)['artifact'],'fixture.json')
                self.assertEqual(adapter.call_count,1)
            self.assertEqual([j['state'] for j in store.jobs(pid)],['failed','completed'])

class EuropePaginationContract(unittest.TestCase):
    def test_duplicate_native_row_does_not_displace_last_hit(self):
        import tempfile
        from workbench.core import Store
        def article(i):return {'id':str(i),'source':'MED','pmid':str(i),'title':f'Fixture {i}'}
        pages=[{'hitCount':3,'nextCursorMark':'next','resultList':{'result':[article(1),article(2)]}},
               {'hitCount':3,'resultList':{'result':[article(2),article(3)]}}]
        with tempfile.TemporaryDirectory() as tmp:
            store=Store(tmp);pid=store.create('Test-only paginated fixture')
            jid=store.enqueue(pid,'search',{'database':'europe_pmc','query':'fixture','limit':3,'fetch_all':True,'page_size':2})
            with patch('workbench.adapters.get',side_effect=[json.dumps(p).encode() for p in pages]):
                result=store.run(jid)
            data=json.loads(store.artifact(pid,result['artifact']).read_text())
            self.assertTrue(data['complete'])
            self.assertEqual([r['pmid'] for r in data['records']],['1','2','3'])
            self.assertEqual(data['repeated_source_rows'],1)
