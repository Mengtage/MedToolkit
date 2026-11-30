"""Offline integrity audit and review worksheet; never writes human decisions."""
import argparse
import csv
import json
from pathlib import Path
from .provisional_screening import validate


def audit_run(source):
    source = Path(source)
    payload = json.loads((source / 'input.json').read_text())
    records = payload['records']
    lookup = {r['report_id']: r for r in records}
    if len(lookup) != len(records):
        raise ValueError('Duplicate input report IDs')
    protocol = payload['protocol']
    accepted, errors = {}, []
    occurrences = {}
    for path in sorted(source.glob('batch-*.json')):
        try:
            batch = json.loads(path.read_text())
            rows = batch['assessments']
            ids = [r['report_id'] for r in rows]
            for rid in ids:
                occurrences[rid] = occurrences.get(rid, 0) + 1
            expected = validate({'assessments': rows}, [lookup[rid] for rid in ids], protocol)
            if batch['decisions'] != expected:
                raise ValueError('Stored decisions differ from criterion-derived decisions')
            for row, decision in zip(rows, expected):
                accepted[row['report_id']] = (row, decision)
        except (ValueError, KeyError, TypeError) as exc:
            errors.append({'file': path.name, 'error_type': type(exc).__name__, 'message': str(exc)})
    duplicates = sorted(rid for rid, count in occurrences.items() if count > 1)
    for rid in duplicates:
        accepted.pop(rid, None)
    retry_ids = [rid for rid in lookup if rid not in accepted]
    worksheet = []
    for rid, record in lookup.items():
        if rid not in accepted:
            continue
        assessment, decision = accepted[rid]
        for cid, check in assessment['criteria'].items():
            worksheet.append({'report_id': rid, 'title': record['title'],
                'abstract': record.get('abstract', ''), 'criterion_id': cid,
                'criterion': protocol['criteria'][cid], 'ai_status': check['status'],
                'ai_reason': check['reason'], 'source_field': check['field'],
                'source_quote': check['quote'], 'ai_decision': decision['decision'],
                'human_status': '', 'human_reason': '', 'reviewer': ''})
    summary = {'requested': len(records), 'integrity_validated': len(accepted),
               'retry_ids': retry_ids, 'duplicate_ids': duplicates, 'batch_errors': errors,
               'technical_status': 'pass' if not retry_ids and not errors and not duplicates else 'incomplete',
               'human_reviewed': False, 'semantic_accuracy_evaluated': False}
    return summary, worksheet


def export_audit(source, output):
    summary, rows = audit_run(source)
    output = Path(output)
    # Refuse to overwrite any review work, including a previous blank worksheet.
    output.mkdir(parents=True, exist_ok=False)
    (output / 'audit.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2))
    (output / 'retry-ids.json').write_text(json.dumps(summary['retry_ids'], indent=2))
    if rows:
        with (output / 'review-worksheet.csv').open('w', newline='', encoding='utf-8-sig') as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            # Prevent spreadsheet formula evaluation of source/model text.
            writer.writerows({k: "'" + v if isinstance(v, str) and v.lstrip().startswith(('=', '+', '-', '@')) else v
                              for k, v in row.items()} for row in rows)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    summary = export_audit(args.source, args.output)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary['technical_status'] == 'pass' else 1


if __name__ == '__main__':
    raise SystemExit(main())
