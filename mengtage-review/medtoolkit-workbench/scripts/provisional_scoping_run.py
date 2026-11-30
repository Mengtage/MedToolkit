#!/usr/bin/env python3
"""Continue source-bound provisional acquisition without writing human review events."""
import argparse,json,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from workbench.core import Store
from workbench.provisional_review import ProvisionalReview

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--store',required=True);parser.add_argument('--pointer',required=True)
    parser.add_argument('--limit',type=int,default=25)
    parser.add_argument('--retry-errors',action='store_true')
    args=parser.parse_args();pointer=Path(args.pointer)
    current=json.loads(pointer.read_text());service=ProvisionalReview(Store(args.store))
    project=current['project_id'];artifact=current['artifact'];state=service.load(project,artifact)
    selected=[rid for rid,d in state['decisions'].items() if d['decision'] in ('seek_fulltext','uncertain') and (rid not in state['retrieval'] or (args.retry_errors and state['retrieval'][rid]['status']=='error'))]
    for rid in selected[:max(0,args.limit)]:
        artifact,result=service.retrieve(project,artifact,rid)
        current['artifact']=artifact
        temporary=pointer.with_suffix('.tmp')
        temporary.write_text(json.dumps(current,ensure_ascii=False,indent=2)+'\n');temporary.replace(pointer)
        print(json.dumps({'report_id':rid,'status':result['status'],'reason':result.get('reason'), 'error_type':result.get('error_type')},ensure_ascii=False),flush=True)

if __name__=='__main__':main()
