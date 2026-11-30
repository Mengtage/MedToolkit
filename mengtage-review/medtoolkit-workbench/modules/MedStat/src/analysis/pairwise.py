"""All pairwise independent-group mean comparisons, one declared family."""
from itertools import combinations
import numpy as np
import pandas as pd
from scipy import stats
from statsmodels.stats.multitest import multipletests
from statsmodels.stats.multicomp import pairwise_tukeyhsd
from importlib.metadata import version


def compare(df, outcome, group, method='welch_holm', alpha=.05):
    if outcome == group or outcome not in df or group not in df:
        raise ValueError('请选择不同且有效的结局和分组变量')
    if method not in ('welch_holm','welch_bonferroni','welch_fdr_bh','tukey'):
        raise ValueError('不支持的两两比较方法')
    if isinstance(alpha,bool) or not isinstance(alpha,(float,int)) or not 0 < alpha < 1:
        raise ValueError('alpha必须在0与1之间')
    data=df[[outcome,group]].dropna()
    values=pd.to_numeric(data[outcome],errors='raise').to_numpy(dtype=float)
    if not np.isfinite(values).all():raise ValueError('结局包含非有限数值')
    # Do not stringify/merge heterogeneous clinical group codes automatically.
    if len({type(v) for v in data[group]}) > 1:raise ValueError('分组编码类型混杂，请先确认分类映射')
    labels=list(pd.unique(data[group]));codes=pd.Categorical(data[group],categories=labels).codes
    if len(labels)<2:raise ValueError('至少需要两个有效组')
    groups=[values[codes==i] for i in range(len(labels))]
    if any(len(x)<2 for x in groups):raise ValueError('每个组至少需要两个观测')
    pairs=list(combinations(range(len(labels)),2));rows=[]
    if method=='tukey':
        fit=pairwise_tukeyhsd(values,codes,alpha=alpha)
        for k,(i,j) in enumerate(pairs):
            rows.append(dict(group1=str(labels[i]),group2=str(labels[j]),n1=len(groups[i]),n2=len(groups[j]),
                             mean_difference=float(fit.meandiffs[k]),p_raw=None,p_adjusted=float(fit.pvalues[k]),
                             ci_lower=float(fit.confint[k,0]),ci_upper=float(fit.confint[k,1]),reject=bool(fit.reject[k])))
        interval='Tukey simultaneous confidence intervals'
    else:
        for i,j in pairs:
            a,b=groups[i],groups[j]
            result=stats.ttest_ind(b,a,equal_var=False)
            ci=result.confidence_interval(confidence_level=1-alpha)
            rows.append(dict(group1=str(labels[i]),group2=str(labels[j]),n1=len(a),n2=len(b),
                             mean_difference=float(b.mean()-a.mean()),p_raw=float(result.pvalue),
                             ci_lower=float(ci.low),ci_upper=float(ci.high)))
        if not all(np.isfinite(r['p_raw']) for r in rows):raise ValueError('存在不可估计比较，未输出部分校正结果')
        reject,adjusted,_,_=multipletests([r['p_raw'] for r in rows],alpha=alpha,method=method.removeprefix('welch_'))
        for r,p,decision in zip(rows,adjusted,reject):r.update(p_adjusted=float(p),reject=bool(decision))
        interval='Unadjusted pairwise confidence intervals; P values adjusted across all listed pairs'
    if any(not np.isfinite(r[k]) for r in rows for k in ('mean_difference','p_adjusted','ci_lower','ci_upper')):
        raise ValueError('比较产生不可估计统计量，未输出推断')
    return dict(method=method,alpha=alpha,family='all pairs of this outcome and grouping variable',
                difference_direction='group2 minus group1',ci_scope=interval,n_used=len(data),n_dropped=len(df)-len(data),
                comparisons=rows,n_comparisons=len(rows),packages={'scipy':version('scipy'),'statsmodels':version('statsmodels')})
