"""Right-censored, one-row-per-person survival analysis through R survival."""
import json
import os
import subprocess
from pathlib import Path
from datetime import date, datetime
import numbers
import numpy as np
import pandas as pd
from src.core.analysis_data import prepare_analysis


def build_request(frame, types, spec):
    time, event, group = (spec.get(k) for k in ('time', 'event', 'group'))
    predictors = spec.get('predictors', [])
    if not isinstance(predictors, list) or len(set(predictors)) != len(predictors):
        raise ValueError('协变量必须为不重复的变量列表')
    selected = list(dict.fromkeys([time, event] + ([group] if group else []) + predictors))
    if time == event or any(not isinstance(c,str) or c not in frame for c in selected):
        raise ValueError('请选择不同的时间和事件字段，以及存在的分析字段')
    if time in predictors or event in predictors or group in (time,event):
        raise ValueError('时间和事件字段不能同时用作协变量或分组')
    if spec.get('ties','efron') not in ('efron','breslow'):
        raise ValueError('并列事件时间方法只支持 efron 或 breslow')
    def key(v):
        if isinstance(v, str): return ('text',v)
        if isinstance(v, numbers.Real) and not isinstance(v,(bool,np.bool_)) and np.isfinite(v): return ('number',float(v))
        raise ValueError('事件和分类编码仅支持有限数值或文本，请先处理日期、布尔或混合类型')
    if 'event_value' not in spec or 'censor_value' not in spec:
        raise ValueError('必须明确指定事件发生和右删失的编码')
    yes, no = key(spec['event_value']), key(spec['censor_value'])
    if yes == no: raise ValueError('事件和删失编码不能相同')
    df = frame[selected].copy()
    for v in df[time].dropna():
        if isinstance(v,(date,datetime,np.datetime64,bool,np.bool_)): raise ValueError('随访时间须为非负时长，不能直接使用日期')
    try: df[time] = pd.to_numeric(df[time],errors='raise')
    except (ValueError,TypeError): raise ValueError('随访时间包含非数值内容，请先修正') from None
    if ((df[time].dropna()<0) | ~np.isfinite(df[time].dropna())).any(): raise ValueError('随访时间必须为有限非负数')
    observed = [key(v) for v in df[event].dropna()]
    if any(v not in (yes,no) for v in observed): raise ValueError('事件字段含未映射编码；请明确处理所有状态，不能将其他事件默认为删失')
    df[event] = df[event].map(lambda v: np.nan if pd.isna(v) else int(key(v)==yes))
    categorical = [c for c in predictors if not types.get(c,'').startswith('numeric')]
    if group and group not in categorical: categorical.append(group)
    numeric = [c for c in predictors if c not in categorical]
    if numeric: df[numeric],_ = prepare_analysis(df[numeric],{c:'numeric_continuous' for c in numeric})
    if categorical: prepare_analysis(df[categorical],{c:'categorical' for c in categorical})
    missing = {c:int(df[c].isna().sum()) for c in selected}
    df = df.dropna(subset=selected).copy()
    if len(df)<2: raise ValueError('完整病例不足两人，无法运行本分析')
    mapping = {c:f'x{i}' for i,c in enumerate(predictors)}
    if group: mapping[group]='group'
    data={'time':df[time].astype(float).tolist(),'event':df[event].astype(int).tolist()}
    levels={}; references={}; labels={}; refs=spec.get('references',{})
    if not isinstance(refs,dict): raise ValueError('参照水平配置无效')
    for c in list(dict.fromkeys(predictors+([group] if group else []))):
        name=mapping[c]
        if c in categorical:
            values=[key(v) for v in df[c]]; cats=list(dict.fromkeys(values))
            if len(cats)<2: raise ValueError(f'{c}：完整病例中分类水平不足两个')
            if len(cats)>50: raise ValueError(f'{c}：分类水平超过50，请核对是否为标识符或连续变量')
            if c in refs:
                ref=key(refs[c])
                if ref not in cats: raise ValueError(f'{c}：参照水平在完整病例中不存在')
                cats=[ref]+[v for v in cats if v!=ref]
            codes={v:f'L{i}' for i,v in enumerate(cats)}
            levels[name]=list(codes.values());data[name]=[codes[v] for v in values]
            references[c]=cats[0][1]
            for v,code in codes.items(): labels[name+code]=f'{c}：{v[1]}（参照 {cats[0][1]}）'
            if name=='group':
                for v,code in codes.items(): labels['group='+code]=str(v[1])
        else:
            if df[c].nunique()<2: raise ValueError(f'{c}：完整病例中无变异')
            data[name]=df[c].astype(float).tolist()
        labels[name]=c
    return dict(data=data,levels=levels,grouped=bool(group),predictors=[mapping[c] for c in predictors],ties=spec.get('ties','efron')),dict(input_n=len(frame),used_n=len(df),excluded_n=len(frame)-len(df),events=int(df[event].sum()),missing_by_variable=missing,references=references,labels=labels,event_value=spec['event_value'],censor_value=spec['censor_value'],time_variable=time,missing_method='selected_fields_complete_case')


def run_survival(request, output, rscript):
    output=Path(output);output.mkdir(parents=True,exist_ok=False)
    (output/'request.json').write_text(json.dumps(request,ensure_ascii=False,allow_nan=False))
    (output/'worker.R').write_bytes(Path(__file__).with_suffix('.R').read_bytes())
    env=os.environ.copy()
    for k in ('R_HOME','R_LIBS','R_LIBS_USER','R_LIBS_SITE','R_ENVIRON','R_PROFILE'):env.pop(k,None)
    env['R_LIBS_USER']=str(output/'unused-user-library')
    try:
        result=subprocess.run([rscript,'--vanilla',str(output/'worker.R'),str(output/'request.json'),str(output)],env=env,capture_output=True,text=True,timeout=120)
    except (OSError,subprocess.TimeoutExpired) as error: raise ValueError('R生存分析运行环境不可用或运行超时') from error
    if result.returncode: raise ValueError('R survival运行失败，请核对数据及survival/jsonlite依赖')
    return json.loads((output/'result.json').read_text())
