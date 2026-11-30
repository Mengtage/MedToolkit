"""Explicit, typed R mice bridge. Not yet wired to the public HTTP endpoints."""
import json
import math
import numbers
import os
from pathlib import Path
import subprocess

import pandas as pd

MISSING_TOKENS = frozenset({'', 'na', 'n/a', 'n.a.', 'nan', 'null', 'missing', '缺失'})


def build_request(frame, types, methods, predictors, *, levels=None, m=5, maxit=10, seed=42,
                  missing_tokens=MISSING_TOKENS):
    """Only selected targets/predictors are sent. No inference from column names."""
    if frame.columns.duplicated().any() or frame.empty:
        raise ValueError('数据为空或存在重复列名')
    for name, value, low, high in [('m', m, 2, 100), ('maxit', maxit, 1, 1000), ('seed', seed, 0, 2147483647)]:
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f'{name}超出允许范围')
    if not methods or set(methods) != set(predictors):
        raise ValueError('必须明确指定插补目标、方法及每个目标的预测变量')
    selected = list(methods)
    for target, variables in predictors.items():
        if not isinstance(variables, list) or not variables or len(set(variables)) != len(variables) or target in variables:
            raise ValueError('预测变量必须非空、不重复且不包含目标本身')
        selected.extend(v for v in variables if v not in selected)
    if any(v not in frame or not isinstance(v, str) for v in selected):
        raise ValueError('所选字段不存在或名称不是字符串')
    mapping = {v: f'v{i:04d}' for i, v in enumerate(selected)}
    columns = []
    levels = levels or {}
    tokens = {str(t).strip().casefold() for t in missing_tokens}
    def missing(v):
        return (isinstance(v, str) and v.strip().casefold() in tokens) or bool(pd.isna(v))
    def key(v):
        if isinstance(v, bool): return ('bool', bool(v))
        if isinstance(v, numbers.Real) and math.isfinite(float(v)): return ('number', float(v))
        if isinstance(v, str): return ('string', v.strip())
        raise ValueError('分类值包含不支持的类型；请先处理日期或混合格式')
    for name in selected:
        raw = [None if missing(v) else v for v in frame[name]]
        observed = [v for v in raw if v is not None]
        if not observed:
            raise ValueError(f'全缺失列无法估计：{name}')
        kind = types.get(name)
        schema = {'id': mapping[name], 'name': name, 'type': kind, 'method': methods.get(name, '')}
        if kind == 'numeric':
            values = []
            for v in raw:
                if v is None: values.append(None); continue
                if isinstance(v, bool) or not isinstance(v, (str, numbers.Real)):
                    raise ValueError(f'数值字段含非法类型：{name}')
                try: number = float(v)
                except (ValueError, TypeError): raise ValueError(f'数值字段含非数值内容：{name}') from None
                if not math.isfinite(number): raise ValueError(f'数值字段含非有限值：{name}')
                values.append(number)
            allowed = {'pmm', 'norm'}
        elif kind in ('categorical', 'ordered'):
            keys = [key(v) for v in observed]
            if len({k[0] for k in keys}) != 1:
                raise ValueError(f'分类字段含混合存储类型：{name}')
            if kind == 'ordered' and name not in levels:
                raise ValueError(f'有序分类必须明确水平顺序：{name}')
            categories = [key(v) for v in levels[name]] if name in levels else list(dict.fromkeys(keys))
            if len(set(categories)) != len(categories) or len(categories) < 2 or set(categories) != set(keys):
                raise ValueError(f'分类水平必须唯一且与已观测水平一致：{name}')
            codes = {v: f'L{i:04d}' for i, v in enumerate(categories)}
            schema['levels'] = list(codes.values())
            schema['level_labels'] = [{'storage_type': k[0], 'value': k[1]} for k in categories]
            values = [None if v is None else codes[key(v)] for v in raw]
            allowed = {'polr'} if kind == 'ordered' else ({'logreg'} if len(categories) == 2 else {'polyreg'})
        else:
            raise ValueError(f'必须明确字段类型：{name}')
        if name in methods:
            if methods[name] not in allowed: raise ValueError(f'插补方法与字段类型不匹配：{name}')
            if None not in values: raise ValueError(f'目标字段没有缺失：{name}')
            if len(set(v for v in values if v is not None)) < 2: raise ValueError(f'目标字段没有可估计变异：{name}')
        elif None in values:
            raise ValueError(f'预测字段也有缺失，须明确其插补方法：{name}')
        schema['values'] = values
        schema['missing_count'] = sum(v is None for v in values)
        columns.append(schema)
    return {'schema_version': 1, 'n': len(frame), 'm': m, 'maxit': maxit, 'seed': seed,
            'normalization': {'missing_tokens': sorted(tokens), 'trim_category_labels': True,
                              'numeric_text_conversion': 'strict_finite_float'},
            'columns': columns, 'predictors': {mapping[k]: [mapping[v] for v in vals] for k, vals in predictors.items()}}


