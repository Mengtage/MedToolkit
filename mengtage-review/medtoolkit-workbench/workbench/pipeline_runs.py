"""Persistent, project-scoped research run checkpoints.

Resumption observes the existing review ledgers; it never creates human decisions.
"""
from pathlib import Path
import fcntl
import json
import re
import uuid
from .fulltext import json_hash
from .screening_http import ScreeningService
from .screening_autopilot import generate_screening_decisions, suggest_study_mappings

SETTINGS = ('question','title','guideline','classification','statistics','statistics_from_chart','charting_mode',
            'retrieve_open_access','screening_mode','synthesize','human_reviewer','llm_reviewer','adjudicator','inclusion','exclusion')


def _events(service, review, project):
    with service.store.db() as db:
        ev = service.ledger._events(db, review)
    if ev[0]['project_id'] != project:
        raise ValueError('筛选批次不属于当前项目')
    return ev


def _ready_review(service, review, project, model_mode):
    ev = _events(service,review,project)
    protocol = ev[0]['data']['protocol']
    if not any(e['kind']=='approved' for e in ev):
        return None
    if not any(e['kind']=='submitted' and e['actor']==protocol['llm_reviewer'] for e in ev):
        ballot = service.ledger.ballot(review,protocol['llm_reviewer'])
        decisions, provenance = generate_screening_decisions(ballot,mode=model_mode)
        service.ledger.submit(review,protocol['llm_reviewer'],decisions,provenance)
        ev = _events(service,review,project)
    if not any(e['kind']=='revealed' for e in ev):
        return None
    audit = service.ledger.export(review,protocol['adjudicator'])
    return audit if not audit['pending_final'] else None


def _advance(store, state, options, output_dir, persist):
    from .pipeline import _finish_pipeline
    service = ScreeningService(store)
    project, data, config = state['project'], state['data'], state['config']
    # Adopt only a reviewed descendant of this run's original dedup artifact.
    if data['status']=='needs_dedup_review':
        name = options.get('dedup_artifact',data['dedup_artifact'])
        original = data['dedup_artifact']
        current = name
        seen = set()
        while current != original:
            if current in seen:
                raise ValueError('去重来源链循环')
            seen.add(current)
            obj = json.loads(store.artifact(project,current).read_text())
            parent = obj.get('source_artifact')
            if not parent:
                raise ValueError('去重结果不属于本次运行')
            parent_obj = json.loads(store.artifact(project,parent).read_text())
            if json_hash(parent_obj) != obj.get('source_sha256'):
                raise ValueError('去重来源版本不匹配')
            current = parent
        obj = json.loads(store.artifact(project,name).read_text())
        if obj.get('pending_review_count',0):
            return data
        h=config.get('human_reviewer','researcher-owner');m=config.get('llm_reviewer','medtoolkit-screener');a=config.get('adjudicator',h)
        protocol={'question':store.project(project)['question'],'stage':'title_abstract',
            'inclusion':config.get('inclusion','Original clinical studies'),'exclusion':config.get('exclusion','Unrelated studies'),
            'human_reviewer':h,'llm_reviewer':m,'adjudicator':a}
        active={p['actor'] for p in service.access.list() if p['active']}
        for identity,role in ((h,'human'),(m,'model'),(a,'human')):
            if identity not in active:
                service.access.issue(identity,role)
                active.add(identity)
        data.update(dedup_artifact=name,ta_review_id=service.prepare(project,name,protocol)['review'],status='needs_title_abstract_review')
        persist()
    ta=data['ta_review_id']
    ta_ev = _events(service,ta,project)
    protocol=ta_ev[0]['data']['protocol'];actor=protocol['adjudicator']
    if state.get('ta_hash') and ta_ev[-1]['event_hash'] != state['ta_hash']:
        raise ValueError('初筛裁决已修订；下游运行已失效，请重新建立全文批次')
    ta_audit=_ready_review(service,ta,project,config.get('screening_mode','auto'))
    if ta_audit is None:
        return {**data,'status':'needs_title_abstract_review'}
    if not any(d['decision']=='include' for d in ta_audit['final_decisions']):
        return {**data,'status':'no_eligible_records'}
    retrieval=service.fulltext.status(ta,actor)
    if state.get('retrieval_hash') and json_hash(retrieval['events']) != state['retrieval_hash']:
        raise ValueError('全文来源登记已修订；下游运行已失效')
    if config.get('retrieve_open_access') is True and not state.get('retrieval_hash') and any(r['status']=='pending' for r in retrieval['records']):
        from .open_fulltext import retrieve_pending
        data['open_fulltext_attempts']=retrieve_pending(service,ta,actor)
        retrieval=service.fulltext.status(ta,actor)
        persist()
    if any(r['status']=='pending' for r in retrieval['records']):
        return {**data,'status':'needs_fulltext','retrieval':retrieval}
    if not any(r['status']=='retrieved' for r in retrieval['records']):
        return {**data,'status':'no_retrieved_reports'}
    if not data.get('ft_review_id'):
        ft=service.fulltext.prepare(ta,actor,{**protocol,'stage':'full_text'})['review']
        data.update(ft_review_id=ft,status='needs_fulltext_review')
        data.pop('retrieval',None)
        state['ta_hash']=ta_audit['events'][-1]['event_hash']
        state['retrieval_hash']=json_hash(retrieval['events'])
        persist()
    ft=data['ft_review_id']
    ft_ev=_events(service,ft,project)
    if state.get('ft_hash') and ft_ev[-1]['event_hash'] != state['ft_hash']:
        raise ValueError('全文裁决已修订；下游提取须重新核验')
    ft_audit=_ready_review(service,ft,project,config.get('screening_mode','auto'))
    if ft_audit is None:
        return {**data,'status':'needs_fulltext_review'}
    if not any(d['decision']=='include' for d in ft_audit['final_decisions']):
        return {**data,'status':'no_eligible_reports'}
    mapped=service.studies.state(ft,actor)
    if not mapped['mapping_valid']:
        return {**data,'status':'needs_study_mapping','suggestions':suggest_study_mappings(service.studies,ft,actor)}
    chart=service.charting.state(ft,actor)
    if state.get('finished_chart_hash'):
        if chart['charting_event_hash'] != state['finished_chart_hash'] or not chart['charting_valid']:
            raise ValueError('已生成稿件所用提取版本已失效；请重新生成并复核')
        from .writer import WriterService
        WriterService(store).verify_package(project,data['evidence_id'])
        return data
    if not chart['charting_valid']:
        if chart['history']:
            raise ValueError('已有提取版本失效；请明确重新提取，未覆盖历史提取')
        service.charting.extract(ft,actor,mode=config.get('charting_mode','structured'),save=True)
        chart=service.charting.state(ft,actor)
    if any(meta['status'] not in ('verified','not_reported','not_applicable')
           for row in chart['charting'] for meta in row['field_evidence'].values()):
        return {**data,'status':'needs_charting_review','charting_event_hash':chart['charting_event_hash']}
    if state.get('finish_chart_hash') and state['finish_chart_hash'] != chart['charting_event_hash']:
        raise ValueError('导出恢复所用提取版本已失效；请启动新的生成运行')
    state['finish_chart_hash']=chart['charting_event_hash']
    state['ft_hash']=ft_audit['events'][-1]['event_hash']
    persist()
    report=service.prisma.preview(ft,actor)
    prisma={'report':report,'sha256':json_hash(report)}
    export=service.prisma.export(ft,actor,prisma['sha256'])
    result=_finish_pipeline(store,config,output_dir,project,{'id':data['collection_id']},data['dedup_artifact'],ta,ft,
        {'charting':chart['charting'],'charted_count':len(chart['charting']),'event_hash':chart['charting_event_hash']},prisma,export,actor,checkpoint=state.setdefault('finish',{}),on_checkpoint=persist)
    state['finished_chart_hash']=chart['charting_event_hash']
    return {**data,**result}


