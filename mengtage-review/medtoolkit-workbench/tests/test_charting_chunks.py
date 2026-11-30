import base64
import json
import tempfile
import unittest
from unittest.mock import patch
from workbench.core import Store
from workbench.fulltext import snapshot
from workbench.charting_chunks import split_pages, extract


class ChunkTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.store=Store(self.tmp.name);self.project=self.store.create('chunk tests')
        self.record={'title':'Study','fulltext':snapshot(self.store,self.project,'study.txt',base64.b64encode(('A'*24000+' B'*14000+' TAIL').encode()).decode())}

    def answer(self,payload):
        page=payload[0]['pages'][0]
        return [{'record_id':'R','fields':{'population':{'value':str(payload[0]['chunk_index']), 'sources':[{'locator':'p:'+str(page['page']),'quote':page['text'][:20]}]}}}]

    def test_lossless_offsets(self):
        original=''.join(str(i%10) for i in range(115))
        chunks=split_pages([{'page':7,'text':original}],limit=30,overlap=5)
        covered=set()
        for chunk in chunks:
            for p in chunk:
                self.assertEqual(p['text'],original[p['char_start']:p['char_end']])
                self.assertEqual(p['page'],7)
                covered.update(range(p['char_start'],p['char_end']))
        self.assertEqual(covered,set(range(len(original))))

    def test_conflicts_preserve_each_source_and_chunk(self):
        variants,manifest=extract(self.record,'R',['population'],self.answer)
        self.assertEqual(len(variants['population']),len(manifest['chunks']))
        self.assertGreater(len(variants['population']),1)
        self.assertTrue(all(v['sources'] and v['chunk_ids'] for v in variants['population']))

    def test_identical_values_merge_sources(self):
        def answer(payload):
            result=self.answer(payload);result[0]['fields']['population']['value']='same'
            return result
        variants,manifest=extract(self.record,'R',['population'],answer)
        self.assertEqual(len(variants['population']),1)
        self.assertEqual(len(variants['population'][0]['chunk_ids']),len(manifest['chunks']))

    def test_unseen_tail_cannot_support_first_chunk(self):
        with self.assertRaisesRegex(ValueError,'分段'):
            extract(self.record,'R',['population'],lambda _: [{'record_id':'R','fields':{'population':{'value':'tail','sources':[{'locator':'p:1','quote':'TAIL'}]}}}])

    def test_failure_resume_reuses_only_validated_chunks(self):
        calls=[]
        def failing(payload):
            index=payload[0]['chunk_index'];calls.append(index)
            if index==2: raise ValueError('provider failed')
            return self.answer(payload)
        with self.assertRaisesRegex(ValueError,'provider failed'):
            extract(self.record,'R',['population'],failing,self.store,self.project)
        self.assertEqual(calls,[1,2]);calls.clear()
        def recovery(payload):
            calls.append(payload[0]['chunk_index']);return self.answer(payload)
        variants,manifest=extract(self.record,'R',['population'],recovery,self.store,self.project)
        self.assertNotIn(1,calls);self.assertTrue(manifest['complete'])
        self.assertEqual(len(variants['population']),len(manifest['chunks']))
        with patch('workbench.charting_chunks.model_identity',return_value='different-model'):
            calls.clear();extract(self.record,'R',['population'],recovery,self.store,self.project)
            self.assertIn(1,calls)

    def test_tampered_cache_rejected(self):
        _,manifest=extract(self.record,'R',['population'],self.answer,self.store,self.project)
        path=self.store.artifact(self.project,'chart-chunk-'+manifest['chunks'][0]['chunk_id']+'.json')
        cache=json.loads(path.read_text());cache['output'][0]['fields']['population']['value']='tampered';path.write_text(json.dumps(cache))
        with self.assertRaisesRegex(ValueError,'缓存校验'):
            extract(self.record,'R',['population'],self.answer,self.store,self.project)
