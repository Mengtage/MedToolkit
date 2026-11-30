"""Use the existing simulation's exact NumPy data seeds; compare R norm/PMM/CC."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import time

import numpy as np
from scipy.special import expit
from scipy.stats import binomtest

parser = argparse.ArgumentParser()
parser.add_argument('--rscript', required=True)
parser.add_argument('--repetitions', type=int, default=200)
parser.add_argument('--output', type=Path, required=True)
args = parser.parse_args()
if args.repetitions < 2: parser.error('at least two repetitions required')
args.output.mkdir(parents=True, exist_ok=False)
seed, n, m, maxit = 20261129, 200, 10, 10
scenarios = ['MCAR_y', 'MAR_y_given_x', 'MAR_x_given_y', 'MNAR_y_given_unobserved_residual']
cases = []
for i, scenario in enumerate(scenarios):
    for repetition in range(args.repetitions):
        rng = np.random.default_rng(np.random.SeedSequence([seed, i, repetition]))
        x, noise = rng.normal(size=n), rng.normal(size=n)
        y = 2 + .8*x + noise
        p = (np.full(n, .35) if i == 0 else expit(-.7+1.1*x) if i == 1
             else expit(-.7+.8*(y-2)) if i == 2 else expit(-.7+1.5*noise))
        missing = rng.random(n) < p
        target = 'x' if i == 2 else 'y'
        data = {'x': x.tolist(), 'y': y.tolist()}
        data[target] = [None if absent else value for absent, value in zip(missing,data[target])]
        cases.append(dict(scenario=scenario,repetition=repetition,target=target,
                          missing_fraction=float(missing.mean()),**data))
request = dict(n=n,m=m,maxit=maxit,seed=seed,imputation_seed=42,cases=cases)
input_path = args.output/'input.json'
input_path.write_text(json.dumps(request,allow_nan=False))
worker = args.output/'worker.R'
shutil.copyfile(Path(__file__).with_name('r_mice_coverage.R'),worker)
shutil.copyfile(__file__,args.output/'runner.py')
started=time.monotonic()
with (args.output/'run.log').open('w') as log:
    subprocess.run([str(Path(args.rscript).resolve()),'--vanilla',str(worker.resolve()),
                    str(input_path.resolve()),str((args.output/'raw.json').resolve())],
                   stdout=log,stderr=subprocess.STDOUT,check=True,timeout=1800)
raw=json.loads((args.output/'raw.json').read_text())
summary=[]
for scenario in scenarios:
    for estimator in ['norm','pmm','complete_case']:
        for term, truth in [('(Intercept)',2.),('x',.8)]:
            rows=[r for r in raw['records'] if (r['scenario'],r['estimator'],r['term'])==(scenario,estimator,term)]
            if not rows: continue
            values=np.array([r['estimate'] for r in rows]); k=len(rows)
            covered=sum(r['covered'] for r in rows);coverage=covered/k
            ci=binomtest(covered,k).proportion_ci(method='wilson')
            summary.append(dict(scenario=scenario,estimator=estimator,term=term,successful_repetitions=k,
                bias=float(values.mean()-truth),bias_mcse=float(values.std(ddof=1)/np.sqrt(k)),
                empirical_sd=float(values.std(ddof=1)),mean_se=float(np.mean([r['se'] for r in rows])),
                coverage=coverage,coverage_mcse=float(np.sqrt(coverage*(1-coverage)/k)),
                coverage_wilson_interval=[float(ci.low),float(ci.high)],
                mean_ci_width=float(np.mean([r['upper']-r['lower'] for r in rows]))))
result=dict(design={k:v for k,v in request.items() if k!='cases'},repetitions=args.repetitions,
            model='y=2+0.8*x+N(0,1); x=N(0,1)',versions={'R':raw['R'],'mice':raw['mice'],'numpy':np.__version__},
            summary=summary,failures=raw['failures'],diagnostic_runs=len(raw['diagnostics']),
            elapsed_seconds=time.monotonic()-started,
            scope='Single incomplete continuous variable, correctly specified additive normal model; exploratory calibration, not general validation',
            hashes={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in [input_path,worker,args.output/'runner.py',args.output/'raw.json']})
(args.output/'summary.json').write_text(json.dumps(result,indent=2,allow_nan=False))
print(json.dumps({'failures':len(raw['failures']),'diagnostic_runs':len(raw['diagnostics']),'seconds':result['elapsed_seconds']}))
