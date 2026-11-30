"""Evidence packaging and explicitly pending research drafts; no canned clinical claims."""
import json
import re
from .screening_autopilot import _find_verbatim_quote
from .charting import FIELD_PATHS, field_value, validate_charting_entry


def batch_capture_and_freeze_evidence(writer_service, screening_service, project, review, actor, label='综述与统计综合证据包', classification='public', include_statistics=True, confirmed=True):
    """Batch-capture all adjudicated full-text Hunter reports and completed MedStat jobs into a frozen evidence package."""
    if confirmed is not True:
        raise ValueError('请确认批量捕获并冻结证据包')
    if classification not in ('public', 'synthetic'):
        raise ValueError('资料类型仅支持public或synthetic')
    from . import writer_hunter
    cand = writer_hunter.candidates(screening_service, project, review, actor)
    items = []
    captured_docs = []
    for idx, row in enumerate(cand['records'], 1):
        rid = row['record_id']
        doc = writer_hunter.capture(
            screening_service,
            project=project,
            review=review,
            record_id=rid,
            screening_event_hash=cand['screening_event_hash'],
            mapping_event_hash=cand['mapping_event_hash'],
            classification=classification,
            confirmed=True,
            actor=actor,
        )
        captured_docs.append(doc['id'])
        locator, quote = _find_verbatim_quote({'fulltext': doc['snapshot'], 'title': row['title']})
        eid = f'R{idx:02d}'
        items.append({
            'id': eid,
            'document_id': doc['id'],
            'locator': locator,
            'excerpt': quote,
            'support_note': f"纳入报告 {row['report_id']}（研究 {', '.join(row['study_ids'])}）：{row['title'][:120]}",
            'verified_by': actor,
            'report_id': row['report_id'],
            'study_ids': row['study_ids'],
        })
    if include_statistics:
        stat_jobs = [j for j in writer_service.store.jobs(project) if j['kind'] == 'statistics' and j['state'] == 'completed']
        for s_idx, job in enumerate(stat_jobs, 1):
            from .writer_statistics import load as load_statistics
            _, binding = load_statistics(writer_service.store,project,job['id'])
            if (binding.get('charting_source') or {}).get('review') != review:
                raise ValueError('自动证据包拒绝未绑定当前筛选批次的统计结果；计算成功不等于来源已核验')
            try:
                sdoc = writer_service.capture_statistics(project, job['id'], True)
            except Exception as exc:
                raise ValueError('统计证据捕获失败，未跳过该任务') from exc
            captured_docs.append(sdoc['id'])
            page_text = sdoc['snapshot']['pages'][0]['text']
            lines = [ln.strip() for ln in page_text.splitlines() if '"method"' in ln or '"requested_method"' in ln]
            excerpt = lines[0] if lines else page_text.splitlines()[0].strip()
            method_name = sdoc.get('native_statistics', {}).get('method', 'statistics')
            items.append({
                'id': f'S{s_idx}',
                'document_id': sdoc['id'],
                'locator': 'p:1',
                'excerpt': excerpt,
                'support_note': f'定量统计分析结果（{method_name}，任务 {job["id"][:8]}）',
                'verified_by': actor,
                'report_id': '',
                'study_ids': [],
            })
    if not items:
        raise ValueError('无可捕获的已纳入报告或统计结果')
    package = writer_service.evidence(project, label, items, parent_id=None)
    return {
        'evidence_id': package['id'],
        'item_count': len(package['items']),
        'captured_documents': len(captured_docs),
        'package': package,
    }


def _humanize_trial_reg(sids, full_text=''):
    for s in (sids or []):
        m = re.search(r'(nct\d+|chictr[a-z0-9-]+|isrctn\d+|kct\d+)', str(s), re.I)
        if m:
            return m.group(1).upper()
    m_ft = re.search(r'\b(NCT\d{6,10}|ChiCTR[A-Za-z0-9-]{5,18}|KCT\d{6,10}|ISRCTN\d{6,10})\b', full_text, re.I)
    if m_ft:
        return m_ft.group(1).upper()
    return ''


def _cite_for_pmids(pmid_to_eid, pmids, fallback_eids=None):
    missing = [str(p) for p in pmids if str(p) not in pmid_to_eid]
    if missing:
        raise ValueError('论断指定的文献未纳入：' + ', '.join(missing))
    return ''.join(f'[E:{pmid_to_eid[str(p)]}]' for p in dict.fromkeys(pmids))


def build_sci_manuscript_sections(store, project, package, prisma_report=None, guideline='PRISMA-ScR', custom_title=None, charting_rows=None):
    """Create an explicitly unverified research draft, never a canned clinical paper.

    Automatic semantic synthesis is not yet validated. Preserve evidence gaps and
    require author review rather than claim publication readiness.
    """
    question = store.project(project)['question']
    items = package['items']
    if not items:
        raise ValueError('证据包为空')
    if any(e.get('classification') == 'synthetic' for e in items):
        raise ValueError('合成数据不能进入真实研究自动成稿；请使用独立的测试项目')
    if any(e.get('native_statistics') and not e['native_statistics'].get('charting_source') for e in items):
        raise ValueError('自动成稿拒绝未绑定提取来源的统计结果')
    rows = {r['record_id']: r for r in (charting_rows or [])}
    paragraphs = ['[待补证据] 当前为证据核验草稿，尚未完成学术综合及作者复核。']
    for item in items:
        rid = (item.get('native_hunter') or {}).get('record_id')
        row = rows.get(rid)
        tag = '[E:' + item['id'] + ']'
        if row is None:
            paragraphs.append('待核验资料 ' + tag + '：[待补数据提取]')
            continue
        from .writer import WriterService
        doc = WriterService(store).load(project, item['document_id'], 'document')
        validate_charting_entry(row, {'fulltext': doc['snapshot']})
        facts = []
        for path in FIELD_PATHS:
            meta = row['field_evidence'][path]
            if meta['status'] == 'verified':
                facts.append(field_value(row, path) + ' ' + tag)
        paragraphs.append('\n\n'.join(facts) if facts else '待核验资料 ' + tag + '：[待补数据提取]')
    return {'title': (custom_title or question) + '（待核验草稿）', 'guideline': guideline,
            'status': 'needs_review', 'sections': [
                {'title': '研究问题', 'body': question},
                {'title': '证据核验草稿', 'body': '\n\n'.join(paragraphs)},
                {'title': '研究执行记录', 'body': '[待补证据] 检索覆盖、实际筛选方式、统计分析与作者声明须按本次执行记录核验。'}]}
