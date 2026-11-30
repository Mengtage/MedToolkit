"""Replay preserved public responses to repair inequality loss; keep original snapshots."""
import copy,hashlib,json,re
from .sources import SourceService
from .adapters import abstract_plaintext
from .fulltext import json_hash


def repair(store, project, collection_id, source_artifact):
    service=SourceService(store);collection,_=service.load(project,collection_id,True)
    original=json.loads(store.artifact(project,source_artifact).read_text())
    repaired=copy.deepcopy(original);changes=[];replacements=[]
    for source in collection['sources']:
        data,_=service.load(project,source['id'])
        if data['metadata']['database']!='Europe PMC':continue
        name=data['original_artifact'];jid=name.removesuffix('-search.json')
        for page in sorted(store.artifact(project,name).parent.glob(jid+'-source-*.json')):
            wrapper=json.loads(page.read_text())
            if hashlib.sha256(wrapper['json'].encode()).hexdigest()!=wrapper['sha256']:raise ValueError('原始响应哈希不匹配')
            for record in json.loads(wrapper['json']).get('resultList',{}).get('result',[]):
                raw=record.get('abstractText') or ''
                bad=[m.group() for m in re.finditer(r'<[^>]+>',raw) if re.match(r'<\s*[.0-9]',m.group())]
                if not bad:continue
                old=re.sub(r'<[^>]+>',' ',raw).strip();new=abstract_plaintext(raw)
                if old==new:continue
                replacements.append((record,old,new,page.name,wrapper['sha256']))
    for key in ('records','raw_records'):
        for index,record in enumerate(repaired.get(key,[])):
            for raw,old,new,page,sha in replacements:
                same_id=(record.get('pmid') and str(record['pmid'])==str(raw.get('pmid'))) or (record.get('doi') and record['doi'].lower()==str(raw.get('doi','')).lower())
                if same_id and record.get('abstract')==old:
                    record['abstract']=new
                    changes.append({'array':key,'index':index,'pmid':record.get('pmid'),'doi':record.get('doi'),
                        'old_sha256':json_hash(old),'new_sha256':json_hash(new),'source_page':page,'source_response_sha256':sha})
                    break
    repaired['source_artifact']=source_artifact;repaired['source_sha256']=json_hash(original)
    repaired['abstract_repairs']={'method':'HTMLParser_preserving_inequalities','changes':changes,'source_publication_count_unchanged':True}
    name='abstract-repaired-'+json_hash(repaired)+'.json';store.save(project,name,repaired)
    return {'artifact':name,'changes':changes,'candidate_abstracts_repaired':sum(c['array']=='records' for c in changes)}
