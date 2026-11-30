"""Check R pool output against independent scalar Rubin/Barnard–Rubin formulas.

Run with the project's Python environment after r_mice_smoke.R.
This checks numerical pooling only; it is not a coverage/convergence test.
"""
import json
import math
import sys
from pathlib import Path

import numpy as np
from scipy.stats import t


def check(path):
    def reject_constant(value):
        raise ValueError(f"Non-standard JSON constant: {value}")

    data = json.loads(Path(path).read_text(), parse_constant=reject_constant)
    assert data["status"] == "smoke_passed"
    assert data["observed_values_preserved"] is True
    fits = data["individual_fits"]
    m = len(fits)
    assert m >= 2
    residual_df = [fit["residual_df"] for fit in fits]
    assert len(set(residual_df)) == 1
    dfcom = residual_df[0]
    results = []
    for row in data["pooled"]:
        term = row["term"]
        q = np.array([fit["coefficients"][term] for fit in fits])
        u = np.array([fit["variances"][term] for fit in fits])
        qbar, ubar, b = q.mean(), u.mean(), q.var(ddof=1)
        total = ubar + (1 + 1 / m) * b
        lam = max((1 + 1 / m) * b / total, 1e-4)
        old_df = (m - 1) / lam**2
        obs_df = (dfcom + 1) / (dfcom + 3) * dfcom * (1 - lam)
        df = old_df * obs_df / (old_df + obs_df)
        expected = dict(estimate=qbar, ubar=ubar, b=b, t=total, df=df)
        for field, value in expected.items():
            assert math.isclose(row[field], value, rel_tol=1e-8, abs_tol=1e-10), (term, field)
        summary = next(item for item in data["estimates"] if item["term"] == term)
        se = math.sqrt(total)
        p = 2 * t.sf(abs(qbar / se), df)
        assert math.isclose(summary["std.error"], se, rel_tol=1e-8)
        assert math.isclose(summary["p.value"], p, rel_tol=1e-8, abs_tol=1e-12)
        critical = t.ppf(.975, df)
        assert math.isclose(summary["conf.low"], qbar - critical * se, rel_tol=1e-8, abs_tol=1e-10)
        assert math.isclose(summary["conf.high"], qbar + critical * se, rel_tol=1e-8, abs_tol=1e-10)
        riv = (1 + 1 / m) * b / ubar
        fmi = (riv + 2 / (df + 3)) / (riv + 1)
        assert math.isclose(row["fmi"], fmi, rel_tol=1e-8, abs_tol=1e-10)
        results.append(term)
    return {"status": "passed", "terms": results, "checks": "strict JSON, Rubin variance, Barnard–Rubin df, SE, P, 95% CI and FMI"}


if __name__ == "__main__":
    print(json.dumps(check(sys.argv[1]), ensure_ascii=False, indent=2))
