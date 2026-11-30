"""Construct statistical rows from reviewed chart fields, never from supplied numbers."""
import math
import re
from .charting import FIELD_PATHS, field_value, validate_charting_entry
from .fulltext import json_hash


def check_config(config):
    if 'retrieve_open_access' in config and type(config['retrieve_open_access']) is not bool:
        raise ValueError('retrieve_open_access须为布尔值')
    if config.get('statistics'):
        raise ValueError('自动研究流程禁止直接使用未绑定来源的statistics数值；请使用statistics_from_chart从已复核提取字段构建数据。独立MedStat分析不受此限制。')
    plans=config.get('statistics_from_chart',[])
    if plans and config.get('classification','public')!='public':
        raise ValueError('文献字段统计仅接受公开研究流程；合成或个人数据不得升级为公开文献事实')
    if not isinstance(plans,list):raise ValueError('statistics_from_chart须为列表')
    for plan in plans:validate_plan(plan)


def validate_plan(plan):
    if not isinstance(plan,dict) or set(plan)!={'method','columns','parameters','unit'} or plan['unit']!='study':
        raise ValueError('统计计划须含method、columns、parameters及unit=study')
    if plan['method'] not in ('tableone','group_numeric','pearson','spearman'):
        raise ValueError('来源绑定统计当前支持tableone、group_numeric、pearson、spearman')
    if not isinstance(plan['columns'],dict) or not 1<=len(plan['columns'])<=20:
        raise ValueError('统计计划须明确映射1至20列提取字段')
    for name,column in plan['columns'].items():
        if not isinstance(name,str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,63}',name):raise ValueError('统计列名无效')
        if not isinstance(column,dict) or set(column)!={'field','type'} or column['field'] not in FIELD_PATHS or column['type'] not in ('number','category'):
            raise ValueError('统计列须绑定已知提取字段和number/category类型')
    if not isinstance(plan['parameters'],dict) or set(plan['parameters'])-{'x','y','group','value','variable_types','strata'}:
        raise ValueError('统计参数不能携带数据、分类或覆盖方法')


def build(store,project,review,plan,expected_hash=None):
    from .screening_http import ScreeningService
    validate_plan(plan)
    service=ScreeningService(store)
    with store.db() as db:events=service.ledger._events(db,review)
    if events[0]['project_id']!=project:raise ValueError('统计来源不属于当前项目')
    actor=events[0]['data']['protocol']['adjudicator']
    state=service.charting.state(review,actor)
    if not state['charting_valid'] or (expected_hash is not None and expected_hash!=state['charting_event_hash']):
        raise ValueError('统计来源提取版本已失效')
    records={r['record_id']:r['record'] for r in state['records']}
    rows=[];lineage=[];studies=set()
    for chart in state['charting']:
        validate_charting_entry(chart,records[chart['record_id']])
        ids=chart['study_ids']
        if len(ids)!=1 or ids[0] in studies:
            raise ValueError('统计单位须为独立研究；同研究多报告或多研究报告需先明确归并，不能重复计数')
        studies.add(ids[0]);row={};cells={}
        for name,column in plan['columns'].items():
            field=column['field'];meta=chart['field_evidence'][field]
            if meta['status']!='verified':raise ValueError('统计字段尚未复核或有缺失/冲突：'+name)
            value=field_value(chart,field).strip()
            if column['type']=='number':
                if not re.fullmatch(r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?',value):
                    raise ValueError('数值字段须为已核验的单一数值；禁止从叙述中猜取数值：'+name)
                value=float(value)
                if not math.isfinite(value):raise ValueError('统计数值必须有限')
                tokens=re.findall(r'(?<![\w.])[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?(?![\w.])', ' '.join(s['quote'] for s in meta['sources']))
                if not any(float(token)==value for token in tokens):
                    raise ValueError('统计数值未出现在绑定的原文引文中：'+name)
            row[name]=value
            cells[name]={'field':field,'sources':meta['sources'],'reviewed_by':meta['reviewed_by'],'review_note':meta['review_note']}
        rows.append(row);lineage.append({'record_id':chart['record_id'],'study_id':ids[0],'source_sha256':chart['source_sha256'],'cells':cells})
    if not rows:raise ValueError('没有已核验研究可用于统计')
    payload={'method':plan['method'],'classification':'public','rows':rows,**plan['parameters']}
    binding={'review':review,'charting_event_hash':state['charting_event_hash'],'plan':plan,'lineage_sha256':json_hash(lineage)}
    payload['_charting_binding']=binding
    from .adapters import validate_payload
    validate_payload('statistics',payload)
    return payload,lineage


def verify_payload(store,project,payload):
    binding=payload.get('_charting_binding')
    if not isinstance(binding,dict) or set(binding)!={'review','charting_event_hash','plan','lineage_sha256'}:
        raise ValueError('统计来源绑定无效')
    rebuilt,lineage=build(store,project,binding['review'],binding['plan'],binding['charting_event_hash'])
    if json_hash(rebuilt)!=json_hash({k:v for k,v in payload.items() if k!='_retry_of'}):raise ValueError('统计输入与已复核来源不一致')
    return lineage
