"""Lossless full-text chunking, source-checked extraction and conservative merging."""
import fcntl
from contextlib import contextmanager
import json
import os
from .fulltext import json_hash, validate_evidence, _norm_quote
from .llm_json import model_identity

CHUNK_SIZE = 24000
OVERLAP = 500
PROMPT_VERSION = 'field-extraction-v3-chunked'


def split_pages(pages, limit=CHUNK_SIZE, overlap=OVERLAP):
    if not 0 <= overlap < limit:
        raise ValueError('分段重叠必须小于分段上限')
    chunks, group, size = [], [], 0
    for page in pages:
        text = page['text']
        if len(text) <= limit:
            segments = [dict(page)]
        else:
            segments = []
            start = 0
            while start < len(text):
                end = min(start + limit, len(text))
                segments.append({'page':page['page'],'text':text[start:end],
                                 'char_start':start,'char_end':end})
                if end == len(text):
                    break
                start = end - overlap
        for segment in segments:
            length = len(segment['text'])
            if group and size + length > limit:
                chunks.append(group);group=[];size=0
            group.append(segment);size+=length
    if group:
        chunks.append(group)
    return chunks


def _validate_output(output, record, rid, pages, paths):
    if not isinstance(output,list) or len(output)!=1 or not isinstance(output[0],dict) or output[0].get('record_id')!=rid or not isinstance(output[0].get('fields'),dict):
        raise ValueError('LLM返回的数据提取结构或记录身份无效')
    for path, item in output[0]['fields'].items():
        if path not in paths or not isinstance(item,dict) or set(item)!={'value','sources'}:
            raise ValueError('LLM返回未知字段或无效事实结构')
        if not isinstance(item['value'],str) or not 1 <= len(item['value'].strip()) <= 3000:
            raise ValueError('提取字段文本无效')
        sources=item['sources']
        if not isinstance(sources,list) or not 1 <= len(sources) <= 30:
            raise ValueError('提取事实必须绑定原文片段')
        for source in sources:
            if not isinstance(source,dict) or set(source)!={'locator','quote'}:
                raise ValueError('来源须包含定位和逐字摘录')
            validate_evidence(record,source['locator'],source['quote'])
            page_no=int(source['locator'][2:])
            if not any(p['page']==page_no and _norm_quote(source['quote']) in _norm_quote(p['text']) for p in pages):
                raise ValueError('引用不在本次提供的全文分段中')
    return output[0]['fields']


@contextmanager
def _chunk_lock(store, project, key):
    if store is None or project is None:
        yield
        return
    with store.artifact(project, 'chart-chunk-'+key+'.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def extract(record, rid, paths, call, store=None, project=None):
    chunks=split_pages(record['fulltext']['pages'])
    variants={path:[] for path in paths}
    manifest=[]
    identity=json_hash({'model':model_identity(),'base':os.environ.get('OPENAI_BASE_URL') or os.environ.get('LLM_BASE_URL') or 'https://api.openai.com/v1'})
    for index,pages in enumerate(chunks):
        request={'record_id':rid,'title':record.get('title',''),'pages':pages,
                 'chunk_index':index+1,'chunk_count':len(chunks)}
        key=json_hash({'request':request,'source':record['fulltext']['text_sha256'],
                       'provider':identity,'prompt_version':PROMPT_VERSION})
        name='chart-chunk-'+key+'.json'
        with _chunk_lock(store, project, key):
            cached=False
            if store is not None and project is not None and store.artifact(project,name).exists():
                envelope=json.loads(store.artifact(project,name).read_text())
                if envelope.get('key')!=key or envelope.get('output_sha256')!=json_hash(envelope.get('output')):
                    raise ValueError('分段提取缓存校验失败')
                output=envelope['output'];cached=True
            else:
                output=call([request])
            fields=_validate_output(output,record,rid,pages,paths)
            if not cached and store is not None and project is not None:
                store.save(project,name,{'key':key,'output':output,'output_sha256':json_hash(output)})
        manifest.append({'chunk_id':key,'index':index+1,
            'segments':[{'page':p['page'],'start':p.get('char_start',0),'end':p.get('char_end',len(p['text']))} for p in pages]})
        for path,item in fields.items():
            normalized=' '.join(item['value'].split())
            existing=next((v for v in variants[path] if ' '.join(v['value'].split())==normalized),None)
            if existing is None:
                existing={'value':item['value'].strip(),'sources':[],'chunk_ids':[]}
                variants[path].append(existing)
            existing['chunk_ids'].append(key)
            for source in item['sources']:
                if source not in existing['sources']:
                    existing['sources'].append(source)
    return variants, {'complete':True,'source_sha256':record['fulltext']['text_sha256'],
        'model':model_identity(),'prompt_version':PROMPT_VERSION,'chunks':manifest}