def run(store, config, output_dir=None):
    if not isinstance(config,dict):
        raise ValueError('Pipeline配置必须是JSON对象')
    rid=config.get('resume_run_id')
    if not rid:
        from .pipeline import _start_pipeline
        from .input_audit import audit_inputs
        from .chart_statistics import check_config
        check_config(config)
        input_audit=audit_inputs(config)
        result=_start_pipeline(store,config,output_dir)
        result['input_audit']=input_audit
        rid=uuid.uuid4().hex
        state={'project':result['project_id'],'run_id':rid,'revision':1,
               'config':{k:config[k] for k in SETTINGS if k in config},'data':result,
               'output_dir':str(Path(output_dir).resolve()) if output_dir else None}
        store.save(state['project'],'pipeline-'+rid+'.json',state)
    else:
        if not isinstance(rid,str) or not re.fullmatch('[a-f0-9]{32}',rid):
            raise ValueError('运行ID无效')
        if set(config)-{'project_id','resume_run_id','expected_revision','dedup_artifact'}:
            raise ValueError('续跑不能变更原研究配置；请通过对应阶段API完成审核')
        project=config.get('project_id','');store.project(project)
        path=store.artifact(project,'pipeline-'+rid+'.json')
        if not path.exists():
            raise ValueError('运行不存在或不属于此项目')
        with store.artifact(project,'pipeline-'+rid+'.lock').open('a') as lock:
            try:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ValueError('此运行正在续跑') from exc
            state=json.loads(path.read_text())
            if state['project']!=project or state['run_id']!=rid:
                raise ValueError('运行身份不匹配')
            if config.get('expected_revision') != state['revision']:
                raise ValueError('运行版本已变化，请刷新后续跑')
            from .chart_statistics import check_config
            check_config(state['config'])
            def persist():
                store.save(project,path.name,state)
            if output_dir:
                state['output_dir']=str(Path(output_dir).resolve())
            state['data']=_advance(store,state,config,state.get('output_dir'),persist)
            state['revision']+=1
            persist()
    return {**state['data'],'run_id':rid,'run_revision':state['revision']}
