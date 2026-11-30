"""严格 JSON：不可估计数值使用 null，绝不伪造为零。"""
import math
from datetime import date, datetime, time, timedelta
import numpy as np
import pandas as pd
from flask.json.provider import DefaultJSONProvider


def clean(value):
    if value is pd.NA or value is pd.NaT:
        return None
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, timedelta):
        return str(value)
    if isinstance(value, np.ndarray):
        return clean(value.tolist())
    if isinstance(value, np.generic):
        return clean(value.item())
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {str(k): clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    return value


class StrictJSONProvider(DefaultJSONProvider):
    ensure_ascii = False
    sort_keys = False
    def dumps(self, obj, **kwargs):
        kwargs['allow_nan'] = False
        return super().dumps(clean(obj), **kwargs)
