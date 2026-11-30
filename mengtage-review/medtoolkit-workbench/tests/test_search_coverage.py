import json
import tempfile
import unittest
from unittest.mock import patch
from workbench.adapters import search
from workbench.core import Store
from workbench.search_coverage import audit_result, reported_total, missing_count
from workbench.sources import SourceService


class CoverageTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.store=Store(self.tmp.name);self.pid=self.store.create('retrieval integrity')

    def run_search(self,db,pages,**args):
        with patch('workbench.adapters.get',side_effect=[json.dumps(p).encode() for p in pages]),patch('time.sleep'):
            result=search(self.store,self.pid,{'database':db,'query':'fixture','fetch_all':True,'page_size':1,**args},'test')
        return json.loads(self.store.artifact(self.pid,result['artifact']).read_text())

    def test_missing_counts_never_become_complete_empty_search(self):
        for db,response in [('europe_pmc',{}),('openalex',{'meta':{}}),('crossref',{'message':{}}),('clinicaltrials',{'studies':[]}),('pubmed',{'esearchresult':{'idlist':[]}})]:
            with self.subTest(db=db),self.assertRaisesRegex(ValueError,'总命中数'):
                self.run_search(db,[response])
        for value in [None,True,-1,1.5,'2.0']:
            with self.assertRaises(ValueError):reported_total(value)

    def test_repeated_rows_cannot_fill_total(self):
        page={'hitCount':2,'nextCursorMark':'second','resultList':{'result':[{'title':'A','pmid':'1'}]}}
        result=self.run_search('europe_pmc',[page,{**page,'nextCursorMark':'third'}])
        self.assertEqual(result['retrieved'],2);self.assertFalse(result['complete'])
        self.assertEqual(result['coverage']['repeated_rows'],1)
        self.assertIsNone(missing_count(result))

    def test_changing_total_cannot_claim_complete(self):
        first={'hitCount':2,'nextCursorMark':'second','resultList':{'result':[{'title':'A','pmid':'1'}]}}
        second={'hitCount':3,'resultList':{'result':[{'title':'B','pmid':'2'}]}}
        result=self.run_search('europe_pmc',[first,second]);self.assertFalse(result['complete'])
        self.assertIn('total_changed_during_pagination',result['coverage']['issues'])

    def test_cyclic_cursor_terminates_even_with_unusable_records(self):
        pages=[{'hitCount':5,'nextCursorMark':cursor,'resultList':{'result':[{'title':''}]}} for cursor in ['a','b','a']]
        result=self.run_search('europe_pmc',pages);self.assertFalse(result['complete']);self.assertEqual(result['pages_fetched'],3)

    def test_zero_hits_is_valid_only_when_reported(self):
        result=self.run_search('clinicaltrials',[{'totalCount':0,'studies':[]}]);self.assertTrue(result['complete'])

    def test_identifier_normalization_and_no_silent_dedup(self):
        result=audit_result({'total_hits':2,'records':[{'title':'A','doi':'https://doi.org/10.1/AbC'},{'title':'B','doi':'10.1/abc'}]})
        self.assertFalse(result['complete']);self.assertEqual(len(result['records']),2)

    def test_pubmed_wrong_fetched_identity_is_incomplete(self):
        xml=b'<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>999</PMID><Article><ArticleTitle>Wrong record</ArticleTitle></Article></MedlineCitation></PubmedArticle></PubmedArticleSet>'
        with patch('workbench.adapters.get',side_effect=[b'{"esearchresult":{"count":"1","idlist":["123"]}}',xml]),patch('time.sleep'):
            result=search(self.store,self.pid,{'query':'fixture','limit':1},'wrong')
        data=json.loads(self.store.artifact(self.pid,result['artifact']).read_text())
        self.assertFalse(result['complete']);self.assertIn('fetched_ids_differ_from_requested',data['coverage']['issues'])
        self.assertTrue(self.store.artifact(self.pid,'wrong-esearch-0.json').exists())

    def test_capture_preserves_incomplete_status_and_original_digest(self):
        from workbench.fulltext import json_hash
        job=self.store.enqueue(self.pid,'search',{'query':'fixture','limit':1})
        raw={'database':'Crossref','query':'fixture','total_hits':1,'retrieved':1,'complete':False,'records':[{'title':'A'}]}
        def adapter(store,pid,payload,jid):
            return {'artifact':store.save(pid,jid+'-search.json',raw)}
        with patch('workbench.adapters.search',side_effect=adapter):out=self.store.run(job)
        service=SourceService(self.store);saved=service.capture(self.pid,out['artifact'],True)
        data,_=service.load(self.pid,saved['id'])
        self.assertFalse(data['complete']);self.assertEqual(data['original_sha256'],json_hash(raw))
        self.assertEqual(data['origin'],'native_search')

        from workbench.sources import collection_accounting
        collection=service.create(self.pid,'test collection',[saved['id']],None,'test',True)
        combined,_=service.load(self.pid,collection['id'],True)
        self.assertFalse(collection_accounting(self.store,self.pid,combined)['search_complete'])
        self.store.artifact(self.pid,out['artifact']).write_text('{}')
        with self.assertRaisesRegex(ValueError,'原生检索来源已变化'):
            collection_accounting(self.store,self.pid,combined)
