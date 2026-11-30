"""Claim-linked synthesis candidates with an independent model support check.

Machine checks never confer human approval or prove scientific correctness.
"""
import re
from .fulltext import json_hash
from .charting import FIELD_PATHS, field_value, validate_charting_entry
from .llm_json import call_json, model_identity

NUMBERS = re.compile(r'(?<![A-Za-z])\d+(?:\.\d+)?')


def collect_facts(writer, project, package, review):
    from .screening_http import ScreeningService
    service = ScreeningService(writer.store)
    with writer.store.db() as db:
        events = service.ledger._events(db, review)
    if events[0]['project_id'] != project:
        raise ValueError('筛选批次不属于此项目')
    actor = events[0]['data']['protocol']['adjudicator']
    state = service.charting.state(review, actor)
    if not state['charting_valid']:
        raise ValueError('数据提取版本无效')
    rows = {r['record_id']:r for r in state['charting']}
    facts, gaps = {}, []
    for item in package['items']:
        if item.get('classification') == 'synthetic':
            raise ValueError('合成资料不能用于真实研究综合')
        native = item.get('native_hunter') or {}
        if native.get('review_id') != review:
            raise ValueError('综合仅接收同一批次的原文证据；统计任务需独立解释与核验')
        rid = native.get('record_id')
        if rid not in rows:
            raise ValueError('证据包包含未提取的记录')
        row = rows[rid]
        doc = writer.load(project, item['document_id'], 'document')
        validate_charting_entry(row, {'fulltext':doc['snapshot']})
        for path in FIELD_PATHS:
            meta = row['field_evidence'][path]
            if meta['status'] != 'verified':
                gaps.append({'record_id':rid, 'field':path, 'status':meta['status']})
                continue
            fact = {'record_id':rid, 'study_ids':row['study_ids'], 'field':path,
                    'value':field_value(row,path), 'sources':meta['sources'],
                    'evidence_id':item['id'], 'document_id':item['document_id'],
                    'source_sha256':row['source_sha256']}
            fid = 'F' + json_hash(fact)[:24]
            facts[fid] = fact
    if not facts:
        raise ValueError('没有已复核的事实，不能进行自动综合')
    return facts, gaps, state['charting_event_hash']


def validate_claims(output, facts):
    sections = output.get('sections')
    if not isinstance(sections, list) or not 1 <= len(sections) <= 8:
        raise ValueError('综合须包含1至8个主题章节')
    validated, all_claims = [], []
    for section in sections:
        if not isinstance(section, dict) or set(section) != {'title','claims'}:
            raise ValueError('综合章节结构无效')
        title = section['title']
        if not isinstance(title,str) or not 1 <= len(title) <= 120 or any(c in title for c in '\n[]<>'):
            raise ValueError('主题标题无效')
        claims = section['claims']
        if not isinstance(claims,list) or not 1 <= len(claims) <= 20:
            raise ValueError('每个主题须包含1至20条论断')
        parts = []
        for claim in claims:
            if not isinstance(claim,dict) or set(claim) != {'text','kind','support'}:
                raise ValueError('论断必须包含text、kind和support')
            text, support = claim['text'], claim['support']
            if not isinstance(text,str) or not 1 <= len(text) <= 3000 or any(c in text for c in '\n[]<>'):
                raise ValueError('论断文本无效；引用由系统生成')
            if claim['kind'] not in ('finding','comparison','interpretation'):
                raise ValueError('论断类型无效')
            if not isinstance(support,list) or not 1 <= len(support) <= 20 or any(not isinstance(f,str) or f not in facts for f in support) or len(set(support)) != len(support):
                raise ValueError('论断引用了缺失、重复或无效事实')
            supporting = [facts[f] for f in support]
            if claim['kind'] == 'comparison' and len({s for f in supporting for s in f['study_ids']}) < 2:
                raise ValueError('跨研究比较需要至少两项独立研究')
            allowed_numbers = set(NUMBERS.findall(' '.join(f['value'] for f in supporting)))
            if set(NUMBERS.findall(text)) - allowed_numbers:
                raise ValueError('论断含提取事实中没有的数值；计算结果须先作为独立证据核验')
            refs = list(dict.fromkeys(f['evidence_id'] for f in supporting))
            if len(refs) > 6:
                raise ValueError('单条论断引用过多；请拆分论断')
            prefix = '分析性推断：' if claim['kind'] == 'interpretation' else ''
            parts.append(prefix + text + ' ' + ''.join('[E:'+e+']' for e in refs))
            all_claims.append({'claim_id':'C'+str(len(all_claims)+1), **claim})
        heading_support = list(dict.fromkeys(f for c in claims for f in c['support']))
        all_claims.append({'claim_id':'T'+str(len(validated)+1),'text':title,'kind':'heading','support':heading_support})
        validated.append({'title':title,'body':'\n\n'.join(parts)})
    return validated, all_claims


