"""Adversarial tests: missing evidence must remain visible, independent of prose quality."""
import base64
import copy
import json
import os
import tempfile
import unittest
from unittest.mock import patch, MagicMock
from workbench.core import Store
from workbench.fulltext import snapshot
from workbench.charting import (DataChartingService, FIELD_PATHS, MISSING,
    _extract_general_10d_from_record, validate_charting_entry, _call_configured_llm_charter)
from workbench.writer_autopilot import _cite_for_pmids, build_sci_manuscript_sections


class IntegrityTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)
        self.project = self.store.create('Independent research question')
        self.text = 'Not randomized. No external validation. Only 12 participants.\f' + 'x' * 2200 + ' The effect was not significant.'
        self.full = snapshot(self.store, self.project, 'study.txt', base64.b64encode(self.text.encode()).decode())
        self.record = {'title': 'Unseen study', 'pmid': '41957712', 'abstract': 'Short abstract', 'fulltext': self.full}
        self.row = {'record_id': 'R1', 'study_ids': ['S1'], 'locator': 'p:1', 'quote': 'Not randomized.',
                    **_extract_general_10d_from_record(self.record), 'source_sha256': self.full['text_sha256'],
                    'field_evidence': {p: {'status': 'missing', 'sources': []} for p in FIELD_PATHS}}
        self.service = DataChartingService(MagicMock(store=self.store))
        self.state = {'records': [{'record_id':'R1','record':self.record}],
                      'mappings':[{'record_id':'R1','study_ids':['S1']}], 'screening_event_hash':'s',
                      'mapping_event_hash':'m', 'charting_event_hash':''}

    def test_missing_citation_never_substituted(self):
        with self.assertRaises(ValueError):
            _cite_for_pmids({'111': 'R1'}, ['222'], ['R1'])
        self.assertEqual(_cite_for_pmids({'111':'R1'}, ['111']), '[E:R1]')

    def test_field_source_is_required_and_checked(self):
        self.row['population'] = '12名受试者'
        self.row['field_evidence']['population'] = {'status':'candidate', 'sources':[]}
        with self.assertRaises(ValueError):
            validate_charting_entry(self.row, self.record)
        self.row['field_evidence']['population']['sources'] = [{'locator':'p:1','quote':'Only 144 participants.'}]
        with self.assertRaises(ValueError):
            validate_charting_entry(self.row, self.record)
        self.row['field_evidence']['population']['sources'][0]['quote'] = 'Only 12 participants.'
        validate_charting_entry(self.row, self.record)
        self.row['field_evidence']['population']['status'] = 'verified'
        with self.assertRaises(ValueError):
            validate_charting_entry(self.row, self.record)

    def test_source_revision_invalidates_chart(self):
        changed = copy.deepcopy(self.record)
        changed['fulltext'] = snapshot(self.store, self.project, 'changed.txt', base64.b64encode(b'Only 20 participants.').decode())
        with self.assertRaisesRegex(ValueError, '版本'):
            validate_charting_entry(self.row, changed)

    def test_legacy_charts_require_revalidation(self):
        del self.row['field_evidence']
        with self.assertRaisesRegex(ValueError, '旧版本'):
            validate_charting_entry(self.row, self.record)

    def test_fulltext_payload_not_abstract_and_candidates_not_verified(self):
        result = [{'record_id':'R1','fields':{'population':{'value':'12名受试者',
                   'sources':[{'locator':'p:1','quote':'Only 12 participants.'}]}}}]
        with patch.object(self.service, 'state', return_value=self.state), patch('workbench.charting._call_configured_llm_charter', return_value=result) as call:
            out = self.service.extract('review', 'actor', mode='llm')
        sent = call.call_args.args[0][0]
        self.assertEqual(sent['pages'], self.full['pages'])
        self.assertIn('not significant', sent['pages'][1]['text'])
        row = out['charting'][0]
        self.assertEqual(row['field_evidence']['population']['status'], 'candidate')
        self.assertEqual(row['effect_size_and_mcid'], MISSING)

    def test_failure_never_falls_back_to_answers(self):
        for mode in ('auto', 'llm'):
            with patch.object(self.service, 'state', return_value=self.state), patch('workbench.charting._call_configured_llm_charter', side_effect=ValueError('unavailable')):
                with self.assertRaises(ValueError):
                    self.service.extract('review', 'actor', mode=mode)
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ValueError):
                _call_configured_llm_charter([])

    def test_wrong_record_and_fabricated_source_rejected(self):
        for response in ([{'record_id':'OTHER', 'fields':{}}],
                         [{'record_id':'R1','fields':{'population':{'value':'144例','sources':[{'locator':'p:1','quote':'144 patients'}]}}}]):
            with patch.object(self.service,'state',return_value=self.state), patch('workbench.charting._call_configured_llm_charter',return_value=response):
                with self.assertRaises(ValueError):
                    self.service.extract('review','actor',mode='llm')

    def test_draft_never_claims_known_study_results_or_author_declarations(self):
        items = [{'id':'R1', 'bibliographic':{'pmid':'41957712'}, 'classification':'public'}]
        draft = build_sci_manuscript_sections(self.store,self.project,{'items':items})
        text = json.dumps(draft, ensure_ascii=False)
        self.assertEqual(draft['status'],'needs_review')
        for unsupported in ('0.82', '144', '无利益冲突', '伦理豁免', '完成双人'):
            self.assertNotIn(unsupported,text)
        self.assertIn('[待补证据]',text)
        items[0]['classification'] = 'synthetic'
        with self.assertRaises(ValueError):
            build_sci_manuscript_sections(self.store,self.project,{'items':items})

    def test_oversized_fulltext_reaches_tail_without_truncation(self):
        self.record['fulltext'] = snapshot(self.store,self.project,'large.txt',base64.b64encode(('x'*100001+' END EVIDENCE').encode()).decode())
        calls=[]
        def answer(payload):
            calls.extend(payload)
            return [{'record_id':'R1','fields':{}}]
        with patch.object(self.service,'state',return_value=self.state), patch('workbench.charting._call_configured_llm_charter',side_effect=answer):
            self.service.extract('review','actor',mode='llm')
        self.assertGreater(len(calls),1)
        self.assertTrue(calls[-1]['pages'][-1]['text'].endswith('END EVIDENCE'))

    def test_chunk_conflict_stays_missing_and_preserves_sources(self):
        self.record['fulltext']=snapshot(self.store,self.project,'large.txt',base64.b64encode(('A'*25000+'B'*25000).encode()).decode())
        def answer(payload):
            p=payload[0];page=p['pages'][0]
            return [{'record_id':'R1','fields':{'population':{'value':str(p['chunk_index']),
                'sources':[{'locator':'p:1','quote':page['text'][:20]}]}}}]
        with patch.object(self.service,'state',return_value=self.state), patch('workbench.charting._call_configured_llm_charter',side_effect=answer):
            out=self.service.extract('review','actor',mode='llm')
        row=out['charting'][0];meta=row['field_evidence']['population']
        self.assertEqual(row['population'],MISSING)
        self.assertEqual(meta['status'],'conflict')
        self.assertGreater(len(meta['alternatives']),1)
        validate_charting_entry(row,self.record)
        meta['alternatives'][1]['sources'][0]['quote']='fabricated evidence'
        with self.assertRaises(ValueError):validate_charting_entry(row,self.record)

    def test_chunk_failure_never_saves_partial_chart(self):
        self.record['fulltext']=snapshot(self.store,self.project,'large.txt',base64.b64encode(('A'*50000).encode()).decode())
        def answer(payload):
            if payload[0]['chunk_index']==2:raise ValueError('provider failed')
            return [{'record_id':'R1','fields':{}}]
        with patch.object(self.service,'state',return_value=self.state), patch.object(self.service,'save') as save, patch('workbench.charting._call_configured_llm_charter',side_effect=answer):
            with self.assertRaises(ValueError):self.service.extract('review','actor',mode='llm',save=True)
            save.assert_not_called()
