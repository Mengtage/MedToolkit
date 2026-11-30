"""Immutable cleaning checkpoints; original source files are never rewritten."""
from contextlib import contextmanager
import json
import uuid
from pathlib import Path
from datetime import datetime, timezone
from .result_store import atomic_json

FILES = ('data.pkl', 'variable_types.json', 'result_missing_policy.json', 'result_repair_rules.json', 'result_excluded_columns.json')

def checkpoint(folder, label):
    root = Path(folder)
    key = uuid.uuid4().hex
    target = root / 'cleaning_history' / key
    target.mkdir(parents=True)
    for name in FILES:
        if (root / name).exists():
            (target / name).write_bytes((root / name).read_bytes())
    atomic_json(target / 'info.json', {'id': key, 'label': label, 'created_at': datetime.now(timezone.utc).isoformat()})
    return key

def entries(folder):
    return sorted([json.loads(p.read_text()) for p in (Path(folder)/'cleaning_history').glob('*/info.json')], key=lambda v:v['created_at'], reverse=True)

def _restore_files(folder, key):
    if not isinstance(key,str) or len(key)!=32 or any(c not in '0123456789abcdef' for c in key):
        raise ValueError('无效历史版本')
    root=Path(folder); target=root/'cleaning_history'/key
    if not (target/'info.json').exists():raise ValueError('历史版本不存在')
    for name in FILES:
        source=target/name
        if source.exists():
            temporary=root/(name+'.restore')
            temporary.write_bytes(source.read_bytes());temporary.replace(root/name)
        else:(root/name).unlink(missing_ok=True)

def recover(folder):
    marker=Path(folder)/'.cleaning_pending.json'
    if not marker.exists():return False
    pending=json.loads(marker.read_text())
    _restore_files(folder,pending['backup'])
    marker.unlink()
    checkpoint(folder,'恢复中断前的清洗状态')
    return True

@contextmanager
def transaction(folder,label):
    # Caller holds the dataset lock for the complete request.
    recover(folder)
    backup=checkpoint(folder,label+'之前')
    marker=Path(folder)/'.cleaning_pending.json'
    atomic_json(marker,{'backup':backup,'operation':label})
    try:
        yield
        checkpoint(folder,label+'之后')
        marker.unlink()
    except BaseException:
        _restore_files(folder,backup)
        marker.unlink(missing_ok=True)
        raise

def restore(folder,key):
    # Validate before creating a transaction/checkpoint.
    if not isinstance(key,str) or len(key)!=32 or any(c not in '0123456789abcdef' for c in key):raise ValueError('无效历史版本')
    if not (Path(folder)/'cleaning_history'/key/'info.json').exists():raise ValueError('历史版本不存在')
    with transaction(folder,'恢复版本 '+key[:8]):
        _restore_files(folder,key)
