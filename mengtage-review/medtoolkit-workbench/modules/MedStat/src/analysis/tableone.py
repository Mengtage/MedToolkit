"""
TableOne 基线特征表模块
"""

import pandas as pd
import numpy as np
from scipy import stats


class TableOne:
    """
    基线特征表生成器
    """
    
    def __init__(self, df, variable_types, strata=None, summary="mean_sd", numeric_method="mean", pval=True, variable_options=None):
        """
        初始化TableOne
        
        Parameters:
        -----------
        df : pd.DataFrame
            输入数据
        variable_types : dict
            变量类型映射
        strata : str, optional
            分层变量名
        """
        try:
            from ..core.analysis_data import prepare_analysis
        except ImportError:  # Workbench's standalone file loader has no package context.
            import importlib.util
            from pathlib import Path
            spec = importlib.util.spec_from_file_location('medstat_analysis_data', Path(__file__).resolve().parents[1] / 'core' / 'analysis_data.py')
            helper = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(helper)
            prepare_analysis = helper.prepare_analysis
        self.df, self.data_notes = prepare_analysis(df, variable_types)
        self.variable_types = variable_types
        self.strata = strata
        if summary not in ('mean_sd', 'median_iqr') or numeric_method not in ('mean', 'rank'):
            raise ValueError('未知的描述方式或数值检验方法')
        if not isinstance(pval, bool):
            raise ValueError('pval必须为布尔值')
        self.summary = summary
        self.numeric_method = numeric_method
        self.pval = pval
        self.normality_results = {}
        self.table = None
        self.p_values = None
        
        self.numeric_vars = [col for col, t in self.variable_types.items()
                            if t in ['numeric_continuous', 'numeric_discrete']]
        self.categorical_vars = [col for col, t in self.variable_types.items()
                               if t in ['categorical', 'boolean']]
        
        if strata in self.numeric_vars:
            self.numeric_vars.remove(strata)
        if strata and strata in self.categorical_vars:
            self.categorical_vars.remove(strata)
    
        self.variable_options = {}
        if variable_options is not None and not isinstance(variable_options, dict):
            raise ValueError('逐变量配置必须为对象')
        for name, options in (variable_options or {}).items():
            if name not in self.numeric_vars or not isinstance(options, dict):
                raise ValueError(f'{name}：只允许为本次分析的数值变量配置方法')
            if set(options) - {'summary', 'numeric_method'}:
                raise ValueError(f'{name}：未知配置字段')
            resolved = {'summary': options.get('summary', self.summary),
                        'numeric_method': options.get('numeric_method', self.numeric_method)}
            if resolved['summary'] not in ('mean_sd','median_iqr') or resolved['numeric_method'] not in ('mean','rank'):
                raise ValueError(f'{name}：未知描述或检验方法')
            self.variable_options[name] = resolved

    def options_for(self, name):
        return self.variable_options.get(name, {'summary': self.summary, 'numeric_method': self.numeric_method})

    def generate(self):
        """
        生成基线特征表
        
        Returns:
        --------
        dict
            包含table和p值的完整结果
        """
        # Description and inference are explicitly configured, not normality-selected.
        
        results = []
        
        for var in self.numeric_vars:
            results.extend(self._process_numeric(var))
        
        for var in self.categorical_vars:
            results.extend(self._process_categorical(var))
        
        self.table = pd.DataFrame(results).reindex(columns=['variable','group','type','n','mean','sd','median','q25','q75','display','level','percent','n_valid','n_missing','percentage_denominator'])
        self.p_values = []
        if self.pval:
            self._calculate_pvalues()
        
        return {
            'table': self.table,
            'p_values': self.p_values,
            'normality': self.normality_results,
            'strata': self.strata,
            'configuration': {'summary': self.summary, 'numeric_method': self.numeric_method, 'pval': self.pval, 'variable_options': self.variable_options,
                              'resolved_variables': {name: self.options_for(name) for name in self.numeric_vars}}
        }
    
    def _process_numeric(self, var):
        """
        处理数值变量
        """
        results = []
        
        if self.strata and self.strata in self.df.columns:
            grouped = self.df.groupby(self.strata, sort=False, observed=True)[var]
            for group_name, group_data in grouped:
                vals = group_data.dropna()
                if len(vals) > 0:
                    use_mean = self.options_for(var)['summary'] == 'mean_sd'
                    
                    if use_mean:
                        display = f"{np.mean(vals):.2f} ({format(np.std(vals, ddof=1), '.2f') if len(vals)>1 else '不可估计'})"
                    else:
                        display = f"{np.median(vals):.2f} [{np.percentile(vals, 25):.2f}, {np.percentile(vals, 75):.2f}]"
                    
                    results.append({
                        'variable': var,
                        'group': str(group_name),
                        'type': 'numeric',
                        'n': len(vals),
                        'mean': float(np.mean(vals)),
                        'sd': float(np.std(vals, ddof=1)) if len(vals) > 1 else None,
                        'median': float(np.median(vals)),
                        'q25': float(np.percentile(vals, 25)),
                        'q75': float(np.percentile(vals, 75)),
                        'display': display
                    })
        else:
            vals = self.df[var].dropna()
            if len(vals) > 0:
                use_mean = self.options_for(var)['summary'] == 'mean_sd'
                
                if use_mean:
                    display = f"{np.mean(vals):.2f} ({format(np.std(vals, ddof=1), '.2f') if len(vals)>1 else '不可估计'})"
                else:
                    display = f"{np.median(vals):.2f} [{np.percentile(vals, 25):.2f}, {np.percentile(vals, 75):.2f}]"
                
                results.append({
                    'variable': var,
                    'group': 'Overall',
                    'type': 'numeric',
                    'n': len(vals),
                    'mean': float(np.mean(vals)),
                    'sd': float(np.std(vals, ddof=1)) if len(vals) > 1 else None,
                    'median': float(np.median(vals)),
                    'q25': float(np.percentile(vals, 25)),
                    'q75': float(np.percentile(vals, 75)),
                    'display': display
                })
        
        return results
    
    def _process_categorical(self, var):
        """
        处理分类变量
        """
        results = []
        if self.strata and self.strata in self.df.columns:
            groups = [(str(g), self.df.loc[self.df[self.strata] == g, var])
                      for g in self.df[self.strata].dropna().unique()]
        else:
            groups = [('Overall', self.df[var])]
        levels = self.df[var].dropna().unique()
        for group_name, values in groups:
            valid = values.dropna()
            denominator = len(valid)
            missing = int(values.isna().sum())
            counts = valid.value_counts()
            for level in levels:
                n = int(counts.get(level, 0))
                pct = round(n / denominator * 100, 1) if denominator else None
                results.append({'variable': var, 'level': str(level), 'group': group_name,
                    'type': 'categorical', 'n': n, 'percent': pct,
                    'n_valid': denominator, 'n_missing': missing,
                    'percentage_denominator': 'nonmissing_within_group',
                    'display': f"{n} ({pct}%)" if pct is not None else '0 (不可估计)'})
        return results
    
    def _calculate_pvalues(self):
        """
        计算组间比较的P值
        """
        if not self.strata or self.strata not in self.df.columns:
            self.p_values = []
            return
        
        groups = self.df[self.strata].dropna().unique()
        n_groups = len(groups)
        p_results = []
        
        for var in self.numeric_vars:
            group_values = []
            for g in groups:
                vals = self.df[self.df[self.strata] == g][var].dropna()
                if len(vals) >= 2:
                    group_values.append(vals)
            
            if len(group_values) >= 2 and len(group_values) == n_groups:
                if np.unique(np.concatenate([v.to_numpy(dtype=float) for v in group_values])).size < 2:
                    p_results.append({'variable': var, 'type': 'numeric', 'test': 'not_estimable',
                                      'p_value': None, 'statistic': None, 'error': '所有观测值相同'})
                    continue
                use_mean = self.options_for(var)['numeric_method'] == 'mean'
                
                if n_groups == 2:
                    if use_mean:
                        stat, p = stats.ttest_ind(group_values[0], group_values[1], equal_var=False)
                        method = 'Welch t-test'
                    else:
                        stat, p = stats.mannwhitneyu(group_values[0], group_values[1])
                        method = 'Mann-Whitney U'
                else:
                    if use_mean:
                        stat, p = stats.f_oneway(*group_values)
                        method = 'One-way ANOVA (equal variance)'
                    else:
                        stat, p = stats.kruskal(*group_values)
                        method = 'Kruskal-Wallis'
                
                if not np.isfinite(stat) or not np.isfinite(p):
                    p_results.append({'variable': var, 'type': 'numeric', 'test': method, 'p_value': None, 'statistic': None, 'error': '检验结果不可估计'})
                    continue
                p_results.append({
                    'variable': var,
                    'type': 'numeric',
                    'test': method,
                    'statistic': float(stat),
                    'p_value': float(p)
                })
        
            else:
                p_results.append({'variable': var, 'type': 'numeric', 'test': 'not_estimable',
                                  'p_value': None, 'statistic': None, 'error': '至少需要两个组且每组至少2个有效观测'})

        try:
            from .categorical_tests import CategoricalTestSelector
        except ImportError:
            import importlib.util
            from pathlib import Path
            spec = importlib.util.spec_from_file_location('medstat_categorical_tests', Path(__file__).with_name('categorical_tests.py'))
            helper = importlib.util.module_from_spec(spec); spec.loader.exec_module(helper)
            CategoricalTestSelector = helper.CategoricalTestSelector
        for var in self.categorical_vars:
            contingency = pd.crosstab(self.df[self.strata], self.df[var]).reindex(groups, fill_value=0)
            try:
                selected = CategoricalTestSelector.select_test(contingency.values)
                method = {"Fisher精确检验": "Fisher's Exact", "Pearson卡方检验": "Chi-square"}.get(selected["method"], selected["method"])
                p_results.append({**selected, 'variable': var, 'type': 'categorical', 'test': method,
                                  'contingency_table': contingency.values.tolist(),
                                  'row_labels': list(contingency.index), 'column_labels': list(contingency.columns)})
            except ValueError as error:
                p_results.append({'variable': var, 'type': 'categorical', 'test': 'not_estimable',
                                  'statistic': None, 'p_value': None, 'error': str(error)})

        self.p_values = p_results
