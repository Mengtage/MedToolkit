#!/usr/bin/env python3
"""Run resumable criterion-bound screening; export a provisional review branch."""
import argparse,csv,json,os,stat,sys
from concurrent.futures import ThreadPoolExecutor,as_completed
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from workbench.core import Store,now
from workbench.provisional_review import ProvisionalReview
from workbench.provisional_screening import screen_batch
from workbench.llm_json import call_json


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    for name in ('store','pointer','protocol','output','config'):ap.add_argument('--'+name,required=True)
    ap.add_argument('--ids',required=True,help='JSON list of report IDs')
    ap.add_argument('--workers',type=int,default=2);ap.add_argument('--batch-size',type=int,default=3)
    a=ap.parse_args()
    if not 1<=a.workers<=4 or not 1<=a.batch_size<=10:ap.error('workers 1..4; batch-size 1..10')
    config=Path(a.config)
    if config.is_symlink() or config.stat().st_uid!=os.getuid() or stat.S_IMODE(config.stat().st_mode)&0o077:
        raise SystemExit('配置必须由当前用户持有，且仅当前用户可访问')
    cfg=json.loads(config.read_text())
    if set(cfg)!={'OPENAI_API_KEY','OPENAI_BASE_URL','OPENAI_MODEL'} or not all(isinstance(v,str) and v for v in cfg.values()):
        raise SystemExit('模型配置无效')
    url=urlsplit(cfg['OPENAI_BASE_URL'])
    if url.scheme!='https' or not url.hostname or url.username or url.password or url.query or url.fragment:
        raise SystemExit('模型地址必须为无凭据的HTTPS地址')
    os.environ.update(cfg)
    provider={'base_url':cfg['OPENAI_BASE_URL'],'model':cfg['OPENAI_MODEL']}
    store=Store(a.store);svc=ProvisionalReview(store);p=json.loads(Path(a.pointer).read_text())
    s=svc.load(p['project_id'],p['artifact']);lookup={r['report_id']:r['record'] for r in s['records']}
    ids=json.loads(Path(a.ids).read_text());protocol=json.loads(Path(a.protocol).read_text())
    if not isinstance(ids,list) or not ids or len(ids)!=len(set(ids)) or any(i not in lookup for i in ids):
        raise SystemExit('请求ID重复或不存在')
    records=[{'report_id':i,'title':lookup[i]['title'],'abstract':lookup[i].get('abstract') or '',
              'publication_date':str(lookup[i].get('pub_date') or ''),'year':str(lookup[i].get('year') or '')} for i in ids]
    out=Path(a.output)
    # Checkpoints live in Store, not in the export directory. A fresh export
    # prevents old batch/summary files masquerading as results of a new run.
    try:
        out.mkdir(parents=True,exist_ok=False)
    except FileExistsError:
        raise SystemExit('输出目录已存在；请使用新目录。相同输入会自动复用Store中的已验证批次，无需重新调用模型。')
    (out/'input.json').write_text(json.dumps({'input_artifact':p['artifact'],'protocol':protocol,'records':records},ensure_ascii=False,indent=2))
    batches=[records[i:i+a.batch_size] for i in range(0,len(records),a.batch_size)]
    results={};failures=[]
    with ThreadPoolExecutor(max_workers=a.workers) as pool:
        tasks={pool.submit(screen_batch,store,p['project_id'],batch,protocol,provider,call_json):i for i,batch in enumerate(batches)}
        for task in as_completed(tasks):
            i=tasks[task]
            try:
                decisions,meta=task.result();results[i]=(decisions,meta)
                (out/f'batch-{i:03}.json').write_text(json.dumps({'decisions':decisions,**meta},ensure_ascii=False,indent=2))
                print(json.dumps({'batch':i,'status':'validated','cached':meta['cached']}),flush=True)
            except Exception as exc:
                cause=exc.__cause__ or exc
                failure={'batch':i,'report_ids':[r['report_id'] for r in batches[i]],'error_type':type(cause).__name__,'http_status':getattr(cause,'code',None),'validation_error':str(cause) if type(cause) is ValueError else None}
                failures.append(failure);print(json.dumps(failure),flush=True)
    decisions=[r for i in sorted(results) for r in results[i][0]]
    summary={'created':now(),'provider':provider,'requested':len(ids),'validated':len(decisions),'failures':failures,
             'counts':dict(Counter(r['decision'] for r in decisions)),'cached_batches':sum(m['cached'] for _,m in results.values()),
             'input_artifact':p['artifact'],'human_reviewed':False,'main_pointer_changed':False}
    if decisions:
        prov={'actor':cfg['OPENAI_MODEL'],'method':'configured_LLM','input_artifact':p['artifact'],
              'note':'Criterion-bound screening; source-checked provisional branch. Checkpoint IDs: '+','.join(results[i][1]['artifact'] for i in sorted(results))}
        summary['branch_artifact']=svc.decide(p['project_id'],p['artifact'],decisions,prov)
        with (out/'decisions.csv').open('w',newline='') as f:
            w=csv.DictWriter(f,fieldnames=['report_id','decision','reason','field','quote']);w.writeheader();w.writerows(decisions)
    summary['status']='complete' if not failures else 'incomplete'
    (out/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
    print(json.dumps(summary,ensure_ascii=False),flush=True)
    return 0 if not failures else 1

if __name__=='__main__':sys.exit(main())
