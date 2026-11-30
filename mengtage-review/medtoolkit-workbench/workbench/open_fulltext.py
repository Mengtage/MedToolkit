"""Identity-checked Europe PMC open-access acquisition, with raw JATS retained."""
import fcntl
import base64
import json
import re
import urllib.parse
import urllib.request
import urllib.error
import time
import xml.etree.ElementTree as ET
from .fulltext import snapshot, validate_snapshot, sha, json_hash, MAX_FILE

BASE='https://www.ebi.ac.uk/europepmc/webservices/rest/'


def get(url):
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'MedToolkit-Workbench/2.0'}),timeout=90) as response:
                raw=response.read(MAX_FILE+1)
            if len(raw)>MAX_FILE:raise ValueError('开放全文响应超过5MB')
            return raw
        except urllib.error.HTTPError as exc:
            if exc.code not in (429,500,502,503,504) or attempt==2:raise
            time.sleep(1+attempt)


def parse_jats(raw,pmid,pmcid,doi=''):
    if b'<!ENTITY' in raw.upper():raise ValueError('XML实体声明不被接受')
    root=ET.fromstring(raw)
    # Strip namespaces consistently; preserve all textual content, including tables.
    for node in root.iter():node.tag=node.tag.rsplit('}',1)[-1]
    if root.tag!='article':raise ValueError('响应不是JATS研究全文')
    meta=root.find('./front/article-meta')
    if meta is None:raise ValueError('全文缺少文献身份')
    ids={n.get('pub-id-type'):''.join(n.itertext()).strip() for n in meta.findall('article-id')}
    if ids.get('pmid')!=pmid or 'PMC'+(ids.get('pmc') or ids.get('pmcid','')).removeprefix('PMC')!=pmcid:
        raise ValueError('全文PMID/PMCID与题录不一致')
    if doi and ids.get('doi','').lower()!=doi.lower():raise ValueError('全文DOI与题录不一致')
    body=root.find('body')
    if body is None or not ''.join(body.itertext()).strip():raise ValueError('未取得正文；摘要不能冒充全文')
    parts=[]
    for section in list(root):
        text=' '.join(t.strip() for t in section.itertext() if t.strip())
        if text:parts.append(text)
    return '\f'.join(parts)


def _acquire(store,project,record):
    pmid=str(record.get('pmid') or '').strip()
    if not re.fullmatch(r'[1-9][0-9]*',pmid):return {'status':'unavailable','reason':'no_supported_pmid'}
    doi=re.sub(r'^https?://(?:dx\.)?doi\.org/','',record.get('doi') or '',flags=re.I).strip()
    key=json_hash({'pmid':pmid,'doi':doi,'parser':'jats-text-v1'})
    name='open-fulltext-'+key+'.json';path=store.artifact(project,name)
    if path.exists():
        saved=json.loads(path.read_text())
        if saved['manifest_sha256']!=json_hash(saved['manifest']):raise ValueError('开放全文清单校验失败')
        manifest=saved['manifest'];validate_snapshot(manifest['snapshot'])
        if sha(store.artifact(project,manifest['xml_artifact']).read_bytes())!=manifest['xml_sha256']:raise ValueError('原始XML已变化')
        if sha(store.artifact(project,manifest['snapshot']['blob']).read_bytes())!=manifest['snapshot']['file_sha256']:raise ValueError('全文文本已变化')
        if json_hash(json.loads(store.artifact(project,manifest['metadata_artifact']).read_text()))!=manifest['metadata_sha256']:raise ValueError('开放全文元数据已变化')
        return manifest
    query=urllib.parse.urlencode({'query':'EXT_ID:'+pmid+' AND SRC:MED','format':'json','resultType':'core','pageSize':2})
    raw_metadata=get(BASE+'search?'+query)
    data=json.loads(raw_metadata);matches=data.get('resultList',{}).get('result',[])
    if len(matches)!=1 or str(matches[0].get('id'))!=pmid or matches[0].get('source')!='MED':
        return {'status':'unavailable','reason':'no_unique_metadata_match','pmid':pmid}
    metadata=matches[0];pmcid=metadata.get('pmcid','')
    if metadata.get('isOpenAccess')!='Y' or not re.fullmatch(r'PMC[1-9][0-9]*',pmcid):
        return {'status':'unavailable','reason':'not_available_from_europe_pmc_open_access','pmid':pmid}
    raw=get(BASE+pmcid+'/fullTextXML')
    attempt_name='open-response-'+sha(raw)+'.xml'
    attempt_path=store.artifact(project,attempt_name)
    if attempt_path.exists() and sha(attempt_path.read_bytes())!=sha(raw):raise ValueError('下载响应快照已变化')
    attempt_path.write_bytes(raw);attempt_path.chmod(0o600)
    text=parse_jats(raw,pmid,pmcid,doi)
    document=snapshot(store,project,pmcid+'.txt',base64.b64encode(text.encode()).decode())
    xml_name='open-fulltext-'+sha(raw)+'.xml'
    xml_path=store.artifact(project,xml_name)
    if xml_path.exists() and sha(xml_path.read_bytes())!=sha(raw):raise ValueError('原始XML快照校验失败')
    xml_path.write_bytes(raw);xml_path.chmod(0o600)
    metadata_name=store.save(project,'open-metadata-'+sha(raw_metadata)+'.json',data)
    manifest={'status':'available','pmid':pmid,'pmcid':pmcid,'source_url':BASE+pmcid+'/fullTextXML',
        'xml_artifact':xml_name,'xml_sha256':sha(raw),'metadata_artifact':metadata_name,'metadata_sha256':json_hash(data),
        'snapshot':document,'text_layout':'JATS text sections, not physical PDF pages; figures and linked supplements not downloaded'}
    store.save(project,name,{'manifest':manifest,'manifest_sha256':json_hash(manifest)})
    return manifest


def acquire(store,project,record):
    with store.artifact(project,'open-retrieval.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        return _acquire(store,project,record)


def retrieve_pending(service,review,actor):
    audit,records,_=service.fulltext.parent(review,actor)
    project=audit['events'][0]['project_id'];outcomes=[]
    status=service.fulltext.status(review,actor)
    for row in status['records']:
        if row['status']!='pending':continue
        rid=row['record_id']
        try:
            result=acquire(service.store,project,records[rid]['record'])
            if result['status']=='available':
                doc=result['snapshot'];raw=service.store.artifact(project,doc['blob']).read_bytes()
                service.fulltext.register(review,rid,'retrieved','Europe PMC open-access JATS; '+result['source_url']+'; XML SHA256 '+result['xml_sha256']+'; text segments are not PDF pages',actor,filename=doc['filename'],content_base64=base64.b64encode(raw).decode())
            outcomes.append({'record_id':rid,**{k:v for k,v in result.items() if k not in ('snapshot',)}})
        except Exception as exc:
            outcomes.append({'record_id':rid,'status':'error','error_type':type(exc).__name__})
    # Unavailable or failed at this provider stays pending, never auto-excluded.
    return outcomes
