"""Seeded synthetic coverage probe; not a clinical validation certificate."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import time
import importlib.metadata
import numpy as np
import pandas as pd
from scipy import stats
from scipy.special import expit
import statsmodels.api as sm

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'modules'/'MedStat'))
from src.analysis.mice_imputation import MICEImputer

parser=argparse.ArgumentParser()
parser.add_argument('--engine',choices=['legacy','joint_normal'],default='legacy')
parser.add_argument('--repetitions',type=int,default=100)
parser.add_argument('--output',type=Path,required=True)
args=parser.parse_args()
seed=20261129;n=200;m=10;iterations=10
truth={'(Intercept)':2.,'x':.8}
records=[];started=time.monotonic()
for scenario_index,scenario in enumerate(['MCAR_y','MAR_y_given_x','MAR_x_given_y','MNAR_y_given_unobserved_residual']):
    for repetition in range(args.repetitions):
        rng=np.random.default_rng(np.random.SeedSequence([seed,scenario_index,repetition]))
        x=rng.normal(size=n);noise=rng.normal(size=n);y=2+.8*x+noise
        if scenario=='MCAR_y':probability=np.full(n,.35)
        elif scenario=='MAR_y_given_x':probability=expit(-.7+1.1*x)
        elif scenario=='MAR_x_given_y':probability=expit(-.7+.8*(y-2))
        else:probability=expit(-.7+1.5*noise)
        mask=rng.random(n)<probability
        data=pd.DataFrame({'x':x,'y':y});data.loc[mask,'x' if scenario=='MAR_x_given_y' else 'y']=np.nan
        base={'scenario':scenario,'repetition':repetition,'missing_fraction':float(mask.mean())}
        try:
            engine=MICEImputer(data,{'x':'numeric_continuous','y':'numeric_continuous'},n_imputations=m,max_iter=iterations)
            if args.engine=='joint_normal':
                from normal_parameter_draw import impute_one_normal
                engine.imputed_datasets=impute_one_normal(data,m=m)
            else:
                engine.impute()
            pooled=engine.pooled_ols('y',['x'])
            for row in pooled['coefficients']:
                term=row['term'];estimate=row['pooled_estimate'];se=row['pooled_standard_error']
                records.append({**base,'estimator':'MI','term':term,'estimate':estimate,'se':se,
                    'covered':row['ci_lower']<=truth[term]<=row['ci_upper'],
                    'width':row['ci_upper']-row['ci_lower']})
            complete=data.dropna();fit=sm.OLS(complete.y,sm.add_constant(complete.x)).fit();ci=fit.conf_int()
            for j,term in enumerate(truth):
                records.append({**base,'estimator':'complete_case','term':term,'estimate':float(fit.params.iloc[j]),
                    'se':float(fit.bse.iloc[j]),'covered':bool(ci.iloc[j,0]<=truth[term]<=ci.iloc[j,1]),
                    'width':float(ci.iloc[j,1]-ci.iloc[j,0])})
        except Exception as error:
            records.append({**base,'error':str(error)})
    print(f'{scenario}: {args.repetitions} repetitions finished',flush=True)
summary=[]
for scenario in dict.fromkeys(r['scenario'] for r in records):
    for estimator in ['MI','complete_case']:
        for term,true in truth.items():
            rows=[r for r in records if r['scenario']==scenario and r.get('estimator')==estimator and r.get('term')==term]
            if not rows:continue
            estimates=np.array([r['estimate'] for r in rows]);coverage=np.mean([r['covered'] for r in rows]);count=len(rows)
            interval=stats.binomtest(sum(r['covered'] for r in rows),count).proportion_ci(method='wilson')
            summary.append({'scenario':scenario,'estimator':estimator,'term':term,'successful_repetitions':count,
                'mean_missing_fraction':float(np.mean([r['missing_fraction'] for r in rows])),
                'bias':float(estimates.mean()-true),'bias_mcse':float(estimates.std(ddof=1)/np.sqrt(count)),
                'empirical_sd':float(estimates.std(ddof=1)), 'mean_se':float(np.mean([r['se'] for r in rows])),
                'coverage':float(coverage),'coverage_mcse':float(np.sqrt(coverage*(1-coverage)/count)),
                'coverage_wilson_interval':[float(interval.low),float(interval.high)],
                'mean_ci_width':float(np.mean([r['width'] for r in rows]))})
output={'design':{'n':n,'m':m,'max_iter':iterations,'repetitions':args.repetitions,'seed':seed,
    'model':'y=2+0.8*x+N(0,1); x=N(0,1)','nominal_coverage':.95,
    'engine':args.engine,
    'imputation':('normal model joint beta/sigma draw; one incomplete field only; no iteration' if args.engine=='joint_normal' else 'BayesianRidge posterior; repeated draws are not convergence evidence'),
    'imputation_seeds':'42+i',
    'purpose':'exploratory calibration and MNAR limitation demonstration; no pass/fail threshold'},
    'versions':{p:importlib.metadata.version(p) for p in ['numpy','scipy','statsmodels','scikit-learn','pandas']},
    'script_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    'engine_sha256':hashlib.sha256((Path(__file__).with_name('normal_parameter_draw.py') if args.engine=='joint_normal' else ROOT/'modules/MedStat/src/analysis/mice_imputation.py').read_bytes()).hexdigest(),
    'elapsed_seconds':time.monotonic()-started,'summary':summary,'records':records}
args.output.parent.mkdir(parents=True,exist_ok=True)
args.output.write_text(json.dumps(output,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
print(json.dumps({'output':str(args.output),'failures':sum('error' in r for r in records),'elapsed':output['elapsed_seconds']}),flush=True)