def synthesize(writer, project, evidence_id, review, title='', save_manuscript=False):
    if not isinstance(save_manuscript,bool) or not isinstance(title,str) or len(title)>300:
        raise ValueError('综合保存选项或标题无效')
    package = writer.verify_package(project,evidence_id)
    facts, gaps, chart_hash = collect_facts(writer,project,package,review)
    payload = {'question':writer.store.project(project)['question'], 'facts':facts, 'gaps':gaps}
    if len(str(payload)) > 100000:
        raise ValueError('综合输入超过单次上限；未截断证据，请按主题拆分证据包')
    output = call_json(
        '按研究问题进行跨研究主题综合，仅使用提供的已核验事实。不生成方法、伦理声明或利益冲突声明。'
        '返回sections，每节仅含title和claims；每条claim仅含text、kind(finding/comparison/interpretation)、support(事实ID列表)。'
        '禁止补造数值、因果关系、MCID或缺失结果。保留否定和不确定性；推断必须用interpretation标记。不得自行输出引用编号。', payload)
    sections, claims = validate_claims(output, facts)
    checked = call_json(
        '你是论断支持度审查者。逐条对照给出的事实值与原文摘录，检查数值、研究对象、比较方向、否定、因果与临床意义是否被夸大。'
        '原文片段不足以判断时返回uncertain。推断也需合理且显式限定。返回checks列表，每项含claim_id、verdict(supported/unsupported/uncertain)、reason。不得漏项。',
        {'claims':claims,'facts':facts})
    checks = checked.get('checks')
    expected = {c['claim_id'] for c in claims}
    if not isinstance(checks,list) or any(not isinstance(c,dict) for c in checks):
        raise ValueError('支持度校验响应无效')
    if len(checks) != len(expected) or {c.get('claim_id') for c in checks} != expected:
        raise ValueError('支持度校验未覆盖全部论断')
    if any(c.get('verdict') not in ('supported','unsupported','uncertain') or not isinstance(c.get('reason'),str) or not c['reason'].strip() for c in checks):
        raise ValueError('支持度校验缺少有效结论及理由')
    # Revalidate upstream provenance after remote calls and before persisting.
    writer.verify_package(project,evidence_id)
    current_facts, _, current_hash = collect_facts(writer,project,package,review)
    if current_hash != chart_hash or current_facts != facts:
        raise ValueError('综合期间证据或提取版本发生变化，请重新生成')
    rejected = [c for c in checks if c['verdict'] != 'supported']
    audit = writer.persist(project,'synthesis',{'evidence_id':evidence_id,'review_id':review,
        'charting_event_hash':chart_hash,'facts':facts,'gaps':gaps,'claims':claims,'checks':checks,
        'model':model_identity(),'support_assurance':'model_checked_not_human_verified',
        'status':'rejected' if rejected else 'needs_author_review'})
    if rejected:
        return {'status':'rejected','synthesis_id':audit['id'],'rejected_claims':rejected}
    sections.insert(0,{'title':'综合核验状态','body':'[待补证据] 本文为模型综合候选；逐条论断已通过模型支持度检查，仍需作者复核，不代表科研结论已获验证。'})
    draft = {'title':title or payload['question']+'（自动综合候选）','sections':sections,'status':'needs_author_review'}
    result = {'status':'needs_author_review','synthesis_id':audit['id'],'draft':draft}
    if save_manuscript:
        result['manuscript'] = writer.save(project,draft['title'],sections,evidence_id,generation={'synthesis_id':audit['id'],'review_id':review,'charting_event_hash':chart_hash,'llm_calls':2})
        writer.persist(project,'synthesis_binding',{'synthesis_id':audit['id'],'manuscript_version':result['manuscript']['id']})
    return result
