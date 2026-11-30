"""Analysis-only coercion; source observations and missingness remain unchanged."""
from datetime import date, datetime
import numbers
import numpy as np
import pandas as pd

ISSUE_PREFIX = '【Excel待处理:'
TEXT_KEEP = 'text_keep'  # Free text kept as-is: mixed storage is expected, not an error.


class AnalysisTypeConflict(ValueError):
    """Ambiguous storage types must not silently redefine clinical categories."""
    def __init__(self, issues):
        self.issues = issues
        names = '、'.join(issue['variable'] for issue in issues[:5])
        suffix = '等' if len(issues) > 5 else ''
        super().__init__(f'{len(issues)}列存在混合存储（{names}{suffix}）；请在数据字典确认类型（如按文本保留）或调整本次分析字段。未自动拆分类别。')


def prepare_analysis(df, types):
    result = df.copy()
    notes = []
    conflicts = []
    for col in result.columns:
        kind = types.get(col, 'text')
        if col not in result: continue
        values = result[col].dropna()
        if any(isinstance(v,str) and v.startswith('【结构性不适用】') for v in values):
            raise ValueError(f'{col}：含结构性不适用单元格；当前模型尚不支持逐单元格适用范围，请排除此变量或先按研究设计构建适用人群，不能当普通缺失插补')
        unresolved = result[col].map(lambda v: isinstance(v,str) and v.startswith(ISSUE_PREFIX))
        if unresolved.any():
            positions = [i+2 for i,flag in enumerate(unresolved) if flag]
            raise ValueError(f'{col}：含{int(unresolved.sum())}个Excel待处理单元格，工作表行号{positions[:10]}；请修正公式/错误值或明确设置本列清洗规则，未当作普通缺失')
        if kind in ('numeric_continuous', 'numeric_discrete'):
            if any(isinstance(v, (date, datetime, np.datetime64)) for v in values):
                raise ValueError(f'{col}：数值变量含日期，请修正源数据或改为分类；不会把日期转换为时间戳参与统计')
            try:
                result[col] = pd.to_numeric(result[col], errors='raise').astype(float)
            except (TypeError, ValueError) as error:
                raise ValueError(f'{col}：数值变量含非数值内容，请检查变量类型或源数据') from error
            if np.isinf(result[col].to_numpy()).any():
                raise ValueError(f'{col}：含无穷值，请修正源数据')
        elif kind == TEXT_KEEP:
            result[col] = result[col].map(lambda v: v if pd.isna(v) else str(v))
            continue
        else:
            def family(v):
                if isinstance(v, (date, datetime, np.datetime64)): return '日期'
                if isinstance(v, numbers.Number): return '数值'
                return '文本'
            if len({family(v) for v in values}) > 1:
                conflicts.append({'variable': col, 'families': sorted({family(v) for v in values}),
                                  'nonmissing_count': int(len(values))})
    if conflicts:
        raise AnalysisTypeConflict(conflicts)
    return result, notes


def formula_columns(formula, available):
    """Find source fields in Patsy factors without evaluating their expressions."""
    import ast
    from patsy import ModelDesc
    if not isinstance(formula, str):
        raise ValueError('公式必须是字符串')
    fields = set(available)
    selected = set()
    model = ModelDesc.from_formula(formula)
    for term in model.lhs_termlist + model.rhs_termlist:
        for factor in term.factors:
            tree = ast.parse(factor.code, mode='eval')
            for node in ast.walk(tree):
                if isinstance(node, ast.Name) and node.id in fields:
                    selected.add(node.id)
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'Q':
                    if len(node.args) != 1 or not isinstance(node.args[0], ast.Constant) or not isinstance(node.args[0].value, str):
                        raise ValueError('Q()变量名必须是固定字符串')
                    name = node.args[0].value
                    if name not in fields:
                        raise ValueError('公式变量不存在：' + name)
                    selected.add(name)
    if not selected:
        raise ValueError('公式未引用可用数据列')
    return [name for name in available if name in selected]
