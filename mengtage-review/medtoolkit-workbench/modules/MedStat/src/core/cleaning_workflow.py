"""Step-wise cleaning overview. Every function here reads data; nothing mutates source files.

The verdict for each column comes from prepare_analysis itself, so the overview never
blocks or permits more than the analysis endpoints do.
"""
from datetime import date, datetime, timezone
import json
import math
import numbers
from pathlib import Path
import numpy as np
import pandas as pd

from .analysis_data import prepare_analysis, AnalysisTypeConflict, ISSUE_PREFIX, TEXT_KEEP
from .result_store import atomic_json

STEPS = [
    dict(key='source', index=0, name='核对来源', help='确认文件、工作表、行列数与导入说明。做完的标准：确认“这就是我要分析的数据”。'),
    dict(key='dictionary', index=1, name='确认数据字典', help='逐变量确认类型。做完的标准：没有列因类型不明而无法分析。'),
    dict(key='overview', index=2, name='查看质量概览', help='一张按类别汇总的待处理清单，从问题直接到列、行、原值。'),
    dict(key='normalize', index=3, name='基础规范化', help='空白、编码映射、数值/日期/时间格式。做完的标准：必需修复项为 0。'),
    dict(key='missing', index=4, name='缺失语义', help='区分普通未知、未测量、不适用、公式错误；指定缺失码作用范围。做完的标准：Excel 待处理为 0。'),
    dict(key='consistency', index=5, name='一致性与评分审计', help='重复 ID、合理范围、跨字段逻辑、派生评分比对。'),
    dict(key='save', index=6, name='复检并保存分析副本', help='查看剩余问题的影响；规则导入导出、版本历史、清洗记录都在这一步。'),
    dict(key='analysis', index=7, name='分析', help='先按所选变量判断“可以分析了”，再去 TableOne、分组、分布诊断、MICE。'),
]
STEP_BY_KEY = {s['key']: s for s in STEPS}

# category -> (step, severity)
CATEGORIES = {
    'excel_pending': ('missing', 'required'),
    'numeric_conflict': ('dictionary', 'required'),
    'mixed_storage': ('dictionary', 'confirm'),
    'structural': ('missing', 'confirm'),
    'all_missing': ('missing', 'confirm'),
    'parse_failure': ('normalize', 'confirm'),
    'high_missing': ('overview', 'info'),
    'constant': ('overview', 'info'),
    'excluded': ('dictionary', 'info'),
}
CATEGORY_NAMES = {
    'excel_pending': 'Excel 待处理', 'numeric_conflict': '数值列含非数值', 'mixed_storage': '混合存储',
    'structural': '结构性不适用', 'all_missing': '全缺失', 'parse_failure': '解析失败',
    'high_missing': '高缺失率', 'constant': '常量列', 'excluded': '已排除',
}
SEVERITY_NAMES = {'required': '必需修复', 'confirm': '需要确认', 'info': '仅提示'}
HIGH_MISSING_PERCENT = 50


def _family(value):
    if isinstance(value, (date, datetime, np.datetime64)): return '日期'
    if isinstance(value, numbers.Number): return '数值'
    return '文本'


def _show(value):
    if value is None or (isinstance(value, float) and math.isnan(value)): return '（空）'
    if isinstance(value, (np.generic,)): value = value.item()
    if isinstance(value, (datetime, date)): return value.isoformat(sep=' ') if isinstance(value, datetime) else value.isoformat()
    text = str(value)
    return text if len(text) <= 40 else text[:40] + '…'


def _counts(values, limit):
    out = {}
    for v in values:
        key = _show(v)
        out[key] = out.get(key, 0) + 1
    return [dict(value=k, count=n) for k, n in sorted(out.items(), key=lambda kv: -kv[1])][:limit]


def column_check(frame, column, types, all_missing_is_problem=True):
    """Return None when the column is analysis-ready, else a dict with category and message.

    Without all_missing_is_problem the result mirrors prepare_analysis exactly (used for readiness).
    """
    try:
        prepare_analysis(frame[[column]], types)
    except AnalysisTypeConflict:
        return dict(category='mixed_storage', message='混合存储：数值、文本或日期同时出现')
    except ValueError as error:
        message = str(error)
        if ISSUE_PREFIX in message or 'Excel待处理' in message:
            category = 'excel_pending'
        elif '结构性不适用' in message:
            category = 'structural'
        else:
            category = 'numeric_conflict'
        return dict(category=category, message=message)
    if all_missing_is_problem and frame[column].isna().all():
        return dict(category='all_missing', message='全缺失，无法从本列估计分布')
    return None


