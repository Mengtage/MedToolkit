"""Explicit, reversible transformations on analysis copies only."""
from datetime import date, datetime, time
import numpy as np
import numbers
import json
import pandas as pd

from .analysis_data import ISSUE_PREFIX
EXCEL_PENDING_RULES = ('excel_pending_missing', 'excel_pending_value')


def _repair_step(frame, rules):
    result = frame.copy(deep=True)
    changes = []
    for column, rule in rules.items():
        spec = rule if isinstance(rule, dict) else {'kind': rule}
        rule = spec.get('kind')
        if column not in result or rule not in ('trim', 'numeric', 'numeric_invalid_missing', 'mapping', 'date', 'time', 'structural', *EXCEL_PENDING_RULES):
            raise ValueError('未知字段或修正规则')
        if rule == 'excel_pending_value' and (type(spec.get('value')) not in (str, int, float, bool)
                                              or (isinstance(spec.get('value'), float) and not np.isfinite(spec['value']))):
            raise ValueError('请明确指定值（文本、数值或布尔），不能为空')
        if rule in ('date','time') and not isinstance(spec.get('format'),str):
            raise ValueError('请明确日期/时间格式')
        if rule == 'structural' and (type(spec.get('code')) not in (str,int,float) or (isinstance(spec.get('code'),str) and not spec['code'].strip())):
            raise ValueError('请明确不适用编码，不能以空白自动判断')
        if rule == 'mapping':
            pairs=spec.get('pairs')
            if not isinstance(pairs,list) or not pairs or any(not isinstance(v,list) or len(v)!=2 or any(type(x) not in (str,int,float,bool,type(None)) for x in v) for v in pairs):
                raise ValueError('编码映射须提供原值与新值的列表')
        values = result[column].astype(object)
        changed = invalid = 0
        output = []
        failures = []
        for position, value in enumerate(values):
            new = value
            if not pd.isna(value):
                if isinstance(value,str) and value.startswith('【结构性不适用】'):
                    output.append(value);continue
                if rule == 'structural':
                    code=spec['code']
                    if (type(value)==type(code) or isinstance(value,numbers.Real) and isinstance(code,numbers.Real) and not isinstance(value,bool)) and value==code:
                        new='【结构性不适用】'+json.dumps(value,ensure_ascii=False,allow_nan=False)
                elif rule in EXCEL_PENDING_RULES:
                    if isinstance(value, str) and value.startswith(ISSUE_PREFIX):
                        new = np.nan if rule == 'excel_pending_missing' else spec['value']
                elif rule == 'trim':
                    if isinstance(value, str):
                        new = value.strip()
                elif rule == 'mapping':
                    for old, mapped in pairs:
                        if ((type(value) == type(old)) or (isinstance(value,numbers.Real) and isinstance(old,numbers.Real) and not isinstance(value,bool) and not isinstance(old,bool))) and value == old:
                            new = mapped
                            break
                elif rule in ('date', 'time'):
                    try:
                        if rule == 'time' and isinstance(value,time):new=value
                        elif rule=='date' and isinstance(value,(date,datetime)):new=value
                        elif isinstance(value,str):
                            parsed=datetime.strptime(value,spec['format'])
                            new=parsed.time() if rule=='time' else parsed
                        else:raise ValueError()
                    except (ValueError,TypeError):
                        invalid+=1
                        failures.append({'row':position+2,'value':str(value),'reason':'不符合指定日期/时间格式'})
                else:
                    try:
                        if isinstance(value, (date, datetime, np.datetime64, bool)):
                            raise ValueError()
                        new = float(value.strip() if isinstance(value, str) else value)
                        if not np.isfinite(new):
                            raise ValueError()
                    except (ValueError, TypeError, OverflowError):
                        invalid += 1
                        failures.append({'row':position+2,'value':str(value),'reason':'不能转换为有限数值'})
                        new = np.nan if rule == 'numeric_invalid_missing' else value
                changed += int(type(new) != type(value) or (pd.isna(new) != pd.isna(value)) or (not pd.isna(new) and new != value))
            output.append(new)
        result[column] = pd.Series(output, index=result.index, dtype=object)
        changes.append(dict(variable=column, changed=changed, invalid=invalid, failures=failures,
                            blocked=invalid > 0 and rule in ('numeric','date','time')))
    return result, changes


def repair(frame, rules):
    result = frame.copy(deep=True)
    changes = []
    for column, steps in rules.items():
        steps = [steps] if isinstance(steps, str) else steps
        if not isinstance(steps, list):
            raise ValueError('修正规则必须是步骤列表')
        for index, rule in enumerate(steps):
            before = result[column].copy()
            result, report = _repair_step(result, {column: rule})
            entry = report[0]
            entry['step'] = index + 1
            entry['rule'] = rule
            entry['examples'] = [{'row': i + 2, 'before': str(a), 'after': str(b)} for i, (a, b) in enumerate(zip(before, result[column])) if type(a) != type(b) or str(a) != str(b)][:20]
            changes.extend(report)
    return result, changes
