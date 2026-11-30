#!/usr/bin/env python3
"""Run the real-source postoperative pain protocol; never substitute fixtures."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from workbench.core import Store
from workbench.pipeline import run_pipeline


def export_work_package(store, result, output):
    """Export only public bibliography and accounting, never reviewer access data."""
    from workbench.sources import SourceService
    project=result['project_id']
    data=json.loads(store.artifact(project,result['dedup_artifact']).read_text())
    service=SourceService(store)
    collection,_=service.load(project,result['collection_id'],collection=True)
    selected={ref['id'] for ref in collection['sources']}
    sources=[row for row in service.list(project)['runs'] if row['id'] in selected]
    records=[{'canonical_report_id':g['canonical_record_id'], **r}
             for g,r in zip(data['groups'],data['records'])]
    (output/'candidate-reports.json').write_text(json.dumps(records,ensure_ascii=False,indent=2)+'\n')
    fields=['canonical_report_id','title','pmid','doi','pub_date','journal','abstract','screening_decision','screening_reason']
    def cell(value):
        value=str(value or '')
        return "'"+value if value.startswith(('=','+','-','@','\t','\r')) else value
    with (output/'screening-worksheet.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=fields);writer.writeheader()
        for record in records: writer.writerow({k:cell(record.get(k,'')) for k in fields})
    accounting={'status':result['status'],'unit':'bibliographic reports, not included studies',
        'sources':sources,'identified':data['input_count'],'duplicates_removed':data['duplicates_removed'],
        'candidate_reports':data['unique_count'],'dedup_pending_pairs':data['pending_review_count'],
        'included_study_count':None,'screening_completed':False if result['status'] in ('needs_dedup_review','needs_title_abstract_review') else None,
        'worksheet_is_blank_template_not_decision_ledger':True,
        'coverage_limitations':['PubMed and Europe PMC only; overlapping coverage','Search cutoff 2026-11-23; remaining November dates require update'],
        'dedup_artifact_sha256':hashlib.sha256(store.artifact(project,result['dedup_artifact']).read_bytes()).hexdigest()}
    (output/'source-accounting.json').write_text(json.dumps(accounting,ensure_ascii=False,indent=2)+'\n')
    (output/'report-version-decisions.json').write_text(json.dumps(data.get('review_events',[]),ensure_ascii=False,indent=2)+'\n')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--store',required=True,help='Persistent project store; keep private (reviewer access tokens)')
    parser.add_argument('--output',required=True,help='Run result directory')
    parser.add_argument('--config',default=str(ROOT/'examples/acute-postoperative-pain-scoping/pipeline_config.json'))
    args=parser.parse_args()
    config=json.loads(Path(args.config).read_text())
    output=Path(args.output);output.mkdir(parents=True,exist_ok=True)
    store=Store(args.store)
    snapshot=output/'initial-config.json'
    if snapshot.exists():
        initial=json.loads(snapshot.read_text())
        config=initial
    else:
        config['project_id']=store.create(config['question'])
        snapshot.write_text(json.dumps(config,ensure_ascii=False,indent=2)+'\n')
    previous=output/'run-result.json'
    if previous.exists():
        saved=json.loads(previous.read_text())
        if saved.get('run_id'):
            config={'project_id':saved['project_id'], 'resume_run_id':saved['run_id'],
                    'expected_revision':saved['run_revision']}
    result=run_pipeline(store,config,output_dir=str(output))
    previous.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    export_work_package(store,result,output)
    print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