def excel_pending_cells(frame, column, metadata):
    """Worksheet positions come from the import audit; unmatched markers fall back to DataFrame position + 2."""
    issues = [i for i in metadata.get('excel_cell_issues', [])
              if _column_at(metadata, i['source_column']) == column]
    by_row = {i['source_row']: i for i in issues}
    cells = []
    series = frame[column]
    for position, value in enumerate(series):
        if not (isinstance(value, str) and value.startswith(ISSUE_PREFIX)): continue
        issue = by_row.get(position + 2)
        if issue is not None and issue['marker'] == value:
            cells.append(dict(row=issue['source_row'], cell=issue['cell'], reason=issue['reason'],
                              formula=issue['original'], cached_value=issue['cached_value'], current=value, exact=True))
        else:
            cells.append(dict(row=position + 2, cell=None, reason=value[len(ISSUE_PREFIX):value.find('】')] or '未知',
                              formula=None, cached_value=None, current=value, exact=False))
    return cells


def _column_at(metadata, source_column):
    for f in metadata.get('fields', []):
        if f.get('source_column') == source_column: return f.get('column')
    return None


def build_overview(frame, types, metadata, repair_changes, policy, excluded, ui_state, versions=0):
    """frame: effective analysis copy (after rules and missing policy)."""
    items = {key: [] for key in CATEGORIES}
    for column in frame:
        problem = column_check(frame, column, types)
        values = frame[column].dropna()
        base = dict(variable=column, type=types.get(column, 'text'), nonmissing=int(len(values)))
        if column in excluded:
            items['excluded'].append(base)
            continue  # An excluded column is the user's decision; it no longer blocks anything.
        if problem:
            entry = {**base, **problem}
            if problem['category'] == 'excel_pending':
                cells = excel_pending_cells(frame, column, metadata)
                entry.update(count=len(cells), cells=cells[:50], cells_total=len(cells))
            elif problem['category'] == 'mixed_storage':
                families = {}
                for v in values: families.setdefault(_family(v), []).append(v)
                entry.update(families=sorted(families), samples={k: _counts(v, 3) for k, v in families.items()},
                             text_keep_suggested=types.get(column) != TEXT_KEEP)
            elif problem['category'] == 'numeric_conflict':
                entry.update(samples=_counts([v for v in values if not isinstance(v, numbers.Number)
                                              or isinstance(v, bool)], 5))
            elif problem['category'] == 'structural':
                marked = int(values.map(lambda v: isinstance(v, str) and v.startswith('【结构性不适用】')).sum())
                entry.update(count=marked, applicable=int(len(frame) - marked))
            items[problem['category']].append(entry)
            continue
        total = len(frame)
        if total and values.empty is False and values.nunique() <= 1:
            items['constant'].append({**base, 'sample': _show(values.iloc[0])})
        missing = int(frame[column].isna().sum())
        if total and missing / total * 100 >= HIGH_MISSING_PERCENT:
            items['high_missing'].append({**base, 'missing': missing, 'percent': round(missing / total * 100, 1)})
    for change in repair_changes:
        if change.get('invalid'):
            items['parse_failure'].append(dict(variable=change['variable'], step=change['step'], rule=change['rule'],
                                               count=change['invalid'], failures=change['failures'][:10]))
    issues = []
    for key, (step, severity) in CATEGORIES.items():
        if items[key]:
            issues.append(dict(id=key, name=CATEGORY_NAMES[key], step=step, severity=severity,
                               columns=len(items[key]), items=items[key]))
    required_by_step = {}; confirm_by_step = {}
    for issue in issues:
        target = required_by_step if issue['severity'] == 'required' else confirm_by_step
        if issue['severity'] != 'info': target[issue['step']] = target.get(issue['step'], 0) + issue['columns']
    confirmed = (ui_state or {}).get('confirmed', {})
    steps = []
    for spec in STEPS:
        required = required_by_step.get(spec['key'], 0); confirm = confirm_by_step.get(spec['key'], 0)
        done = spec['key'] in confirmed
        if spec['key'] == 'consistency': status = 'planned'
        elif required: status = 'blocked'
        elif confirm: status = 'review'
        elif done: status = 'done'
        else: status = 'ready'
        steps.append(dict(key=spec['key'], index=spec['index'], name=spec['name'], help=spec['help'],
                          required=required, confirm=confirm, confirmed=done, status=status,
                          versions=versions if spec['key'] == 'save' else None))
    return dict(steps=steps, issues=issues,
                totals={severity: sum(i['columns'] for i in issues if i['severity'] == severity)
                        for severity in ('required', 'confirm', 'info')},
                policy=policy)


