"""Validation-only normal posterior predictive draws for ONE incomplete column.

Full-rank unregularized normal model, prior p(beta,sigma^2) proportional to 1/sigma^2.
No chained equations, categorical model, clipping, or runtime UI integration.
Reference: https://amices.org/mice/reference/mice.impute.norm.html
Unlike mice's configurable ridge branch, rank-deficient designs are rejected.
"""
import numpy as np
import pandas as pd


def impute_one_normal(data, m=10, seed=42):
    if not isinstance(data,pd.DataFrame) or data.columns.duplicated().any():
        raise ValueError('需要无重复列的DataFrame')
    if type(m) is not int or m<2:
        raise ValueError('至少两份插补')
    missing=data.columns[data.isna().any()]
    if len(missing)!=1:
        raise ValueError('验证模型只接受一个有缺失的连续变量')
    target=missing[0];predictors=[c for c in data if c!=target]
    values=data.to_numpy(dtype=float)
    if np.isinf(values).any():raise ValueError('不允许非有限观测')
    observed=data[target].notna().to_numpy()
    X=np.column_stack([np.ones(len(data)),data[predictors].to_numpy(dtype=float)])
    obs=X[observed];y=data.loc[observed,target].to_numpy(dtype=float)
    nu=len(y)-obs.shape[1]
    if nu<=2 or np.linalg.matrix_rank(obs)<obs.shape[1]:
        raise ValueError('观测设计需满秩且残差自由度大于2')
    q,r=np.linalg.qr(obs,mode='reduced')
    inv_r=np.linalg.solve(r,np.eye(r.shape[0]))
    covariance=inv_r@inv_r.T
    beta=np.linalg.solve(r,q.T@y)
    residual=y-obs@beta;rss=float(residual@residual)
    if not np.isfinite(rss) or rss<=0:raise ValueError('残差方差退化')
    chol=np.linalg.cholesky(covariance);mis=X[~observed]
    results=[]
    for index in range(m):
        rng=np.random.default_rng(seed+index)
        sigma2=rss/rng.chisquare(nu)
        beta_draw=beta+np.sqrt(sigma2)*(chol@rng.normal(size=len(beta)))
        draw=mis@beta_draw+np.sqrt(sigma2)*rng.normal(size=len(mis))
        if not np.isfinite(draw).all():raise ValueError('后验预测结果非有限')
        complete=data.copy();complete.loc[~observed,target]=draw
        results.append(complete)
    return results
