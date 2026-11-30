"""Research pipeline with explicit evidence and human-review checkpoints.

The runner never invents human decisions, full texts, or author approvals.
Pending stages return their IDs for continuation through the existing review APIs.
"""
import base64
import json
from pathlib import Path
from .core import Store
from .sources import SourceService
from .dedup_jobs import digest
from .screening_http import ScreeningService
from .screening_autopilot import generate_screening_decisions, batch_register_fulltext, suggest_study_mappings
from .writer import WriterService
from .writer_autopilot import batch_capture_and_freeze_evidence


def _run_preparation_job(store, project, kind, payload):
    """Retry failed read-only acquisition/local dedup jobs without changing history."""
    if kind not in ('search', 'deduplicate'):
        raise ValueError('准备阶段只允许检索与去重任务')
    jid = store.enqueue(project, kind, payload)
    job = next(j for j in store.jobs(project) if j['id'] == jid)
    if job['state'] == 'failed':
        jid = store.retry(jid, confirmed=True)
        job = next(j for j in store.jobs(project) if j['id'] == jid)
    if store.runnable(jid):
        return store.run(jid)
    if job['state'] == 'completed' and job['result']:
        return json.loads(job['result'])
    raise ValueError('准备任务尚未完成或重试失败；请检查任务状态后继续')


def _start_pipeline(store, config, output_dir=None):
    """Execute a complete end-to-end research pipeline run inside MedToolkit."""
    if not isinstance(config, dict):
        raise ValueError('Pipeline配置必须是JSON对象')
    question = (config.get('question') or '').strip()
    if not question:
        raise ValueError('Pipeline配置必须提供研究问题 (question)')

    project = config.get('project_id')
    if project:
        store.project(project)
    else:
        project = store.create(question)

    sources_svc = SourceService(store)
    screening_svc = ScreeningService(store)
    writer_svc = WriterService(store)

    # 1. Acquire bibliographic sources
    source_ids = []
    for s_cfg in config.get('searches', []):
        query = s_cfg.get('query', '').strip()
        db = s_cfg.get('database', 'pubmed')
        limit = int(s_cfg.get('limit', 50))
        s_payload = {'query': query, 'limit': limit, 'database': db}
        if 'fetch_all' in s_cfg:
            s_payload['fetch_all'] = bool(s_cfg['fetch_all'])
        if 'page_size' in s_cfg:
            s_payload['page_size'] = int(s_cfg['page_size'])
        res = _run_preparation_job(store, project, 'search', s_payload)
        cap = sources_svc.capture(project, res['artifact'], True)
        source_ids.append(cap['id'])

    for imp in config.get('imports', []):
        meta = imp['metadata']
        if 'file_path' in imp:
            p = Path(imp['file_path'])
            cap = sources_svc.import_file(project, meta, p.name, p.read_text(encoding='utf-8'), True)
        elif 'filename' in imp and 'content' in imp:
            cap = sources_svc.import_file(project, meta, imp['filename'], imp['content'], True)
        elif 'records' in imp:
            cap = sources_svc.import_records(project, meta, imp['records'], True)
        else:
            raise ValueError('导入项须提供records、filename+content或file_path')
        source_ids.append(cap['id'])

    if not source_ids:
        raise ValueError('Pipeline至少需要1项检索 (searches) 或书目导入 (imports)')

    # 2. Freeze source collection & run deterministic deduplication
    col_label = config.get('collection_label', '多库联合检索冻结集合 v1')
    col_reason = config.get('collection_reason', '合并本轮全部检索与导入来源快照后统一去重')
    collection = sources_svc.create(project, col_label, source_ids, None, col_reason, True)
    col_data = json.loads(store.artifact(project, collection['artifact']).read_text())

    dedup_res = _run_preparation_job(store, project, 'deduplicate', {'source_artifact': collection['artifact'], 'source_sha256': digest(col_data)})
    dedup_artifact = dedup_res['artifact']
    dedup_data = json.loads(store.artifact(project, dedup_artifact).read_text())

    if dedup_data.get('pending_review_count', 0):
        return {'status': 'needs_dedup_review', 'project_id': project, 'dedup_artifact': dedup_artifact, 'collection_id': collection['id']}

    # 3. Provision reviewer identities
    human_actor = config.get('human_reviewer', 'researcher-owner')
    model_actor = config.get('llm_reviewer', 'medtoolkit-screener')
    adjudicator = config.get('adjudicator', human_actor)
    existing_actors = {p['actor'] for p in screening_svc.access.list() if p['active']}
    for actor, role in [(human_actor, 'human'), (model_actor, 'model'), (adjudicator, 'human')]:
        if actor not in existing_actors:
            screening_svc.access.issue(actor, role)
            existing_actors.add(actor)

    inclusion = config.get('inclusion', 'Original clinical studies addressing the research question with quantitative outcomes')
    exclusion = config.get('exclusion', 'Animal/in vitro studies, narrative reviews, study protocols without results, editorials, or unrelated conditions')
    screening_mode = config.get('screening_mode', 'auto')

    # 4. Title/Abstract Screening Stage
    ta_protocol = {
        'question': question,
        'stage': 'title_abstract',
        'inclusion': inclusion,
        'exclusion': exclusion,
        'human_reviewer': human_actor,
        'llm_reviewer': model_actor,
        'adjudicator': adjudicator,
    }
    ta_review = screening_svc.prepare(project, dedup_artifact, ta_protocol)['review']
    return {'status': 'needs_title_abstract_review', 'project_id': project,
            'ta_review_id': ta_review, 'dedup_artifact': dedup_artifact, 'collection_id': collection['id']}