def run_mice(request, output, rscript, *, timeout=180):
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    (output / 'request.json').write_text(json.dumps(request, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    env = os.environ.copy()
    for k in ('R_HOME', 'R_LIBS', 'R_LIBS_USER', 'R_LIBS_SITE', 'R_ENVIRON', 'R_PROFILE'):
        env.pop(k, None)
    env['R_LIBS_USER'] = str(output / 'unused-user-library')
    script = output / 'worker.R'
    script.write_bytes(Path(__file__).with_name('r_mice_worker.R').read_bytes())
    proc = subprocess.run([str(Path(rscript).resolve()), '--vanilla', str(script), str(output)],
                          cwd=output, env=env, capture_output=True, text=True, timeout=timeout)
    (output / 'stdout.log').write_text(proc.stdout)
    (output / 'stderr.log').write_text(proc.stderr)
    if proc.returncode:
        raise RuntimeError('R插补失败；诊断已保存在运行目录，未回退到其他引擎')
    def reject(value): raise ValueError(f'非法JSON常量：{value}')
    result = json.loads((output / 'result.json').read_text(), parse_constant=reject)
    if len(result['completed']) != request['m']: raise ValueError('R返回插补份数不符')
    for data in result['completed']:
        if set(data) != {c['id'] for c in request['columns']}: raise ValueError('R返回字段不符')
        for col in request['columns']:
            values = data[col['id']]
            if len(values) != request['n']: raise ValueError('R返回行数不符')
            for before, after in zip(col['values'], values):
                if after is None or (before is not None and before != after): raise ValueError('R返回值缺失或改动已观测值')
                if col['type'] == 'numeric':
                    if isinstance(after, bool) or not isinstance(after, (int, float)) or not math.isfinite(after): raise ValueError('R返回非法数值')
                elif after not in col['levels']: raise ValueError('R返回未知分类水平')
    return result


def calibration_status(methods):
    if 'pmm' in methods.values():
        return ('experimental_pmm_undercoverage_observed',
                'mice 3.19.0的特定模拟（n=200、单个正态连续结局MAR缺失、200次重复）中，PMM斜率95%区间覆盖率86%；不能视为普遍校准通过')
    return ('limited_calibration',
            'R数值接口已验证；正态插补仅在单个连续缺失字段的限定模拟中检验过，不能推广到所有数据和模型')


def pooled_ols(parent, folder, output, rscript, outcome, predictors, *, timeout=180):
    """Fit identical numeric OLS models to verified R mids, then call mice::pool."""
    import hashlib
    folder, output = Path(folder).resolve(), Path(output).resolve()
    if (not isinstance(outcome, str) or not isinstance(predictors, list) or not predictors
            or any(not isinstance(v, str) for v in predictors)
            or len(set([outcome] + predictors)) != len(predictors) + 1):
        raise ValueError('请指定不重复的结局与自变量')
    def verified(suffix):
        artifacts = [a for a in parent['artifacts'] if a['path'].endswith('/' + suffix)]
        if len(artifacts) != 1: raise ValueError('R父运行文件清单不完整')
        artifact = artifacts[0]
        path = (folder / artifact['path']).resolve()
        if not path.is_relative_to(folder): raise ValueError('父运行文件路径无效')
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != artifact['sha256']: raise ValueError('R父运行文件已改变')
        return raw
    payload = json.loads(verified('request.json'))
    columns = {c['name']: c for c in payload['columns']}
    if any(c not in columns or columns[c]['type'] != 'numeric' for c in [outcome] + predictors):
        raise ValueError('当前R回归合并仅支持已纳入插补模型的数值字段')
    mids = verified('imputations.rds')
    output.mkdir(parents=True, exist_ok=False)
    (output / 'parent_imputations.rds').write_bytes(mids)
    model = {'outcome': columns[outcome]['id'], 'predictors': [columns[c]['id'] for c in predictors],
             'display_outcome': outcome, 'display_predictors': predictors}
    (output / 'model.json').write_text(json.dumps(model,ensure_ascii=False),encoding='utf-8')
    worker = output / 'worker.R'
    worker.write_bytes(Path(__file__).with_name('r_mice_pool.R').read_bytes())
    env = os.environ.copy()
    for key in ('R_HOME','R_LIBS','R_LIBS_USER','R_LIBS_SITE','R_ENVIRON','R_PROFILE'): env.pop(key,None)
    env['R_LIBS_USER'] = str(output/'unused-user-library')
    proc = subprocess.run([str(Path(rscript).resolve()),'--vanilla',str(worker),str(output)],cwd=output,
                          env=env,capture_output=True,text=True,timeout=timeout)
    (output/'stdout.log').write_text(proc.stdout)
    (output/'stderr.log').write_text(proc.stderr)
    if proc.returncode: raise ValueError('R逐份回归或合并失败；请检查样本量、共线性和运行诊断，未合并部分成功模型')
    def reject(v): raise ValueError('R返回非法JSON数值')
    result = json.loads((output/'result.json').read_text(),parse_constant=reject)
    names = {c['id']: c['name'] for c in columns.values()}
    rows = []
    for row, stat in zip(result['pooled'],result['summary']):
        if row['term'] != stat['term']: raise ValueError('R合并参数不一致')
        rows.append(dict(term=names.get(row['term'],row['term']),pooled_estimate=row['estimate'],
                         pooled_standard_error=stat['std.error'],ci_lower=stat['conf.low'],ci_upper=stat['conf.high'],
                         degrees_of_freedom=row['df'],p_value=stat['p.value'],fraction_missing_information=row['fmi'],
                         within_variance=row['ubar'],between_variance=row['b'],total_variance=row['t']))
    artifacts = [{'path':p.relative_to(folder).as_posix(),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
                 for p in sorted(output.iterdir()) if p.is_file()]
    status, note = calibration_status({c['name']:c['method'] for c in payload['columns']})
    return dict(engine='r_mice',model='R stats::lm + mice::pool',outcome=outcome,predictors=predictors,
                m=result['m'],n_obs=result['n_obs'],coefficients=rows,r_results=result,artifacts=artifacts,
                dataset_hashes={a['path']:a['sha256'] for a in artifacts},
                scope='数值加性OLS逐参数Rubin/Barnard–Rubin合并；不含联合检验',
                validation_status=status,validation_note=note)
