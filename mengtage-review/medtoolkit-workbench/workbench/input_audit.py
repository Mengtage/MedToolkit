"""Read-only inspection of pipeline inputs, without inferring scientific validity."""
import hashlib
from pathlib import Path
from .importers import parse_bibliographic_file
from .sources import records_valid, validate_metadata


def audit_inputs(config):
    imports=[]
    issues=[]
    for index,item in enumerate(config.get('imports',[])):
        if 'file_path' in item:
            path=Path(item['file_path']);content=path.read_bytes()
            records=parse_bibliographic_file(path.name,content.decode('utf-8'))
            digest=hashlib.sha256(content).hexdigest()
        elif 'filename' in item and 'content' in item:
            content=item['content'];records=parse_bibliographic_file(item['filename'],content)
            digest=hashlib.sha256(content.encode('utf-8')).hexdigest()
        elif 'records' in item:
            from .fulltext import json_hash
            records=item['records'];digest=json_hash(records)
        else:
            raise ValueError('导入项须提供records、filename+content或file_path')
        records_valid(records);validate_metadata(item['metadata'],len(records))
        meta=item['metadata']
        imports.append({'index':index,'database':meta['database'],'record_count':len(records),
            'input_sha256':digest,'reported_total':meta['total_hits'],
            'declared_complete':meta['complete'],'assurance':'human_declared_not_independently_verified'})
    if imports:issues.append('import_coverage_is_a_declaration_not_verified_database_coverage')
    stats=[]
    for index,item in enumerate(config.get('statistics',[])):
        stats.append({'index':index,'method':item.get('method'),
            'classification':item.get('classification',config.get('classification','public')),
            'row_count':len(item.get('rows',[])), 'table_rows':len(item.get('table',[])),
            'evidence_link_status':'not_verified_by_pipeline_input_contract'})
    if stats:issues.append('statistical_inputs_have_no_verified_source_binding')
    if any(s['classification']=='synthetic' for s in stats):issues.append('synthetic_statistics_present')
    return {'schema':'pipeline-input-audit-v1','imports':imports,'statistics':stats,
        'imported_record_count':sum(i['record_count'] for i in imports),
        'statistics_from_chart':config.get('statistics_from_chart',[]),
        'issues':issues,'scope':'input_inventory_only_not_study_inclusion_or_scientific_validation'}