def _finish_pipeline(store, config, output_dir, project, collection, dedup_artifact,
                     ta_review, ft_review, charting_res, prisma_prev, prisma_exp, adjudicator, checkpoint=None, on_checkpoint=None):
    checkpoint = checkpoint if checkpoint is not None else {}
    persist = on_checkpoint or (lambda: None)
    sources_svc = SourceService(store)
    screening_svc = ScreeningService(store)
    writer_svc = WriterService(store)
    question = store.project(project)['question']
    from .chart_statistics import check_config, build
    check_config(config)
    # 7. Statistical rows are rebuilt from current verified evidence.
    stat_jobs = []
    for plan in config.get('statistics_from_chart', []):
        p, lineage = build(store,project,ft_review,plan)
        s_jid = store.enqueue(project, 'statistics', p)
        if store.runnable(s_jid):
            s_res = store.run(s_jid)
        else:
            s_res = json.loads(next(j for j in store.jobs(project) if j['id'] == s_jid)['result'])
        stat_jobs.append({'job_id': s_jid, 'method': p.get('method'), 'artifact': s_res['artifact'], 'source_binding':p['_charting_binding'], 'lineage':lineage})

    # 8. PaperWriter Batch Evidence Packaging, SCI Auto-Drafting, Author Approval & Export
    doc_cls = config.get('classification', 'public')
    if doc_cls not in ('public', 'synthetic'):
        doc_cls = 'public'
    if 'package' not in checkpoint:
        pkg_res = batch_capture_and_freeze_evidence(
            writer_svc,
            screening_svc,
            project=project,
            review=ft_review,
            actor=adjudicator,
            label=config.get('evidence_label', '全流程自动冻结证据包'),
            classification=doc_cls,
            include_statistics=not config.get('synthesize', False),
            confirmed=True,
        )
        checkpoint['package'] = pkg_res
        persist()
    pkg_res = checkpoint['package']
    writer_svc.verify_package(project, pkg_res['evidence_id'])
    evidence_id = pkg_res['evidence_id']
    guideline = config.get('guideline', 'PRISMA-ScR')
    if 'draft' not in checkpoint:
        if config.get('synthesize', False):
            draft_out = writer_svc.synthesize(project,evidence_id,ft_review,title=config.get('title',''),save_manuscript=True)
        else:
            draft_out = writer_svc.auto_draft(project=project,evidence_id=evidence_id,guideline=guideline,
                title=config.get('title',''),review=ft_review,save_manuscript=True)
        checkpoint['draft'] = draft_out
        persist()
    draft_out = checkpoint['draft']
    if draft_out['status'] == 'rejected':
        return {**draft_out, 'status':'synthesis_rejected', 'project_id':project, 'evidence_id':evidence_id}
    manuscript = draft_out['manuscript']
    # Approval is an explicit author action through WriterService.review, never a pipeline side effect.
    md_export = writer_svc.export(project, manuscript['id'])
    word_export = writer_svc.export_word(project, manuscript['id'])

    written_files = {}
    if output_dir:
        out_path = Path(output_dir).resolve()
        out_path.mkdir(parents=True, exist_ok=True)
        (out_path / 'manuscript.md').write_text(md_export['academic_markdown'], encoding='utf-8')
        (out_path / 'manuscript-with-audit.md').write_text(md_export['markdown'], encoding='utf-8')
        (out_path / 'technical-supplement.md').write_text(md_export['technical_supplement_markdown'], encoding='utf-8')
        (out_path / 'manuscript.docx').write_bytes(base64.b64decode(word_export['academic_content_base64']))
        (out_path / 'manuscript-with-audit.docx').write_bytes(base64.b64decode(word_export['content_base64']))
        (out_path / 'technical-supplement.docx').write_bytes(base64.b64decode(word_export['technical_supplement_content_base64']))
        (out_path / 'manuscript-audit.json').write_text(json.dumps(md_export, ensure_ascii=False, indent=2), encoding='utf-8')
        (out_path / 'charting-10d.json').write_text(json.dumps(charting_res['charting'], ensure_ascii=False, indent=2), encoding='utf-8')
        for f in prisma_exp['files']:
            (out_path / f['filename']).write_text(f['content'], encoding='utf-8')
        written_files = {
            'manuscript_md': str(out_path / 'manuscript.md'),
            'manuscript_docx': str(out_path / 'manuscript.docx'),
            'technical_supplement_md': str(out_path / 'technical-supplement.md'),
            'technical_supplement_docx': str(out_path / 'technical-supplement.docx'),
            'charting_json': str(out_path / 'charting-10d.json'),
            'manuscript_with_audit_md': str(out_path / 'manuscript-with-audit.md'),
            'manuscript_with_audit_docx': str(out_path / 'manuscript-with-audit.docx'),
            'prisma_svg': str(out_path / 'prisma-flow.svg'),
            'prisma_csv': str(out_path / 'prisma-counts.csv'),
            'prisma_json': str(out_path / 'prisma-audit.json'),
        }

    return {
        'status': 'needs_author_review',
        'project_id': project,
        'question': question,
        'collection_id': collection['id'],
        'dedup_artifact': dedup_artifact,
        'ta_review_id': ta_review,
        'ft_review_id': ft_review,
        'charting_count': charting_res['charted_count'],
        'charting_event_hash': charting_res['event_hash'],
        'prisma_counts': prisma_prev['report']['counts'],
        'prisma_status': prisma_prev['report']['status'],
        'statistics_jobs': stat_jobs,
        'evidence_id': evidence_id,
        'evidence_item_count': pkg_res['item_count'],
        'manuscript_id': manuscript['manuscript_id'],
        'manuscript_version': manuscript['id'],
        'manuscript_title': manuscript['title'],
        'checks': manuscript['checks'],
        'vancouver_reference_count': len(md_export.get('vancouver_references', [])),
        'word_filename': word_export['filename'],
        'technical_supplement_filename': word_export['technical_supplement_filename'],
        'word_sha256': word_export['file_sha256'],
        'output_files': written_files,
    }


def run_pipeline(store, config, output_dir=None):
    from .pipeline_runs import run
    return run(store, config, output_dir)
