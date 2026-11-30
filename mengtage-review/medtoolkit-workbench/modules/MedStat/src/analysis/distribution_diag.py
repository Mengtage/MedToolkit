"""
分布诊断和正态性检验模块
"""

import pandas as pd
import numpy as np
from scipy import stats


class DistributionDiagnostics:
    """
    分布诊断和正态性检验类
    """
    
    def __init__(self, df, variable_types):
        self.df = df
        self.variable_types = variable_types
    
    def test_normality(self, column):
        """
        检验单个变量的正态性
        
        Parameters:
        -----------
        column : str
            列名
            
        Returns:
        --------
        dict
            包含多种正态性检验的结果
        """
        data = self.df[column].dropna().astype(float)
        n = len(data)
        
        results = {'column': column, 'n': n}
        
        from .diagnostics import NormalityTests
        primary = NormalityTests.primary(data.to_numpy())
        results['primary'] = primary
        results['reject_normality'] = primary['reject_normality']
        results['tests'] = NormalityTests.all_tests(data.to_numpy())

        # 统计描述
        results['stats'] = {
            'mean': float(data.mean()),
            'median': float(data.median()),
            'std': float(data.std()),
            'skewness': float(data.skew()),
            'kurtosis': float(data.kurtosis())
        }
        
        return results

    def analyze_variable(self, column):
        """
        分析单个变量的分布和正态性（test_normality的别名）

        Parameters:
        -----------
        column : str
            列名

        Returns:
        --------
        dict
            包含检验结果
        """
        return self.test_normality(column)

    def analyze_all_numeric(self):
        """
        分析所有数值型变量的分布和正态性
        
        Returns:
        --------
        list
            所有数值型变量的检验结果
        """
        numeric_cols = [col for col, t in self.variable_types.items()
                       if t in ['numeric_continuous', 'numeric_discrete']]
        
        results = []
        for col in numeric_cols:
            result = self.test_normality(col)
            results.append(result)
        
        return results
    
    def get_summary(self):
        """
        获取简要摘要
        
        Returns:
        --------
        dict
            分布诊断摘要
        """
        numeric_cols = [col for col, t in self.variable_types.items()
                       if t in ['numeric_continuous', 'numeric_discrete']]
        
        normal_count = 0
        non_normal_count = 0
        inconclusive_count = 0
        
        for col in numeric_cols:
            test_result = self.test_normality(col)
            if test_result.get('reject_normality') is False:
                normal_count += 1
            elif test_result.get('reject_normality') is True:
                non_normal_count += 1
            else:
                inconclusive_count += 1
        
        return {
            'numeric_variables': len(numeric_cols),
            'not_rejected': normal_count,
            'rejected': non_normal_count,
            'inconclusive': inconclusive_count
        }
