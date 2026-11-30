"""Versioned result files. Legacy results without dependencies are unverified."""
import hashlib
import json
import os
from pathlib import Path
import uuid
from functools import lru_cache
from importlib.metadata import version, PackageNotFoundError
from datetime import datetime, timezone


@lru_cache(maxsize=1)
def package_versions():
    result = {}
    for name in ('numpy', 'pandas', 'scipy', 'scikit-learn', 'statsmodels', 'pyreadstat', 'openpyxl', 'xlrd', 'flask'):
        try: result[name] = version(name)
        except PackageNotFoundError: result[name] = 'not-installed'
    return result


def program_revision():
    root = Path(__file__).resolve().parents[2]
    digest = hashlib.sha256()
    for path in sorted(list((root / 'src').rglob('*.py')) + list((root / 'src').rglob('*.R')) + list((root / 'templates').rglob('*.html')) + list((root / 'static/js').rglob('*.js')) + [root / 'app.py']):
        digest.update(str(path.relative_to(root)).encode())
        digest.update(path.read_bytes())
    digest.update(json.dumps(package_versions(), sort_keys=True).encode())
    return digest.hexdigest()


def revision(folder):
    folder = Path(folder)
    hashes = {"program": program_revision()}
    for name in ('data.pkl', 'source_data.pkl', 'import_metadata.json', 'variable_types.json', 'result_missing_policy.json', 'result_repair_rules.json'):
        path = folder / name
        if path.exists():
            content = path.read_bytes()
            if name.endswith('.json'):
                content = json.dumps(json.loads(content), sort_keys=True, ensure_ascii=False).encode()
        else:
            content = b'{}' if name in ('result_missing_policy.json', 'result_repair_rules.json') else b''
        hashes[name] = hashlib.sha256(content).hexdigest()
    return hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()


def atomic_json(path, value):
    path = Path(path)
    temp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        temp.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, default=str), encoding='utf-8')
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def save(folder, name, data, dependency, configuration=None, started_at=None):
    folder = Path(folder)
    run_id = uuid.uuid4().hex
    record = dict(schema_version=2, run_id=run_id, result_name=name,
                  configuration=configuration or {}, started_at=started_at, program_revision=program_revision(),
                  outcome='failed' if isinstance(data, dict) and (data.get('success') is False or 'error' in data) else 'succeeded',
                  dependency_revision=dependency, created_at=datetime.now(timezone.utc).isoformat(), result=data)
    record['input_snapshot_id'] = None
    if (folder/'data.pkl').exists() and dependency == revision(folder):
        from .cleaning_history import checkpoint
        record['input_snapshot_id'] = checkpoint(folder,'分析输入 '+name+' '+run_id[:8])
    record['parent_runs'] = data.get('parent_runs', {}) if isinstance(data,dict) else {}
    record['dataset_hashes'] = data.get('dataset_hashes', {}) if name in ('mice_results', 'mice_regression', 'survival') else {}
    runs = folder / 'analysis_runs'
    runs.mkdir(exist_ok=True)
    atomic_json(runs / (run_id + '.json'), record)
    atomic_json(folder / ('result_' + name + '.json'), data)
    atomic_json(folder / ('result_' + name + '.meta.json'), {k:v for k,v in record.items() if k != 'result'})
    return record


def status(folder, name):
    folder = Path(folder)
    path = folder / ('result_' + name + '.json')
    if not path.exists():
        return dict(result_name=name, state='absent')
    meta = folder / ('result_' + name + '.meta.json')
    if not meta.exists():
        return dict(result_name=name, state='unverified')
    record = json.loads(meta.read_text())
    if record['dependency_revision'] != revision(folder):
        record['state'] = 'stale'
    elif record.get('outcome') == 'failed':
        record['state'] = 'failed'
    else:
        record['state'] = 'current'
    if record['state'] == 'current':
        for filename, expected in record.get('dataset_hashes', {}).items():
            artifact = folder / filename
            if not artifact.exists() or hashlib.sha256(artifact.read_bytes()).hexdigest() != expected:
                record['state'] = 'stale'
        for parent, run_id in record.get('parent_runs', {}).items():
            if parent != 'mice_results':
                record['state'] = 'unverified'
                continue
            parent_status = status(folder, parent)
            if parent_status.get('run_id') != run_id or parent_status['state'] != 'current':
                record['state'] = 'stale'
    return record


def statuses(folder):
    return [status(folder, p.name[7:-5]) for p in sorted(Path(folder).glob('result_*.json'))
            if not p.name.endswith('.meta.json') and p.name not in ('result_missing_policy.json', 'result_repair_rules.json')]
