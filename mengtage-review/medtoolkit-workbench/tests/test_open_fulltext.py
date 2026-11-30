import json
import tempfile
import unittest
from unittest.mock import patch
from workbench.core import Store
from workbench.open_fulltext import acquire, parse_jats

XML=b'<article><front><article-meta><article-id pub-id-type="pmid">123</article-id><article-id pub-id-type="pmc">456</article-id><article-id pub-id-type="doi">10.1/test</article-id><title-group><article-title>Study</article-title></title-group><abstract>Abstract</abstract></article-meta></front><body><sec><title>Results</title><p>12 participants.</p><table-wrap><table><tr><td>Effect</td><td>0.2</td></tr></table></table-wrap></sec></body><back><ref-list>Reference</ref-list></back></article>'

class OpenFulltextTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.store=Store(self.tmp.name);self.pid=self.store.create('OA transport fixture')
        self.record={'title':'Study','pmid':'123','doi':'10.1/test'}
        self.meta={'resultList':{'result':[{'id':'123','source':'MED','pmcid':'PMC456','isOpenAccess':'Y'}]}}
    def test_full_body_table_and_back_preserved_without_pdf_page_claim(self):
        with patch('workbench.open_fulltext.get',side_effect=[json.dumps(self.meta).encode(),XML]):
            result=acquire(self.store,self.pid,self.record)
        text=' '.join(p['text'] for p in result['snapshot']['pages'])
        self.assertIn('12 participants.',text);self.assertIn('Effect 0.2',text);self.assertIn('Reference',text)
        self.assertEqual(result['snapshot']['extraction']['page_numbering'],'form_feed_segments_not_original_pdf_pages')
        with patch('workbench.open_fulltext.get',side_effect=AssertionError('unexpected network')):
            self.assertEqual(acquire(self.store,self.pid,self.record),result)
    def test_wrong_identity_abstract_only_and_entities_rejected(self):
        for raw in [XML.replace(b'>123<',b'>999<'),XML.replace(b'<body>',b'<unused>').replace(b'</body>',b'</unused>'),b'<!ENTITY x "unsafe">'+XML]:
            with self.assertRaises(ValueError):parse_jats(raw,'123','PMC456','10.1/test')
        with self.assertRaises(ValueError):parse_jats(XML,'123','PMC456','10.1/wrong')
    def test_missing_open_access_stays_unavailable(self):
        self.meta['resultList']['result'][0]['isOpenAccess']='N'
        with patch('workbench.open_fulltext.get',return_value=json.dumps(self.meta).encode()) as network:
            result=acquire(self.store,self.pid,self.record)
        self.assertEqual(result['status'],'unavailable');self.assertEqual(network.call_count,1)
    def test_ambiguous_metadata_does_not_download(self):
        self.meta['resultList']['result']*=2
        with patch('workbench.open_fulltext.get',return_value=json.dumps(self.meta).encode()):
            self.assertEqual(acquire(self.store,self.pid,self.record)['status'],'unavailable')
    def test_cache_tampering_fails_closed(self):
        with patch('workbench.open_fulltext.get',side_effect=[json.dumps(self.meta).encode(),XML]):
            result=acquire(self.store,self.pid,self.record)
        self.store.artifact(self.pid,result['xml_artifact']).write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'XML已变化'):acquire(self.store,self.pid,self.record)

    def test_pmcid_identity_variant(self):
        text=parse_jats(XML.replace(b'pub-id-type="pmc">456',b'pub-id-type="pmcid">PMC456'),'123','PMC456','10.1/test')
        self.assertIn('12 participants.',text)
    def test_transient_http_error_retried_but_not_permanent_errors(self):
        import io
        import urllib.error
        from workbench.open_fulltext import get
        error=urllib.error.HTTPError('https://example.invalid',500,'temporary',{},None)
        with patch('workbench.open_fulltext.urllib.request.urlopen',side_effect=[error,io.BytesIO(b'ok')]) as call, patch('workbench.open_fulltext.time.sleep'):
            self.assertEqual(get('https://example.invalid'),b'ok');self.assertEqual(call.call_count,2)
        error=urllib.error.HTTPError('https://example.invalid',404,'not found',{},None)
        with patch('workbench.open_fulltext.urllib.request.urlopen',side_effect=error) as call:
            with self.assertRaises(urllib.error.HTTPError):get('https://example.invalid')
            self.assertEqual(call.call_count,1)
