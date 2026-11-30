"""Conservative retrieval accounting; counts alone do not establish completeness."""
import re
from .fulltext import json_hash


def reported_total(value):
    if type(value) is int and value >= 0:
        return value
    if isinstance(value,str) and re.fullmatch(r'[0-9]+',value):
        return int(value)
    raise ValueError('检索响应缺少有效总命中数；不能推定已取全')


def record_identity(record):
    if record.get('pmid'):
        return 'pmid:'+str(record['pmid']).strip()
    if record.get('doi'):
        return 'doi:'+re.sub(r'^https?://(?:dx\.)?doi\.org/','',str(record['doi']).strip(),flags=re.I).lower()
    # Exact repeated metadata is suspicious, not proof that two studies are identical.
    return 'metadata:'+json_hash(record)


def audit_result(result, issues=()):
    total=reported_total(result.get('total_hits'))
    records=result['records']
    identities=[record_identity(r) for r in records]
    duplicates=len(identities)-len(set(identities))
    problems=list(dict.fromkeys(issues))
    if duplicates:problems.append('repeated_record_identity')
    if len(records)!=total:problems.append('retrieved_count_differs_from_total')
    result['retrieved']=len(records)
    result['complete']=not problems
    result['coverage']={'schema':'retrieval-coverage-v1','reported_total':total,
        'retrieved_rows':len(records),'distinct_record_identities':len(set(identities)),
        'repeated_rows':duplicates,'issues':problems,
        'assurance':'response_accounting_only_not_search_strategy_validation'}
    return result


def missing_count(result):
    issues=result.get('coverage',{}).get('issues',[])
    if any(i not in ('retrieved_count_differs_from_total','source_declared_incomplete') for i in issues):
        return None
    total=result.get('total_hits')
    return total-len(result['records']) if type(total) is int else None