def readiness(frame, types, columns, excluded):
    blockers = []
    for column in dict.fromkeys(columns):
        if column in excluded:
            blockers.append(dict(variable=column, category='excluded', step='dictionary',
                                 message='已在清洗页标记为排除；如需分析请先取消排除'))
            continue
        problem = column_check(frame, column, types, all_missing_is_problem=False)
        if problem:
            blockers.append(dict(variable=column, step=CATEGORIES[problem['category']][0], **problem))
    return dict(ready=not blockers, checked=len(set(columns)), blockers=blockers)


def template_suggestions(template, frame, types, policy, default_codes):
    """Suggestions only; nothing is applied until the user confirms each part."""
    if not isinstance(template, dict): raise ValueError('项目字典模板必须是 JSON 对象')
    text_columns = template.get('text_columns', [])
    if not isinstance(text_columns, list) or any(not isinstance(c, str) for c in text_columns):
        raise ValueError('text_columns 必须是变量名列表')
    suggestions = dict(text_columns=[], unmatched=[], na_tokens=[], placeholder_codes=[])
    for name in dict.fromkeys(text_columns):
        if name not in frame: suggestions['unmatched'].append(name); continue
        problem = column_check(frame, name, types)
        suggestions['text_columns'].append(dict(variable=name, current_type=types.get(name, 'text'),
                                                mixed=problem is not None and problem['category'] == 'mixed_storage',
                                                would_change=types.get(name) != TEXT_KEEP))
    def tokens(key):
        values = template.get(key, [])
        if not isinstance(values, list) or any(type(v) not in (str, int, float) for v in values):
            raise ValueError(f'{key} 必须是文本或数值列表')
        return list(dict.fromkeys(values))
    for token in tokens('na_tokens'):
        hits = []
        for column in frame:
            count = _token_count(frame[column], token)
            if not count: continue
            codes = policy.get(column, default_codes)
            if _token_in_codes(token, codes): continue
            hits.append(dict(variable=column, count=count))
        suggestions['na_tokens'].append(dict(token=token, columns=hits))
    for code in tokens('placeholder_codes'):
        hits = [dict(variable=column, count=n, type=types.get(column, 'text'))
                for column in frame for n in [_token_count(frame[column], code)] if n]
        suggestions['placeholder_codes'].append(dict(code=code, columns=hits))
    return suggestions


def _token_count(series, token):
    if isinstance(token, str):
        return int(series.map(lambda v: isinstance(v, str) and v.strip().casefold() == token.strip().casefold()).sum())
    return int(series.map(lambda v: isinstance(v, numbers.Real) and not isinstance(v, bool) and v == token).sum())


def _token_in_codes(token, codes):
    return any((isinstance(c, str) and isinstance(token, str) and c.strip().casefold() == token.strip().casefold())
               or (type(c) == type(token) and c == token) for c in codes)


# ---- Small workflow state files (not part of the analysis revision) ----

def load_excluded(folder):
    return _read(Path(folder) / 'result_excluded_columns.json', [])


def save_excluded(folder, columns):
    atomic_json(Path(folder) / 'result_excluded_columns.json', sorted(set(columns)))


def load_ui_state(folder):
    return _read(Path(folder) / 'cleaning_ui_state.json', {})


def save_ui_state(folder, state):
    atomic_json(Path(folder) / 'cleaning_ui_state.json', state)


def decisions(folder):
    return _read(Path(folder) / 'cleaning_decisions.json', [])


def record_decision(folder, step, action, columns, note=None, cells=None):
    path = Path(folder) / 'cleaning_decisions.json'
    entries = decisions(folder)
    entries.append(dict(time=datetime.now(timezone.utc).isoformat(), step=step, action=action,
                        columns=list(columns), note=(note or '').strip() or None, cells=cells or []))
    atomic_json(path, entries)
    return entries[-1]


def _read(path, default):
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else default
