"""Single-AI provisional work. Never writes human decisions or the dual-review ledger."""
import json
from .core import now
from .fulltext import json_hash


class ProvisionalReview:
    def __init__(self, store):
        self.store = store

    def prepare(self, project, source_artifact, authorization):
        if not isinstance(authorization, str) or not authorization.strip():
            raise ValueError('需要记录继续暂定审查的用户授权')
        self.store.project(project)
        source = json.loads(self.store.artifact(project, source_artifact).read_text())
        if source.get('method') != 'deduplication' or source.get('pending_review_count') != 0:
            raise ValueError('需要已处理重复冲突的来源')
        if len(source['groups'])!=len(source['records']) or len({g['canonical_record_id'] for g in source['groups']})!=len(source['groups']):
            raise ValueError('文献组与记录不一致')
        records = [{'report_id':g['canonical_record_id'], 'record':r, 'record_sha256':json_hash(r)}
                   for g,r in zip(source['groups'], source['records'])]
        state = {'schema':'provisional-review-v1','project':project,'source_artifact':source_artifact,
                 'source_sha256':json_hash(source),'authorization':authorization,
                 'human_reviewed':False,'review_mode':'single_AI_provisional',
                 'created':now(),'records':records,'decisions':{},'retrieval':{},'history':[]}
        return self._save(state)

    def _save(self, state):
        name='provisional-'+json_hash(state)+'.json'
        self.store.save(state['project'],name,state)
        return name

    def load(self, project, artifact):
        state=json.loads(self.store.artifact(project,artifact).read_text())
        if state.get('project')!=project or state.get('human_reviewed') is not False:
            raise ValueError('暂定审查归属或状态无效')
        if artifact != 'provisional-'+json_hash(state)+'.json':
            raise ValueError('暂定审查快照被修改')
        source=json.loads(self.store.artifact(project,state['source_artifact']).read_text())
        if json_hash(source)!=state['source_sha256']:raise ValueError('文献来源已变化')
        return state

    def decide(self, project, artifact, decisions, provenance):
        state=self.load(project,artifact)
        if set(provenance)!={'actor','method','input_artifact','note'} or provenance['method'] not in ('current_session_AI','configured_LLM'):
            raise ValueError('必须明确记录真实AI审查方式')
        if any(not isinstance(v,str) or not v.strip() for v in provenance.values()):raise ValueError('来源信息不能为空')
        if provenance['input_artifact']!=artifact:raise ValueError('判断与输入快照不一致')
        records={r['report_id']:r['record'] for r in state['records']}
        seen=set()
        for row in decisions:
            if set(row)!={'report_id','decision','reason','field','quote'}:raise ValueError('判断字段无效')
            rid=row['report_id']
            if rid not in records or rid in seen:raise ValueError('文献ID重复或无效')
            seen.add(rid)
            if row['decision'] not in ('seek_fulltext','exclude_provisional','uncertain'):raise ValueError('暂定阶段不能宣称最终纳入')
            if not isinstance(row['reason'],str) or not row['reason'].strip():raise ValueError('需要判断理由')
            if row['field'] not in ('title','abstract') or not row['quote'] or row['quote'] not in (records[rid].get(row['field']) or ''):
                raise ValueError('判断引用必须存在于对应题名或摘要')
            state['decisions'][rid]=row
        state['history'].append({'kind':'AI_decisions','timestamp':now(),'provenance':provenance,
                                 'decisions':decisions,'parent_artifact':artifact})
        return self._save(state)

    def rebase_abstracts(self, project, artifact, source_artifact):
        state=self.load(project,artifact)
        source=json.loads(self.store.artifact(project,source_artifact).read_text())
        if source.get('source_artifact')!=state['source_artifact'] or source.get('source_sha256')!=state['source_sha256']:
            raise ValueError('修复来源不属于当前快照')
        if len(source['groups'])!=len(source['records']) or len({g['canonical_record_id'] for g in source['groups']})!=len(source['groups']):
            raise ValueError('文献组与记录不一致')
        updated={g['canonical_record_id']:r for g,r in zip(source['groups'],source['records'])}
        if set(updated)!={r['report_id'] for r in state['records']}:raise ValueError('修复不得改变文献集合')
        for item in state['records']:
            old=item['record'];new=updated[item['report_id']]
            if {k:v for k,v in old.items() if k!='abstract'}!={k:v for k,v in new.items() if k!='abstract'}:
                raise ValueError('本次仅允许恢复摘要')
            decision=state['decisions'].get(item['report_id'])
            if decision and decision['quote'] not in (new.get(decision['field']) or ''):
                raise ValueError('既有判断引用已失效，需要重新审查')
            item['record']=new;item['record_sha256']=json_hash(new)
        state['source_artifact']=source_artifact;state['source_sha256']=json_hash(source)
        state['history'].append({'kind':'abstract_source_repair','timestamp':now(),'parent_artifact':artifact,
                                 'repair':source.get('abstract_repairs')})
        return self._save(state)

    def register_public_document(self, project, artifact, report_id, filename, encoded, source_url):
        """Register a retrieved publisher document; verify first-page identity, not study quality."""
        import re
        from urllib.parse import urlparse
        from .fulltext import snapshot
        state=self.load(project,artifact)
        if state['decisions'].get(report_id,{}).get('decision') not in ('seek_fulltext','uncertain'):
            raise ValueError('仅为暂定保留记录登记全文')
        if urlparse(source_url).scheme!='https' or not urlparse(source_url).hostname:
            raise ValueError('需记录HTTPS原件来源')
        record=next(i['record'] for i in state['records'] if i['report_id']==report_id)
        document=snapshot(self.store,project,filename,encoded)
        first=document['pages'][0]['text'];norm=lambda x:re.sub(r'[^\w]','',x.casefold())
        doi=(record.get('doi') or '').lower()
        if not doi or doi not in first.lower() or norm(record['title']) not in norm(first):
            raise ValueError('原件首页题名和DOI均须与题录匹配')
        prior=state['retrieval'].get(report_id)
        state['retrieval'][report_id]={'status':'available','source_url':source_url,'snapshot':document,
            'provider':'publisher_document','identity_check':'first_page_title_and_DOI',
            'completeness':'supplied_document_requires_content_review','previous_provider_result':prior}
        state['history'].append({'kind':'public_document_registered','timestamp':now(),'report_id':report_id,
            'source_url':source_url,'file_sha256':document['file_sha256'],'parent_artifact':artifact})
        return self._save(state)

    def chart(self, project, artifact, report_id, fields, provenance):
        from .fulltext import validate_evidence, sha
        state=self.load(project,artifact)
        if provenance.get('method') not in ('current_session_AI','configured_LLM') or not provenance.get('actor') or provenance.get('input_artifact')!=artifact:
            raise ValueError('需记录真实AI提取来源及输入快照')
        result=state['retrieval'].get(report_id,{})
        if result.get('status')!='available':raise ValueError('无完整全文不能提取全文证据')
        document=result['snapshot']
        if sha(self.store.artifact(project,document['blob']).read_bytes())!=document['file_sha256']:
            raise ValueError('全文原件已变化')
        if not isinstance(fields,list) or not fields:raise ValueError('需提供提取字段')
        seen=set()
        for field in fields:
            if set(field)!={'field','value','locator','quote'} or not isinstance(field['field'],str) or not field['field'].strip() or field['field'] in seen:
                raise ValueError('字段重复或无效')
            seen.add(field['field'])
            if not isinstance(field['value'],str) or not field['value'].strip():raise ValueError('需提供字段值')
            validate_evidence({'fulltext':document},field['locator'],field['quote'])
        row={'status':'AI_extracted_unverified','human_reviewed':False,'fields':fields,
             'fulltext_sha256':document['file_sha256'],'provenance':provenance}
        state.setdefault('charting',{})[report_id]=row
        state['history'].append({'kind':'AI_charting','timestamp':now(),'report_id':report_id,
                                 'data':row,'parent_artifact':artifact})
        return self._save(state)

    def retrieve(self, project, artifact, report_id):
        from .open_fulltext import acquire
        state=self.load(project,artifact)
        if state['decisions'].get(report_id,{}).get('decision') not in ('seek_fulltext','uncertain'):
            raise ValueError('仅为暂定保留或待确定记录获取全文')
        record=next(r['record'] for r in state['records'] if r['report_id']==report_id)
        try: result=acquire(self.store,project,record)
        except Exception as exc: result={'status':'error','error_type':type(exc).__name__}
        state['retrieval'][report_id]=result
        state['history'].append({'kind':'fulltext_retrieval','timestamp':now(),'report_id':report_id,
                                 'result_status':result['status'],'parent_artifact':artifact})
        return self._save(state), result
