"""
MedStat - 医学统计分析工具
Flask应用主文件
"""

from flask import Flask, render_template, request, jsonify, session, send_file, g, has_request_context
from werkzeug.utils import secure_filename
import pandas as pd
import numpy as np
import os
import uuid
import traceback
import json
import math
from io import BytesIO
import builtins

def print(*args, **kwargs):
    if app.config.get("REQUEST_LOGGING", False):
        builtins.print(*args, **kwargs)

# 导入我们自己的模块
from src.core import DataImporter, VariableTypeDetector
from src.analysis import (
    MissingDataAnalyzer, OutlierDetector,
    DistributionDiagnostics, MICEImputer,
    TableOne, GroupAnalyzer, CorrelationAnalyzer,
    ModelEvaluator, evaluate_model, compare_models,
    LinearRegressionAnalyzer, LogisticRegressionAnalyzer, GLMAnalyzer,
    RegressionDiagnostics, FormulaParser,
    NormalityTests, VarianceTests, CorrelationTests,
    MeanComparisonTests, ProportionTests, EffectSizeCalculator,
    MultipleComparisons
)
from src.analysis.categorical_tests import (
    CategoricalTestSelector, CochranArmitageTest, MantelHaenszelTest
)
from src.analysis.sensitivity_analysis import SensitivityAnalyzer
from src.analysis.interaction_analysis import InteractionAnalyzer
from src.utils import Visualizer, Exporter


# 初始化Flask应用
from src.core.strict_json import StrictJSONProvider, clean
app = Flask(__name__)
app.json = StrictJSONProvider(app)
app.secret_key = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-production')
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024  # 16MB
app.config['UPLOAD_FOLDER'] = '/tmp/medstat_uploads'
app.config['DATA_FOLDER'] = '/tmp/medstat_sessions'


# 确保目录存在
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
os.makedirs(app.config['DATA_FOLDER'], exist_ok=True)


@app.before_request
def log_request():
    """记录所有请求的详细信息用于调试"""
    if not app.config.get('REQUEST_LOGGING', False):
        return None
    log_line = (
        f"\n{'='*60}\n"
        f"【请求日志】{request.method} {request.path}\n"
        f"时间: {pd.Timestamp.now()}\n"
        f"客户端IP: {request.remote_addr}\n"
        f"User-Agent: {request.headers.get('User-Agent', 'Unknown')}\n"
        f"Content-Type: {request.headers.get('Content-Type', 'Unknown')}\n"
        f"Referrer: {request.headers.get('Referer', 'Unknown')}\n"
        f"查询参数: {request.args}\n"
        f"表单字段: {list(request.form.keys())}\n"
        f"文件字段: {list(request.files.keys())}\n"
        f"{'='*60}"
    )
    print(log_line)
    # 日志写到应用所在目录（避免硬编码旧路径导致 FileNotFoundError→500）
    log_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'server.log')
    with open(log_path, 'a') as f:
        f.write(log_line + '\n')


@app.before_request
def guard_dataset_request():
    sid=session.get('id')
    if not sid or not request.path.startswith('/api/') or request.path in ('/api/source-data','/api/health'):
        return None
    from src.core.dataset_lock import acquire, DatasetBusy
    from src.core.cleaning_history import recover
    try:
        g.dataset_lock=acquire(get_session_dir(sid))
    except DatasetBusy:
        return jsonify(success=False,error='当前数据正在计算或保存，请等待完成后重试。此次操作未执行。',code='dataset_busy'),409
    recover(get_session_dir(sid))
    expected=request.headers.get('X-Medstat-Revision')
    if expected:
        from src.core.result_store import revision
        if expected!=revision(get_session_dir(sid)):
            return jsonify(success=False,error='数据或程序版本已变化，请重新恢复并核对运行配置'),409

@app.teardown_request
def release_dataset_request(error=None):
    from src.core.dataset_lock import release
    handle=g.pop('dataset_lock',None)
    if handle is not None:release(handle)


@app.after_request
def add_security_headers(response):
    """添加安全响应头"""
    # Content Security Policy - 允许必要的资源
    csp = (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline' 'unsafe-eval' https://cdn.jsdelivr.net https://cdn.plot.ly; "
        "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
        "img-src 'self' data: blob: https://cdn.jsdelivr.net https://*.githubusercontent.com; "
        "font-src 'self' https://cdn.jsdelivr.net; "
        "connect-src 'self' https://cdn.jsdelivr.net;"
    )
    response.headers['Content-Security-Policy'] = csp
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'SAMEORIGIN'
    response.headers['X-XSS-Protection'] = '1; mode=block'
    return response


def get_session_dir(session_id):
    """获取会话目录"""
    return os.path.join(app.config['DATA_FOLDER'], session_id)


def save_data(session_id, df, variable_types, filename=None):
    """保存数据到文件系统"""
    session_dir = get_session_dir(session_id)
    os.makedirs(session_dir, exist_ok=True)
    
    # 保存DataFrame
    data_path = os.path.join(session_dir, 'data.pkl')
    df.to_pickle(data_path)
    
    # 保存变量类型
    types_path = os.path.join(session_dir, 'variable_types.json')
    with open(types_path, 'w', encoding='utf-8') as f:
        json.dump(variable_types, f, ensure_ascii=False)
    
    # 保存原始文件名
    if filename:
        meta_path = os.path.join(session_dir, 'meta.json')
        with open(meta_path, 'w', encoding='utf-8') as f:
            json.dump({'filename': filename}, f, ensure_ascii=False)


def load_data(session_id, raw=False):
    """从文件系统加载数据"""
    session_dir = get_session_dir(session_id)
    
    data_path = os.path.join(session_dir, 'data.pkl')
    types_path = os.path.join(session_dir, 'variable_types.json')
    
    if not os.path.exists(data_path) or not os.path.exists(types_path):
        return None, None
    
    from src.core import result_store
    before = result_store.revision(session_dir)
    if has_request_context() and not hasattr(g, 'analysis_dependency'):
        g.analysis_dependency = before
        g.analysis_started_at = pd.Timestamp.now(tz='UTC').isoformat()
    df = pd.read_pickle(data_path)
    from src.core.data_repair import repair
    df, _ = repair(df, load_result(session_id, 'repair_rules') or {})
    
    with open(types_path, 'r', encoding='utf-8') as f:
        variable_types = json.load(f)
    
    if not raw:
        policy = load_result(session_id, 'missing_policy') or {}
        metadata_path = os.path.join(session_dir, 'import_metadata.json')
        if os.path.exists(metadata_path):
            with open(metadata_path, encoding='utf-8') as source:
                metadata = json.load(source)
            for column, ranges in metadata.get('missing_ranges', {}).items():
                if column in df and column not in policy:
                    for bounds in ranges:
                        df.loc[df[column].between(bounds['lo'], bounds['hi']), column] = np.nan
        df = MissingDataAnalyzer(df, missing_codes=policy).normalized_data()
        for column, kind in variable_types.items():
            if kind in ('numeric_continuous', 'numeric_discrete') and column in df:
                from datetime import date, datetime
                if any(isinstance(v, (date, datetime, np.datetime64)) for v in df[column].dropna()):
                    continue  # Never turn dates into epoch numbers during dtype recovery.
                try:
                    df[column] = pd.to_numeric(df[column], errors='raise')
                except (TypeError, ValueError):
                    pass  # Selected-field validation reports this; unrelated columns remain usable.
    if before != result_store.revision(session_dir):
        raise ValueError('读取期间数据或规则发生变化，请重试')
    return df, variable_types


def analysis_error(error):
    frames = traceback.extract_tb(error.__traceback__)
    project_frames = [f for f in frames if '/MedStat/' in f.filename.replace('\\', '/')]
    frame = project_frames[-1] if project_frames else (frames[-1] if frames else None)
    location = f'{os.path.basename(frame.filename)}:{frame.lineno} ({frame.name})' if frame else 'unknown'
    return jsonify({'error': f'{error} [位置：{location}；构建：{build_id()}]',
                    'error_type': type(error).__name__, 'issues': getattr(error, 'issues', []), 'location': location, 'build': build_id()}), (400 if isinstance(error, (ValueError, KeyError)) else 500)


def estimate_text(value, digits=2):
    return f'{value:.{digits}f}' if value is not None and np.isfinite(value) else '不可估计'


def load_analysis_data(session_id, columns=None):
    from src.core.analysis_data import prepare_analysis
    from flask import g
    df, types = load_data(session_id)
    if df is None: return df, types
    if columns is not None:
        if not isinstance(columns, list) or not columns or any(not isinstance(c, str) or c not in df for c in columns):
            raise ValueError('分析变量不存在或选择为空')
        from src.core.cleaning_workflow import load_excluded
        excluded = [c for c in columns if c in load_excluded(get_session_dir(session_id))]
        if excluded:
            raise ValueError('、'.join(excluded) + '：已在清洗页标记为排除；如需分析请先到清洗页取消排除')
        columns = list(dict.fromkeys(columns))
        df = df[columns].copy()
        types = {c: types.get(c, 'text') for c in columns}
    df, notes = prepare_analysis(df, types)
    g.analysis_notes = notes
    return df, types


def workflow_context(session_id):
    """Effective analysis copy plus the rules and import audit behind it."""
    from src.core import result_store
    from src.core.data_repair import repair
    from src.core.cleaning_workflow import load_excluded, load_ui_state
    folder = get_session_dir(session_id)
    df, types = load_data(session_id)
    if df is None: raise ValueError('数据加载失败')
    metadata = {}
    path = os.path.join(folder, 'import_metadata.json')
    if os.path.exists(path):
        with open(path, encoding='utf-8') as source: metadata = json.load(source)
    meta = {}
    path = os.path.join(folder, 'meta.json')
    if os.path.exists(path):
        with open(path, encoding='utf-8') as source: meta = json.load(source)
    rules = load_result(session_id, 'repair_rules') or {}
    _, changes = repair(pd.read_pickle(os.path.join(folder, 'data.pkl')), rules)
    return dict(folder=folder, df=df, types=types, metadata=metadata, meta=meta, rules=rules,
                policy=load_result(session_id, 'missing_policy') or {},
                excluded=load_excluded(folder), ui_state=load_ui_state(folder), changes=changes,
                revision=result_store.revision(folder))


def load_regression_data(session_id, specification):
    predictors = specification.get('X_vars', [])
    if specification.get('formula'):
        from src.core.analysis_data import formula_columns
        source, _ = load_data(session_id)
        if source is None:
            return None, None
        columns = formula_columns(specification['formula'], source.columns)
    else:
        if not isinstance(predictors, list):
            raise ValueError('自变量必须是变量名列表')
        columns = [specification.get('y_var')] + predictors
    return load_analysis_data(session_id, columns=columns)


@app.after_request
def add_analysis_notes(response):
    from flask import g
    notes = getattr(g, 'analysis_notes', [])
    if notes and response.is_json and response.status_code == 200:
        body = response.get_json()
        if isinstance(body, dict):
            body['data_notes'] = notes
            response.set_data(app.json.dumps(body))
    return response


def save_result(session_id, result_name, data):
    from src.core import result_store
    folder = get_session_dir(session_id)
    os.makedirs(folder, exist_ok=True)
    payload = clean(data)
    if result_name in ('missing_policy', 'repair_rules'):
        result_store.atomic_json(os.path.join(folder, f'result_{result_name}.json'), payload)
        if has_request_context():
            g.analysis_dependency = result_store.revision(folder)
        return
    dependency = getattr(g, 'analysis_dependency', None) if has_request_context() else None
    configuration = dict(endpoint=request.path, parameters=request.get_json(silent=True) or {}) if has_request_context() else {}
    record = result_store.save(folder, result_name, payload, dependency or result_store.revision(folder),
                               configuration=configuration,
                               started_at=getattr(g, 'analysis_started_at', None) if has_request_context() else None)
    if has_request_context():
        g.analysis_run = {k: record[k] for k in ('run_id', 'dependency_revision', 'started_at', 'program_revision')}
        g.analysis_run['state'] = result_store.status(folder, result_name)['state']


def load_result(session_id, result_name):
    from src.core import result_store
    folder = get_session_dir(session_id)
    path = os.path.join(folder, f'result_{result_name}.json')
    if not os.path.exists(path):
        return None
    if result_name not in ('missing_policy', 'repair_rules'):
        metadata = result_store.status(folder, result_name)
        state = metadata['state']
        if state != 'current':
            raise ValueError(f'{result_name}：结果已过期、运行失败或缺少版本记录，请重新运行分析')
    if result_name not in ('missing_policy', 'repair_rules'):
        run_path = os.path.join(folder, 'analysis_runs', metadata['run_id'] + '.json')
        with open(run_path, encoding='utf-8') as source:
            return json.load(source)['result']
    with open(path, encoding='utf-8') as source:
        return json.load(source)


@app.after_request
def add_run_metadata(response):
    # A failed regression attempt must supersede its previous successful display/export.
    regression_names = {'/api/survival': 'survival', '/api/mice-impute': 'mice_results', '/api/mice-regression': 'mice_regression', '/api/regression/ols': 'ols_regression', '/api/regression/logit': 'logit_regression'}
    if request.path == '/api/regression/glm':
        kind = (request.get_json(silent=True) or {}).get('type')
        if kind in ('poisson', 'gamma'):
            regression_names[request.path] = kind + '_glm'
    if request.path in regression_names and session.get('id') and response.is_json and not getattr(g, 'analysis_run', None):
        body = response.get_json()
        if isinstance(body, dict) and (body.get('success') is False or 'error' in body):
            save_result(session['id'], regression_names[request.path], {'success': False, 'error': body.get('error', '分析失败')})
    basic_names = {'pairwise':'stats_pairwise', 'normality':'stats_normality', 'ttest':'stats_ttest', 'anova':'stats_anova',
                   'correlation':'stats_correlation', 'proportion':'stats_proportion',
                   'multiple-comparison':'stats_multiple_comparison', 'effect-size':'stats_effect_size'}
    name = basic_names.get(request.path.removeprefix('/api/stats/')) if request.path.startswith('/api/stats/') else None
    if name and session.get('id') and response.is_json and not getattr(g, 'analysis_run', None):
        body = response.get_json()
        if isinstance(body, dict):
            nested = body.get('results')
            if isinstance(nested, dict) and 'error' in nested:
                body.update(success=False, error=nested['error'])
                response.set_data(app.json.dumps(body))
            if body.get('success') is True or body.get('success') is False or 'error' in body:
                save_result(session['id'], name, body)
    run = getattr(g, 'analysis_run', None)
    if run and response.is_json:
        body = response.get_json()
        if isinstance(body, dict):
            body['analysis_run'] = run
            response.set_data(app.json.dumps(body))
    return response


@app.route('/api/result-status', methods=['GET'])
def result_status():
    from src.core import result_store
    sid = session.get('id')
    if not sid:
        return jsonify(error='没有上传数据'), 400
    return jsonify(success=True, results=result_store.statuses(get_session_dir(sid)))


@app.route('/')
def index():
    """首页"""
    from importlib.metadata import version, PackageNotFoundError
    versions = {}
    for name in ['numpy', 'pandas', 'scipy', 'scikit-learn', 'statsmodels', 'pyreadstat', 'openpyxl', 'xlrd']:
        try: versions[name] = version(name)
        except PackageNotFoundError: versions[name] = '未安装'
    return render_template('index.html', package_versions=versions, build_id=build_id())


def build_id():
    from src.core.result_store import program_revision
    return program_revision()[:10]


@app.route('/api/health')
def health_check():
    """健康检查端点"""
    return jsonify({'status': 'ok', 'build': build_id(), 'timestamp': pd.Timestamp.now().isoformat()})


@app.route('/api/upload', methods=['POST'])
def upload_file():
    """上传文件API"""
    try:
        if 'file' not in request.files:
            return jsonify({'error': '没有文件'}), 400
        
        file = request.files['file']
        if file.filename == '':
            return jsonify({'error': '没有选择文件'}), 400
        
        if file:
            importer = DataImporter()
            raw = file.read()
            if request.form.get('inspect') == '1' and file.filename.rsplit('.', 1)[-1].lower() in ('xlsx', 'xls'):
                return jsonify({'sheet_names': pd.ExcelFile(BytesIO(raw)).sheet_names})
            df = importer.read_file(BytesIO(raw), file.filename, request.form.get('sheet_name'))
            import hashlib
            importer.metadata['source_sha256']=hashlib.sha256(raw).hexdigest()
            
            type_detector = VariableTypeDetector(df)
            variable_types = type_detector.get_types()
            for col, measure in importer.metadata.get('variable_measure', {}).items():
                if measure in ('nominal', 'ordinal'):
                    variable_types[col] = 'categorical'
                elif measure == 'scale':
                    variable_types[col] = 'numeric_continuous'
            
            session_id = str(uuid.uuid4())
            session['id'] = session_id
            
            # 保存到文件系统
            active_source = df if importer.metadata.get('format') == 'SPSS' else importer.raw_dataframe
            save_data(session_id, active_source, variable_types, secure_filename(file.filename))
            importer.raw_dataframe.to_pickle(os.path.join(get_session_dir(session_id), 'source_data.pkl'))
            with open(os.path.join(get_session_dir(session_id), 'import_metadata.json'), 'w', encoding='utf-8') as saved:
                json.dump(importer.metadata, saved, ensure_ascii=False, default=str)
            with open(os.path.join(get_session_dir(session_id), 'original-upload.bin'), 'wb') as saved:
                saved.write(raw)
            
            # 转换为前端期望的格式：对象数组
            # 确保所有NaN值都被替换为None
            data_list = []
            for _, row in df.iterrows():
                row_dict = {}
                for col in df.columns:
                    val = row[col]
                    if isinstance(val, np.generic):
                        val = val.item()
                    # 检查NaN和Infinity
                    if pd.isna(val) or (isinstance(val, float) and (math.isnan(val) or math.isinf(val))):
                        row_dict[col] = None
                    else:
                        row_dict[col] = val
                data_list.append(row_dict)
            
            # 手动序列化并替换NaN和Infinity
            response_data = {
                'success': True,
                'workspace_id': session_id,
                'import_metadata': importer.metadata,
                'missing_counts': {row['variable']: row['missing_count'] for row in MissingDataAnalyzer(df).analyze()},
                'data': data_list,
                'variable_types': variable_types,
                'row_count': len(df),
                'column_count': len(df.columns),
                'filename': secure_filename(file.filename)
            }
            
            # 使用json.dumps并处理NaN/Infinity
            json_str = json.dumps(response_data, 
                                default=lambda x: None if pd.isna(x) else str(x),
                                allow_nan=False)
            response = app.response_class(
                response=json_str,
                status=200,
                mimetype='application/json'
            )
            return response
    
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    except Exception as e:
        traceback.print_exc()
        return analysis_error(e)


@app.route('/api/variable-types', methods=['POST'])
def update_variable_types():
    """更新变量类型"""
    try:
        session_id = session.get('id')
        if not session_id:
            return jsonify({'error': '没有上传数据'}), 400
        
        df, saved_types = load_data(session_id)
        if df is None:
            return jsonify({'error': '数据加载失败'}), 400
        
        # 修复：处理Content-Type不正确的情况
        request_data = request.json if request.json else {}
        new_types = request_data.get('types', {})
        
        if not new_types:
            return jsonify({'error': '没有提供类型信息'}), 400
        
        type_detector = VariableTypeDetector(df)
        type_detector.type_mapping.update(saved_types)
        for col, new_type in new_types.items():
            if col not in df.columns:
                return jsonify({'error': f'未知变量：{col}'}), 400
            try:
                type_detector.set_type(col, new_type)
                if new_type.startswith('numeric'):
                    pd.to_numeric(df[col].dropna(), errors='raise')
            except (ValueError, TypeError):
                return jsonify({'error': f'{col}：类型无效或含有非数值，请先清理数据'}), 400
        
        variable_types = type_detector.get_types()
        
        from src.core.cleaning_history import transaction
        from src.core.result_store import atomic_json
        folder=get_session_dir(session_id)
        with transaction(folder,'保存变量类型'):
            atomic_json(os.path.join(folder,'variable_types.json'),variable_types)
        
        return jsonify({
            'success': True,
            'variable_types': variable_types
        })
    
    except Exception as e:
        traceback.print_exc()
        return analysis_error(e)


@app.route('/api/survival', methods=['POST'])
def survival_analysis():
    from pathlib import Path
    import shutil
    import hashlib
    from src.analysis.r_survival import build_request, run_survival
    try:
        sid = session.get('id')
        if not sid:
            raise ValueError('没有上传数据')
        spec = request.get_json(silent=True) or {}
        if spec.get('design') != 'independent_right_censored':
            raise ValueError('请确认每人一行、单一终点、右删失的研究结构')
        df, types = load_data(sid)
        if df is None:
            raise ValueError('数据加载失败')
        payload, cohort = build_request(df, types, spec)
        runtime = app.config.get('MEDSTAT_RSCRIPT') or os.environ.get('MEDSTAT_RSCRIPT') or shutil.which('Rscript')
        if not runtime:
            raise ValueError('未配置R运行环境，请设置MEDSTAT_RSCRIPT并安装survival与jsonlite')
        folder = Path(get_session_dir(sid))
        run_dir = folder / ('r_survival_' + uuid.uuid4().hex)
        output = run_survival(payload, run_dir, runtime)
        labels = cohort.pop('labels')
        for row in output['groups']:
            row['stratum'] = labels.get(row['stratum'], row['stratum'])
        for row in output['curve']:
            row['stratum'] = labels.get(row['stratum'], row['stratum'])
        if output['cox']['status'] == 'ok':
            for row in output['cox']['coefficients']:
                row['term'] = labels.get(row['term'], row['term'])
            for row in output['cox']['ph'].get('table', []):
                row['term'] = labels.get(row['term'], row['term'])
        traces = []
        for label in dict.fromkeys(row['stratum'] for row in output['curve']):
            rows = [row for row in output['curve'] if row['stratum'] == label]
            traces.append(dict(type='scatter', mode='lines', name=label, x=[0]+[row['time'] for row in rows], y=[1]+[row['survival'] for row in rows], line={'shape':'hv'}))
            for key in ('lower', 'upper'):
                traces.append(dict(type='scatter',mode='lines',name=label+' 95%CI '+key, x=[0]+[row['time'] for row in rows],y=[1]+[row[key] for row in rows],line={'shape':'hv','dash':'dot'},showlegend=False))
            censored = [row for row in rows if row['n_censor'] > 0]
            traces.append(dict(type='scatter',mode='markers',name=label+' 删失', x=[row['time'] for row in censored], y=[row['survival'] for row in censored],marker={'symbol':'cross'},showlegend=False))
        artifacts=[]; hashes={}
        for path in sorted(run_dir.iterdir()):
            if path.is_file():
                name=path.relative_to(folder).as_posix(); digest=hashlib.sha256(path.read_bytes()).hexdigest()
                artifacts.append(dict(path=name,sha256=digest));hashes[name]=digest
        result=dict(**output,cohort=cohort,artifacts=artifacts,dataset_hashes=hashes,
                    km_chart={'data':traces,'layout':{'title':'Kaplan–Meier（95%置信区间；十字为删失）','xaxis':{'title':'随访时长（原始单位）'},'yaxis':{'title':'无事件概率','range':[0,1]}}})
        save_result(sid, 'survival', result)
        return jsonify(success=True, **result)
    except Exception as error:
        return analysis_error(error)


@app.route('/api/data-repair', methods=['GET', 'POST'])
def data_repair():
    from src.core.data_repair import repair
    from src.core import result_store
    import hashlib
    try:
        sid = session.get('id')
        if not sid:
            raise ValueError('没有上传数据')
        folder = get_session_dir(sid)
        frame = pd.read_pickle(os.path.join(folder, 'data.pkl'))
        current = load_result(sid, 'repair_rules') or {}
        if request.method == 'GET':
            from src.core.analysis_data import prepare_analysis
            effective, types = load_data(sid)
            issues = []
            for col in effective:
                if effective[col].isna().all():
                    issues.append(dict(variable=col, reason='全缺失，无法从本列估计分布'))
                    continue
                try:
                    prepare_analysis(effective[[col]], types)
                except ValueError as error:
                    issues.append(dict(variable=col, reason=str(error)))
            return jsonify(success=True, rules=current, columns=list(frame.columns), issues=issues, types=types)
        body = request.get_json(silent=True) or {}
        columns = body.get('columns')
        rule = body.get('rule')
        if not isinstance(columns, list) or not columns or any(c not in frame for c in columns):
            raise ValueError('请选择存在的变量')
        rules = dict(current)
        for col in columns:
            if rule == 'reset':
                rules.pop(col, None)
            elif rule == 'undo':
                steps = rules.get(col, [])
                steps = [steps] if isinstance(steps, str) else list(steps)
                rules[col] = steps[:-1]
            else:
                steps = rules.get(col, [])
                steps = [steps] if isinstance(steps, str) else list(steps)
                rules[col] = steps + [rule]
        repaired, changes = repair(frame, rules)
        payload = json.dumps(rules, sort_keys=True, ensure_ascii=False)
        token = hashlib.sha256((str(result_store.revision(folder)) + payload).encode()).hexdigest()
        action = body.get('action', 'preview')
        if action not in ('preview', 'apply'):
            raise ValueError('未知操作')
        blocked = any(c['blocked'] for c in changes)
        if action == 'apply':
            if body.get('preview_token') != token:
                raise ValueError('规则或数据已变化，请重新预览后应用')
            if blocked:
                raise ValueError('严格数值转换仍有异常值；请修正规则后重新预览')
            from src.core.cleaning_history import transaction
            with transaction(folder,'应用修正'):
                save_result(sid,'repair_rules',rules)
        return jsonify(success=True, applied=action == 'apply', rules=rules,
                       changes=changes, blocked=blocked, preview_token=token)
    except Exception as error:
        return analysis_error(error)


@app.route('/api/cleaning-plan', methods=['GET', 'POST'])
def cleaning_plan():
    from src.core.data_repair import repair
    from src.core import result_store
    from src.core.cleaning_history import transaction
    import hashlib
    try:
        sid=session.get('id')
        if not sid:raise ValueError('请先上传数据')
        folder=get_session_dir(sid)
        frame=pd.read_pickle(os.path.join(folder,'data.pkl'))
        with open(os.path.join(folder,'import_metadata.json'),encoding='utf-8') as source:metadata=json.load(source)
        current_fields=metadata.get('fields',[])
        current_rules=load_result(sid,'repair_rules') or {}
        current_policy=load_result(sid,'missing_policy') or {}
        if request.method=='GET':
            return jsonify(success=True, plan=dict(schema_version=1, columns=list(frame.columns),
                repair_rules=current_rules, missing_policy=current_policy, fields=current_fields, source_sha256=metadata.get('source_sha256')))
        body=request.get_json(silent=True) or {}
        action=body.get('action','preview')
        if action not in ('preview','apply'):raise ValueError('未知操作')
        plan=body.get('plan')
        if not isinstance(plan,dict) or type(plan.get('schema_version')) is not int or plan['schema_version']!=1:
            raise ValueError('不支持的清洗规则文件版本')
        columns=plan.get('columns')
        if not isinstance(columns,list) or not columns or any(not isinstance(c,str) for c in columns) or len(set(columns))!=len(columns):
            raise ValueError('规则文件须包含不重复的字段列表')
        original_plan=plan
        mapping=body.get('field_mapping')
        if mapping is not None:
            if body.get('mapping_confirmed') is not True or not isinstance(mapping,dict) or set(mapping)!=set(columns):
                raise ValueError('请逐列指定对应或跳过，并确认字段含义')
            targets=[v for v in mapping.values() if v is not None]
            if not targets or any(not isinstance(v,str) or v not in frame for v in targets) or len(set(targets))!=len(targets):
                raise ValueError('目标字段必须存在且不能重复，至少映射一列')
            for name in ('repair_rules','missing_policy'):
                if not isinstance(plan.get(name),dict) or any(c not in columns for c in plan[name]):
                    raise ValueError('规则字段须属于原字段列表')
            plan={**plan,'columns':targets,
                'repair_rules':{mapping[c]:v for c,v in plan['repair_rules'].items() if mapping[c] is not None},
                'missing_policy':{mapping[c]:v for c,v in plan['missing_policy'].items() if mapping[c] is not None},
                'fields':[f for f in current_fields if f['column'] in targets],
                'source_sha256':metadata.get('source_sha256')}
            columns=targets
        absent=[c for c in columns if c not in frame]
        if absent:raise ValueError('规则文件字段在当前数据中不存在：'+'、'.join(absent))
        bindings=plan.get('fields')
        current_by_name={f['column']:f for f in current_fields}
        if bindings is not None:
            if not isinstance(bindings,list) or any(not isinstance(f,dict) or not isinstance(f.get('column'),str) for f in bindings):
                raise ValueError('字段身份信息无效')
            incoming_by_name={f['column']:f for f in bindings}
            if len(incoming_by_name)!=len(bindings):raise ValueError('规则字段身份重复')
            for col in columns:
                current=current_by_name.get(col);incoming=incoming_by_name.get(col)
                if current is None or incoming is None or current['field_id']!=incoming.get('field_id'):
                    raise ValueError('字段名称或来源位置已变化，请重新核对规则：'+col)
        for col in columns:
            if current_by_name.get(col,{}).get('ambiguous_header') and (bindings is None or plan.get('source_sha256')!=metadata.get('source_sha256')):
                raise ValueError('重名或空表头字段只允许自动导入同一原文件的规则，请先明确字段含义：'+col)
        incoming_rules=plan.get('repair_rules');incoming_policy=plan.get('missing_policy')
        if any(not isinstance(v,dict) or any(c not in columns for c in v) for v in (incoming_rules,incoming_policy)):
            raise ValueError('规则字段须属于导入的字段列表')
        # Reject non-finite values and silently destructive legacy transforms.
        encoded=json.dumps({'original_plan':original_plan,'resolved_plan':plan,'mapping':mapping},sort_keys=True,ensure_ascii=False,allow_nan=False)
        for col,steps in incoming_rules.items():
            steps=[steps] if isinstance(steps,str) else steps
            if not isinstance(steps,list):raise ValueError('规则步骤须为列表')
            for step in steps:
                if not isinstance(step,(str,dict)):raise ValueError('无效规则步骤')
                if (step.get('kind') if isinstance(step,dict) else step)=='numeric_invalid_missing':
                    raise ValueError('不导入解析失败自动转缺失规则，请明确处理异常值')
        for codes in incoming_policy.values():
            if not isinstance(codes,list) or any(type(c) not in (str,int,float) for c in codes):
                raise ValueError('缺失码须为文本或有限数值列表')
        rules={c:v for c,v in current_rules.items() if c not in columns};rules.update(incoming_rules)
        policy={c:v for c,v in current_policy.items() if c not in columns};policy.update(incoming_policy)
        repaired,changes=repair(frame,rules)
        before,_=repair(frame,current_rules)
        before=MissingDataAnalyzer(before,missing_codes=current_policy).normalized_data()
        after=MissingDataAnalyzer(repaired,missing_codes=policy).normalized_data()
        summary=[dict(variable=c,before_missing=int(before[c].isna().sum()),after_missing=int(after[c].isna().sum()),
            before_steps=current_rules.get(c,[]),after_steps=rules.get(c,[])) for c in columns]
        token=hashlib.sha256((result_store.revision(folder)+encoded).encode()).hexdigest()
        blocked=any(c['blocked'] for c in changes)
        if action=='apply':
            if body.get('preview_token')!=token:raise ValueError('规则或数据已变化，请重新预览导入')
            if blocked:raise ValueError('导入规则有解析失败，请修正规则后重新预览')
            with transaction(folder,'导入规则'):
                save_result(sid,'repair_rules',rules)
                save_result(sid,'missing_policy',policy)
                if mapping is not None:
                    from pathlib import Path
                    audit=Path(folder)/'cleaning_imports';audit.mkdir(exist_ok=True)
                    result_store.atomic_json(audit/(uuid.uuid4().hex+'.json'),dict(field_mapping=mapping,
                        source_fields=original_plan.get('fields'),target_fields=plan['fields'],
                        source_sha256=original_plan.get('source_sha256'),target_sha256=metadata.get('source_sha256')))
        return jsonify(success=True, applied=action=='apply', blocked=blocked, preview_token=token,
            columns=columns, summary=summary, changes=changes, field_mapping=mapping)
    except Exception as error:
        return analysis_error(error)


@app.route('/api/run-history', methods=['GET','POST'])
def run_history():
    from pathlib import Path
    from src.core import result_store
    from src.core.cleaning_history import restore
    try:
        sid=session.get('id')
        if not sid:raise ValueError('请先上传数据')
        folder=Path(get_session_dir(sid));root=folder/'analysis_runs'
        key=request.args.get('run_id') if request.method=='GET' else (request.get_json(silent=True) or {}).get('run_id')
        if key is None and request.method=='GET':
            records=[]
            for path in root.glob('*.json'):
                row=json.loads(path.read_text())
                records.append({k:row.get(k) for k in ('run_id','result_name','created_at','outcome','configuration','input_snapshot_id','program_revision','parent_runs')})
            return jsonify(success=True,runs=sorted(records,key=lambda r:r['created_at'],reverse=True))
        if not isinstance(key,str) or len(key)!=32 or any(c not in '0123456789abcdef' for c in key):raise ValueError('无效运行ID')
        path=root/(key+'.json')
        if not path.is_file():raise ValueError('运行记录不存在')
        record=json.loads(path.read_text())
        if request.method=='POST':
            snapshot=record.get('input_snapshot_id')
            if not snapshot:raise ValueError('此历史运行没有可恢复的输入快照')
            restore(folder,snapshot)
        return jsonify(success=True,record=record,current_revision=result_store.revision(folder),
            program_matches=record.get('program_revision')==result_store.program_revision(),restored=request.method=='POST')
    except Exception as error:
        return analysis_error(error)


@app.route('/api/cleaning-history', methods=['GET', 'POST'])
def cleaning_history():
    from src.core.cleaning_history import entries, restore
    try:
        sid=session.get('id')
        if not sid:raise ValueError('请先上传数据')
        folder=get_session_dir(sid)
        if request.method=='POST':restore(folder,(request.get_json(silent=True) or {}).get('id'))
        return jsonify(success=True, versions=entries(folder))
    except ValueError as error:
        return analysis_error(error)


@app.route('/api/workspace', methods=['GET'])
def resume_workspace():
    sid=session.get('id')
    if not sid:return jsonify(success=True, loaded=False)
    folder=get_session_dir(sid)
    if not os.path.isfile(os.path.join(folder,'data.pkl')):
        return jsonify(success=True, loaded=False)
    try:
        frame,types=load_data(sid)
        meta_path=os.path.join(folder,'meta.json')
        with open(meta_path,encoding='utf-8') as source:meta=json.load(source)
        return jsonify(success=True, loaded=True, workspace_id=sid, filename=meta.get('filename','已加载数据'),
            data=frame.astype(object).where(frame.notna(),None).to_dict(orient='records'),
            variable_types=types, missing_counts={c:int(frame[c].isna().sum()) for c in frame},
            row_count=len(frame), column_count=len(frame.columns))
    except Exception as error:
        return analysis_error(error)


@app.route('/api/source-data', methods=['GET'])
def source_data_view():
    sid = session.get('id')
    if not sid:
        return jsonify(error='请先上传数据'), 400
    frame = pd.read_pickle(os.path.join(get_session_dir(sid), 'source_data.pkl'))
    metadata_path=os.path.join(get_session_dir(sid),'import_metadata.json')
    metadata={}
    if os.path.exists(metadata_path):
        with open(metadata_path,encoding='utf-8') as source:metadata=json.load(source)
    return jsonify(success=True, columns=list(frame.columns), data=frame.astype(object).where(frame.notna(), None).to_dict(orient='records'), view='original', excel_cell_issues=metadata.get('excel_cell_issues',[]), excel_formulas=metadata.get('excel_formulas',[]))


@app.route('/api/missing-policy', methods=['GET', 'POST'])
def missing_policy():
    """Preview/apply per-column additions without changing stored observations."""
    try:
        sid = session.get('id')
        if not sid:
            raise ValueError('没有上传数据')
        df, _ = load_data(sid, raw=True)
        if df is None:
            raise ValueError('数据加载失败')
        current = load_result(sid, 'missing_policy') or {}
        if request.method == 'GET':
            return jsonify(success=True, columns=list(df.columns), policy=current,
                           default_codes=list(MissingDataAnalyzer.DEFAULT_TEXT_CODES))
        body = request.get_json(silent=True) or {}
        columns, codes = body.get('columns'), body.get('codes')
        if not isinstance(columns, list) or not columns or any(c not in df for c in columns):
            raise ValueError('请选择存在的变量')
        if not isinstance(codes, list) or any(type(c) not in (str, int, float) for c in codes):
            raise ValueError('缺失码必须是字符串或有限数值列表')
        if any(isinstance(c, (int, float)) and not np.isfinite(c) for c in codes):
            raise ValueError('缺失码不能包含无穷值')
        action = body.get('action', 'preview')
        mode = body.get('mode', 'add')
        if action not in ('preview', 'apply') or mode not in ('add', 'reset', 'native'):
            raise ValueError('未知规则操作')
        policy = dict(current)
        for col in columns:
            if mode == 'native':
                policy[col] = []
            elif mode == 'reset':
                policy.pop(col, None)
            else:
                policy[col] = list(current.get(col, MissingDataAnalyzer.DEFAULT_TEXT_CODES)) + codes
        before = MissingDataAnalyzer(df, current).get_missing_matrix()
        after = MissingDataAnalyzer(df, policy).get_missing_matrix()
        changes = [dict(variable=c, before=int(before[c].sum()), after=int(after[c].sum()),
                        added=int(((after[c] == 1) & (before[c] == 0)).sum())) for c in dict.fromkeys(columns)]
        from src.core import result_store
        import hashlib
        token = hashlib.sha256((result_store.revision(get_session_dir(sid)) + json.dumps(policy, sort_keys=True, ensure_ascii=False)).encode()).hexdigest()
        if action == 'apply':
            if body.get('preview_token') != token:
                raise ValueError('请先预览当前缺失规则；数据或规则变化后须重新预览')
            from src.core.cleaning_history import transaction
            with transaction(get_session_dir(sid),'应用缺失规则'):
                save_result(sid,'missing_policy',policy)
        return jsonify(success=True, applied=action == 'apply', changes=changes, policy=policy, preview_token=token)
    except Exception as error:
        return analysis_error(error)


@app.route('/api/quality-overview', methods=['GET'])
def quality_overview():
    from src.core.cleaning_workflow import build_overview
    from src.core.cleaning_history import entries
    try:
        sid = session.get('id')
        if not sid: raise ValueError('没有上传数据')
        context = workflow_context(sid)
        overview = build_overview(context['df'], context['types'], context['metadata'], context['changes'],
                                  context['policy'], context['excluded'], context['ui_state'],
                                  versions=len(entries(context['folder'])))
        metadata, normalization = context['metadata'], context['metadata'].get('text_missing_normalization', {})
        overview['source'] = dict(filename=context['meta'].get('filename'), format=metadata.get('format'),
                                  sheet=metadata.get('selected_sheet'), sheet_names=metadata.get('sheet_names', []),
                                  rows=len(context['df']), columns=len(context['df'].columns),
                                  header_note=metadata.get('header_note'), missing_policy=metadata.get('missing_policy'),
                                  default_codes=normalization.get('default_codes', []),
                                  converted_counts=normalization.get('converted_counts', {}),
                                  source_sha256=metadata.get('source_sha256'))
        overview['rules'] = context['rules']
        overview['excluded'] = context['excluded']
        return jsonify(success=True, **overview)
    except Exception as error:
        return analysis_error(error)


@app.route('/api/analysis-readiness', methods=['POST'])
def analysis_readiness():
    """Same blocking conditions as the analysis endpoints, checked before running."""
    from src.core.cleaning_workflow import readiness
    try:
        sid = session.get('id')
        if not sid: raise ValueError('没有上传数据')
        context = workflow_context(sid)
        columns = (request.get_json(silent=True) or {}).get('columns')
        if columns is None:  # "everything" means everything still in play; excluded columns are a saved decision
            columns = [c for c in context['df'].columns if c not in context['excluded']]
        if not isinstance(columns, list) or any(not isinstance(c, str) or c not in context['df'] for c in columns):
            raise ValueError('分析变量不存在或选择为空')
        return jsonify(success=True, **readiness(context['df'], context['types'], columns, context['excluded']),
                       excluded_count=len(context['excluded']))
    except Exception as error:
        return analysis_error(error)


@app.route('/api/excel-pending', methods=['POST'])
def excel_pending():
    """Resolve Excel-pending cells on the analysis copy: preview, then confirm."""
    import hashlib
    from src.core import result_store
    from src.core.cleaning_history import transaction
    from src.core.cleaning_workflow import (excel_pending_cells, load_excluded, save_excluded, record_decision,
                                            CATEGORIES)
    from src.core.data_repair import EXCEL_PENDING_RULES
    labels = {'missing': 'Excel待处理→设为缺失', 'value': 'Excel待处理→指定值',
              'exclude': '排除变量', 'unexclude': '取消排除变量'}
    try:
        sid = session.get('id')
        if not sid: raise ValueError('没有上传数据')
        folder = get_session_dir(sid)
        context = workflow_context(sid)
        body = request.get_json(silent=True) or {}
        action, resolution = body.get('action', 'preview'), body.get('resolution')
        columns, value, note = body.get('columns'), body.get('value'), body.get('note')
        if action not in ('preview', 'apply'): raise ValueError('未知操作')
        if resolution not in labels: raise ValueError('请选择处理动作')
        if not isinstance(columns, list) or not columns or any(c not in context['df'] for c in columns):
            raise ValueError('请选择存在的变量')
        columns = list(dict.fromkeys(columns))
        if note is not None and not isinstance(note, str): raise ValueError('备注必须是文本')
        cells = {c: excel_pending_cells(context['df'], c, context['metadata']) for c in columns}
        cells = {c: v for c, v in cells.items() if v}
        if resolution in ('missing', 'value'):
            if not cells: raise ValueError('所选列没有 Excel 待处理单元格')
            after = '（缺失）' if resolution == 'missing' else value
            if resolution == 'value' and (type(value) not in (str, int, float, bool)
                                          or (isinstance(value, float) and not np.isfinite(value))):
                raise ValueError('请填写指定值（文本、数值），不能为空')
        else:
            after = None
        encoded = json.dumps(dict(resolution=resolution, columns=columns, value=value, cells=cells),
                             sort_keys=True, ensure_ascii=False, default=str)
        token = hashlib.sha256((context['revision'] + encoded).encode()).hexdigest()
        # Resolved cells change what the column looks like; propose the dictionary type in the same preview.
        type_changes = {}
        if resolution in ('missing', 'value'):
            from src.core.data_repair import repair
            from src.core.variable_types import VariableTypeDetector
            from src.analysis.quality_control import MissingDataAnalyzer
            rules = dict(context['rules'])
            for col in cells:
                steps = rules.get(col, [])
                steps = [steps] if isinstance(steps, str) else list(steps)
                rule = {'kind': EXCEL_PENDING_RULES[0] if resolution == 'missing' else EXCEL_PENDING_RULES[1]}
                if resolution == 'value': rule['value'] = value
                rules[col] = steps + [rule]
            repaired, _ = repair(pd.read_pickle(os.path.join(folder, 'data.pkl')), rules)
            for col in cells:
                normalized = MissingDataAnalyzer(repaired[[col]], context['policy']).normalized_data()[[col]]
                if normalized[col].dtype == object:  # same dtype recovery the importer performs after missing tokens are removed
                    try: normalized[col] = pd.to_numeric(normalized[col], errors='raise')
                    except (TypeError, ValueError): pass
                suggested = VariableTypeDetector(normalized).get_types()[col]
                current = context['types'].get(col, 'text')
                if suggested != current and current in ('text', 'categorical') and suggested.startswith('numeric'):
                    type_changes[col] = dict(current=current, suggested=suggested)
        if action == 'apply':
            if body.get('preview_token') != token: raise ValueError('数据或规则已变化，请重新预览后确认')
            label = labels[resolution] + ('：' + note.strip() if note and note.strip() else '')
            with transaction(folder, label):
                if resolution in ('missing', 'value'):
                    save_result(sid, 'repair_rules', rules)
                    if type_changes:
                        types = dict(context['types']); types.update({c: t['suggested'] for c, t in type_changes.items()})
                        result_store.atomic_json(os.path.join(folder, 'variable_types.json'), types)
                elif resolution == 'exclude':
                    save_excluded(folder, set(context['excluded']) | set(columns))
                else:
                    save_excluded(folder, set(context['excluded']) - set(columns))
            record_decision(folder, CATEGORIES['excel_pending'][0] if resolution in ('missing', 'value') else 'dictionary',
                            label, columns, note,
                            [dict(variable=c, row=x['row'], before=x['current'], after=after) for c, v in cells.items() for x in v[:50]])
        return jsonify(success=True, applied=action == 'apply', preview_token=token, resolution=resolution,
                       cells=cells, after=after, label=labels[resolution], type_changes=type_changes)
    except Exception as error:
        return analysis_error(error)


@app.route('/api/workflow-state', methods=['POST'])
def workflow_state():
    """Step confirmations are interface state; they never change data or the analysis revision."""
    from datetime import datetime, timezone
    from src.core.cleaning_workflow import load_ui_state, save_ui_state, record_decision, STEP_BY_KEY
    try:
        sid = session.get('id')
        if not sid: raise ValueError('没有上传数据')
        body = request.get_json(silent=True) or {}
        step = body.get('step')
        if step not in STEP_BY_KEY: raise ValueError('未知步骤')
        if type(body.get('confirmed')) is not bool: raise ValueError('请明确确认或取消确认')
        folder = get_session_dir(sid)
        state = load_ui_state(folder)
        confirmed = state.get('confirmed', {})
        if body['confirmed']:
            confirmed[step] = datetime.now(timezone.utc).isoformat()
        else:
            confirmed.pop(step, None)
        state['confirmed'] = confirmed
        save_ui_state(folder, state)
        record_decision(folder, step, '确认完成' if body['confirmed'] else '取消确认', [], body.get('note'))
        return jsonify(success=True, confirmed=confirmed)
    except Exception as error:
        return analysis_error(error)


@app.route('/api/dictionary-template', methods=['POST'])
def dictionary_template():
    """Project dictionary template: preview suggestions only; applying goes through the normal endpoints."""
    from src.core.cleaning_workflow import template_suggestions
    from src.analysis.quality_control import MissingDataAnalyzer
    try:
        sid = session.get('id')
        if not sid: raise ValueError('没有上传数据')
        context = workflow_context(sid)
        template = (request.get_json(silent=True) or {}).get('template')
        suggestions = template_suggestions(template, context['df'], context['types'], context['policy'],
                                           list(MissingDataAnalyzer.DEFAULT_TEXT_CODES))
        return jsonify(success=True, applied=False, **suggestions)
    except Exception as error:
        return analysis_error(error)


@app.route('/api/cleaning-decisions', methods=['GET'])
def cleaning_decisions():
    from src.core.cleaning_workflow import decisions
    sid = session.get('id')
    if not sid: return jsonify(error='没有上传数据'), 400
    entries = decisions(get_session_dir(sid))
    return jsonify(success=True, decisions=entries,
                   exported_at=pd.Timestamp.now(tz='UTC').isoformat())


@app.route('/api/missing-analysis', methods=['POST'])
def missing_analysis():
    """缺失值分析"""
    try:
        session_id = session.get('id')
        if not session_id:
            return jsonify({'error': '没有上传数据'}), 400

        df, _ = load_data(session_id, raw=True)
        if df is None:
            return jsonify({'error': '数据加载失败'}), 400

        request_data = request.get_json(silent=True) or {}
        policy = request_data.get('missing_codes', load_result(session_id, 'missing_policy') or {})
        analyzer = MissingDataAnalyzer(df, missing_codes=policy)
        save_result(session_id, 'missing_policy', policy)
        raw_results = analyzer.analyze()

        # 计算总体缺失率
        total_cells = df.shape[0] * df.shape[1]
        total_missing = sum(r['missing_count'] for r in raw_results)
        applicable_cells=total_cells-sum(r['structural_count'] for r in raw_results)
        missing_rate = total_missing / applicable_cells if applicable_cells > 0 else None

        # 前端期望的格式
        stats = []
        for r in raw_results:
            stats.append({
                'variable': r['variable'],
                'missing_count': r['missing_count'],
                'missing_percent': r['missing_percent'],
                'structural_count':r['structural_count'], 'applicable_count':r['applicable_count'],
                'total': r['total']
            })

        # 生成热力图数据
        missing_matrix = analyzer.get_missing_matrix()
        for col in df:
            structural=df[col].map(lambda v:isinstance(v,str) and v.startswith('【结构性不适用】'))
            missing_matrix.loc[structural,col]=2
        heatmap_data = {
            'data': [{
                'z': missing_matrix.values.tolist(),
                'x': df.columns.tolist(),
                'y': [str(i) for i in range(len(df))],
                'type': 'heatmap',
                'colorscale': [[0, '#f0f0f0'], [0.5, '#ff6b6b'], [1, '#7099cc']],
                'zmin': 0,
                'zmax': 2,
                'showscale': True,
                'colorbar': {
                    'tickvals': [0, 1, 2],
                    'ticktext': ['有观测值', '普通缺失', '结构性不适用'],
                    'title': '状态'
                }
            }],
            'layout': {
                'title': '缺失值分布热力图',
                'xaxis': {'title': '变量'},
                'yaxis': {'title': '样本'}
            }
        }

        # 生成条形图数据
        missing_counts = [r['missing_count'] for r in raw_results]
        bar_chart_data = {
            'data': [{
                'x': [r['variable'] for r in raw_results],
                'y': missing_counts,
                'type': 'bar',
                'marker': {'color': '#4e79a7'}
            }],
            'layout': {
                'title': '各变量缺失数量',
                'xaxis': {'title': '变量'},
                'yaxis': {'title': '缺失数量'}
            }
        }

        results = {
            'missing_rate': missing_rate,
            'stats': stats,
            'heatmap': heatmap_data,
            'bar_chart': bar_chart_data
        }

        save_result(session_id, 'missing_analysis', results)
        effective = analyzer.normalized_data()
        return jsonify({
            'success': True,
            'results': results,
            'analysis_data': clean(effective.to_dict(orient='records'))
        })
    
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    except Exception as e:
        traceback.print_exc()
        return analysis_error(e)


@app.route('/api/outlier-detection', methods=['POST'])
def outlier_detection():
    """异常值检测"""
    try:
        session_id = session.get('id')
        if not session_id:
            return jsonify({'error': '没有上传数据'}), 400

        source, source_types = load_data(session_id)
        if source is None:
            raise ValueError('请先上传数据')
        selected = (request.get_json(silent=True) or {}).get('columns')
        if selected is None:
            selected = [c for c in source if source_types.get(c) in ('numeric_continuous', 'numeric_discrete')]
        df, var_types = load_analysis_data(session_id, columns=selected)
        if df is None or var_types is None:
            return jsonify({'error': '数据加载失败'}), 400

        detector = OutlierDetector(df, var_types)
        raw_results = detector.detect()

        # 前端期望的格式
        stats = []
        charts = []

        for r in raw_results:
            total = r.get('total', 0)
            zscore_outliers = r.get('zscore_outliers', 0)
            iqr_outliers = r.get('iqr_outliers', 0)

            stats.append({
                'variable': r['variable'],
                'total': total,
                'zscore_outliers': zscore_outliers,
                'zscore_percent': (zscore_outliers / total * 100) if total > 0 else 0,
                'iqr_outliers': iqr_outliers,
                'iqr_percent': (iqr_outliers / total * 100) if total > 0 else 0
            })

            # 生成箱线图
            col_data = df[r['variable']].dropna().values
            if len(col_data) > 0:
                charts.append({
                    'title': f'{r["variable"]} 箱线图',
                    'data': [{
                        'y': col_data.tolist(),
                        'type': 'box',
                        'name': r['variable'],
                        'boxpoints': 'outliers'
                    }],
                    'layout': {
                        'title': f'{r["variable"]} 异常值检测',
                        'yaxis': {'title': r['variable']}
                    }
                })

        results = {
            'stats': stats,
            'charts': charts
        }

        save_result(session_id, 'outlier_detection', results)

        return jsonify({
            'success': True,
            'stats': stats,
            'charts': charts
        })
    
    except Exception as e:
        traceback.print_exc()
        return analysis_error(e)


@app.route('/api/outlier-details', methods=['POST'])
def outlier_details():
    """获取特定变量的异常值详情"""
    try:
        session_id = session.get('id')
        if not session_id:
            return jsonify({'error': '没有上传数据'}), 400
        
        df, var_types = load_analysis_data(session_id, columns=[(request.get_json(silent=True) or {}).get('variable')])
        if df is None or var_types is None:
            return jsonify({'error': '数据加载失败'}), 400
        
        # 修复：处理Content-Type不正确的情况
        request_data = request.json if request.json else {}
        variable = request_data.get('variable')
        
        if variable not in df.columns:
            return jsonify({'error': '变量不存在'}), 400
        
        detector = OutlierDetector(df, var_types)
        details = detector.get_outlier_details(variable)

        return jsonify({
            'success': True,
            'details': details
        })
    
    except Exception as e:
        traceback.print_exc()
        return analysis_error(e)


@app.route('/api/distribution-diagnostics', methods=['POST'])
def distribution_diagnostics():
    """分布诊断"""
    try:
        session_id = session.get('id')
        if not session_id:
            return jsonify({'error': '没有上传数据'}), 400

        specification = request.get_json(silent=True) or {}
        selected = specification.get('targets')
        if not selected:
            source, types = load_data(session_id)
            selected = [c for c in source if types.get(c) in ('numeric_continuous','numeric_discrete')]
        df, var_types = load_analysis_data(session_id, columns=selected)
        if df is None or var_types is None:
            return jsonify({'error': '数据加载失败'}), 400

        # 修复：处理Content-Type不正确的情况
        request_data = request.json if request.json else {}
        targets = request_data.get('targets', [])
        chart_type = request_data.get('chart_type', 'all')

        diag = DistributionDiagnostics(df, var_types)

        if targets:
            raw_results = [diag.analyze_variable(t) for t in targets]
        else:
            raw_results = diag.analyze_all_numeric()

        # 前端期望的格式
        results = []
        charts = []

        for res in raw_results:
            if 'error' in res:
                continue

            primary = res['primary']
            test_name = primary['test']
            p_value = primary['p_value']
            conclusion = primary['interpretation']
            recommendation = '结合Q-Q图、研究设计和目标效应预设分析方法'

            results.append({
                'variable': res['column'],
                'n': res['n'],
                'mean': res['stats']['mean'],
                'std': res['stats']['std'],
                'skewness': res['stats']['skewness'],
                'kurtosis': res['stats']['kurtosis'],
                'test_name': test_name,
                'p_value': p_value,
                'conclusion': conclusion,
                'recommendation': recommendation
            })

            # 生成图表
            col_data = df[res['column']].dropna().values
            if len(col_data) > 0:
                if chart_type in ['all', 'qq']:
                    # QQ图
                    import scipy.stats as stats
                    sorted_data = np.sort(col_data)
                    n = len(sorted_data)
                    theoretical_quantiles = stats.norm.ppf((np.arange(1, n + 1) - 0.5) / n)
                    charts.append({
                        'data': [{
                            'x': theoretical_quantiles.tolist(),
                            'y': sorted_data.tolist(),
                            'mode': 'markers',
                            'type': 'scatter',
                            'name': res['column']
                        }],
                        'layout': {
                            'title': f'{res["column"]} Q-Q Plot',
                            'xaxis': {'title': '理论分位数'},
                            'yaxis': {'title': '样本分位数'}
                        }
                    })

                if chart_type in ['all', 'histogram']:
                    # 直方图
                    charts.append({
                        'data': [{
                            'x': col_data.tolist(),
                            'type': 'histogram',
                            'name': res['column'],
                            'nbinsx': 30
                        }],
                        'layout': {
                            'title': f'{res["column"]} 直方图',
                            'xaxis': {'title': res['column']},
                            'yaxis': {'title': '频数'}
                        }
                    })

                if chart_type in ['all', 'box']:
                    # 箱线图
                    charts.append({
                        'data': [{
                            'y': col_data.tolist(),
                            'type': 'box',
                            'name': res['column']
                        }],
                        'layout': {
                            'title': f'{res["column"]} 箱线图',
                            'yaxis': {'title': res['column']}
                        }
                    })

        save_result(session_id, 'distribution_diagnostics', {'results': results, 'charts': charts})

        return jsonify({
            'success': True,
            'results': results,
            'charts': charts
        })
    
    except Exception as e:
        traceback.print_exc()
        return analysis_error(e)


def run_r_mice_request(sid, df, var_types, spec, policy):
    from pathlib import Path
    import hashlib
    import shutil
    from src.analysis.r_mice_bridge import build_request, run_mice, calibration_status
    targets = spec.get('target_columns', [])
    predictors = spec.get('predictor_columns', [])
    if (not isinstance(targets, list) or not isinstance(predictors, list) or not targets
            or any(not isinstance(c, str) or c not in df for c in targets + predictors)
            or len(set(targets + predictors)) != len(targets + predictors)):
        raise ValueError('请明确选择不重复、不交叉的目标和预测变量')
    methods = spec.get('methods', {})
    if not isinstance(methods, dict) or set(methods) != set(targets):
        raise ValueError('请为每个插补目标明确指定R方法')
    selected = targets + predictors
    kind_map = {'numeric_continuous': 'numeric', 'numeric_discrete': 'numeric',
                'categorical': 'categorical', 'boolean': 'categorical'}
    types = {c: kind_map.get(var_types.get(c)) for c in selected}
    levels = spec.get('ordered_levels', {})
    if not isinstance(levels, dict) or any(c not in selected for c in levels):
        raise ValueError('有序分类配置必须属于本次选择的字段')
    for c in levels:
        if types[c] != 'categorical': raise ValueError('仅分类字段可设置为有序分类')
        types[c] = 'ordered'
    predictor_map = spec.get('predictor_map', {c: [v for v in selected if v != c] for c in targets})
    if (not isinstance(predictor_map, dict) or set(predictor_map) != set(targets)
            or any(not isinstance(v, list) or any(c not in selected for c in v) for v in predictor_map.values())):
        raise ValueError('逐目标预测变量配置与所选字段不一致')
    # df has already been normalized with the user's per-column missing policy.
    # Do not run default text missing rules a second time.
    payload = build_request(df, types, methods, predictor_map, levels=levels,
                            m=spec.get('n_imputations', spec.get('m', 5)),
                            maxit=spec.get('max_iter', 10), seed=spec.get('seed', 42), missing_tokens=())
    payload['source_missing_policy'] = policy
    runtime = app.config.get('MEDSTAT_RSCRIPT') or os.environ.get('MEDSTAT_RSCRIPT') or shutil.which('Rscript')
    if not runtime or not Path(runtime).is_file():
        raise ValueError('R运行环境未配置：请设置MEDSTAT_RSCRIPT指向已安装的Rscript')
    folder = Path(get_session_dir(sid))
    run_dir = folder / ('r_mice_' + uuid.uuid4().hex)
    output = run_mice(payload, run_dir, runtime)
    datasets = []
    for completed in output.pop('completed'):
        restored = df.copy()
        for column in payload['columns']:
            name = column['name']
            if name not in targets: continue
            vals = completed[column['id']]
            if column['type'] != 'numeric':
                labels = dict(zip(column['levels'], [v['value'] for v in column['level_labels']]))
                vals = [labels[v] for v in vals]
            restored[name] = vals
        datasets.append(restored)
    hashes = {}
    for i, data in enumerate(datasets):
        path = folder / f'imputed_{i}.pkl'
        data.to_pickle(path)
        hashes[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    artifacts = []
    for path in sorted(run_dir.iterdir()):
        if path.is_file():
            relative = path.relative_to(folder).as_posix()
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            hashes[relative] = digest
            artifacts.append({'path': relative, 'sha256': digest})
    before = int(df.isna().sum().sum())
    after = int(datasets[0].isna().sum().sum())
    validation_status, validation_note = calibration_status(methods)
    result = dict(engine='r_mice', validation_status=validation_status,
                  validation_note=validation_note,
                  dataset_hashes=hashes, artifacts=artifacts, r_diagnostics=output,
                  target_columns=targets, predictor_columns=predictors, m=len(datasets),
                  excluded_columns=[c for c in df if c not in selected],
                  remaining_missing_note='未纳入列保留原数据，可能仍有缺失。',
                  before_missing=before, after_missing=after, comparison=[], rubin_stats=[],
                  mean_comparison_chart={'data': [], 'layout': {'title': 'R插补：诊断记录见导出文件'}},
                  missing_chart={'data': [{'type': 'bar', 'x': ['插补前', '插补后'], 'y': [before, after]}], 'layout': {}},
                  distribution_charts=[])
    save_result(sid, 'missing_policy', policy)
    save_result(sid, 'mice_results', result)
    return jsonify(success=True, **result)


@app.route('/api/mice-impute', methods=['POST'])
def mice_impute():
    """MICE多重插补"""
    try:
        session_id = session.get('id')
        
        if not session_id:
            return jsonify({'error': '没有上传数据'}), 400

        df, var_types = load_data(session_id, raw=True)
        
        if df is None or var_types is None:
            return jsonify({'error': '数据加载失败'}), 400

        # 修复：处理Content-Type不正确的情况
        request_data = request.get_json(silent=True) or {}
        
        n_imputations = request_data.get('n_imputations', request_data.get('m', 5))
        max_iter = request_data.get('max_iter', 10)
        strategy = request_data.get('strategy', 'bayesian_ridge')

        
        policy = request_data.get('missing_codes', load_result(session_id, 'missing_policy') or {})
        df = MissingDataAnalyzer(df, missing_codes=policy).normalized_data()
        selected_roles=[request_data.get('target_columns', []),request_data.get('predictor_columns', [])]
        selected_fields=[column for group in selected_roles if isinstance(group,list) for column in group if isinstance(column,str)]
        for column in selected_fields:
            if column in df and df[column].map(lambda v:isinstance(v,str) and v.startswith('【结构性不适用】')).any():
                raise ValueError(f'{column}：含结构性不适用，当前插补引擎不支持此列的逐单元格适用范围，请排除此变量')
        if strategy == 'r_mice':
            return run_r_mice_request(session_id, df, var_types, request_data, policy)
        targets = request_data.get('target_columns', [])
        predictors = request_data.get('predictor_columns', [])
        if (not isinstance(targets, list) or not isinstance(predictors, list) or not targets
                or any(not isinstance(c, str) or c not in df for c in targets + predictors)
                or len(set(targets + predictors)) != len(targets + predictors)):
            return jsonify({'error': '请明确选择插补目标和预测变量；不能为空目标、重复或交叉选择变量'}), 400
        if any(var_types.get(c) != 'numeric_continuous' for c in targets):
            return jsonify({'error': '当前引擎的插补目标仅支持连续数值；分类目标需要专用模型'}), 400
        for c in targets:
            if not df[c].isna().any() or df[c].notna().sum() < 2:
                return jsonify({'error': f'{c}：目标须有缺失且至少两个观测值；全缺失列不能估计'}), 400
        if any(df[c].isna().any() for c in predictors):
            return jsonify({'error': '仅作预测变量的列必须完整；有缺失的连续变量请作为插补目标，分类缺失当前不支持'}), 400
        if len(targets + predictors) < 2:
            return jsonify({'error': '至少需要另一个目标或预测变量构建条件模型'}), 400
        original_df = df.copy()
        excluded = [c for c in df if c not in targets + predictors]
        from src.core.analysis_data import prepare_analysis
        working_df, _ = prepare_analysis(df[targets], {c: var_types[c] for c in targets})
        working_types = {c: 'numeric_continuous' for c in targets}
        predictor_encoding = {}
        for index, column in enumerate(predictors):
            kind = var_types.get(column)
            if kind in ('numeric_continuous', 'numeric_discrete'):
                prepared, _ = prepare_analysis(df[[column]], {column: kind})
                block = prepared
            elif kind in ('categorical', 'boolean'):
                prepared, _ = prepare_analysis(df[[column]], {column: kind})
                block = pd.get_dummies(prepared[column], drop_first=True, dtype=float)
                if block.shape[1] == 0:
                    return jsonify({'error': f'{column}：常量不能提供预测信息'}), 400
            else:
                return jsonify({'error': f'{column}：文本、日期和标识列不直接作为预测变量，请先定义有意义的变量'}), 400
            predictor_encoding[column] = [str(c) for c in block.columns]
            for j in range(block.shape[1]):
                name = f'__mi_predictor_{index}_{j}'
                while name in working_df: name = '_' + name
                working_df[name] = block.iloc[:, j].to_numpy()
                working_types[name] = 'numeric_discrete'
        imputer = MICEImputer(working_df, working_types, n_imputations=n_imputations,
                             max_iter=max_iter, strategy=strategy)
        completed = imputer.impute()
        imputed_datasets = []
        for dataset in completed:
            restored = original_df.copy()
            for column in targets: restored[column] = dataset[column]
            imputed_datasets.append(restored)
        save_result(session_id, 'missing_policy', policy)
        comparison = imputer.get_comparison()
        

        # 计算插补前后缺失数量
        before_missing = int(df.isnull().sum().sum())
        after_missing = int(imputed_datasets[0].isnull().sum().sum())
        

        # 保存插补数据集
        session_dir = get_session_dir(session_id)
        for i, ds in enumerate(imputed_datasets):
            ds_path = os.path.join(session_dir, f'imputed_{i}.pkl')
            ds.to_pickle(ds_path)

        # 构建比较表格数据（修复：检查comparison是否为None）
        comp_data = []
        if comparison is not None:
            for var, row_data in comparison.items():
                comp_data.append({
                    'variable': var,
                    'original_missing': row_data.get('original_missing', 0),
                    'original_mean': row_data.get('original_mean', 0),
                    'original_std': row_data.get('original_std', 0),
                    'imputed_mean': row_data.get('imputed_mean', 0),
                    'imputed_std': row_data.get('imputed_std', 0),
                    'imputed_values_mean': row_data.get('imputed_values_mean')
                })

        # Pool actual per-dataset estimates and variances via the shared implementation.
        rubin_stats = imputer.pooled_means()

        # 生成均值比较图表
        mean_comparison_chart = {}
        if comparison is not None:
            variables = list(comparison.keys())
            original_means = [comparison[var].get('original_mean', 0) for var in variables]
            imputed_means = [comparison[var].get('imputed_mean', 0) for var in variables]

            mean_comparison_chart = {
                'data': [
                    {'x': variables, 'y': original_means, 'name': '原始均值', 'type': 'bar'},
                    {'x': variables, 'y': imputed_means, 'name': '插补后均值', 'type': 'bar'}
                ],
                'layout': {
                    'title': '插补前后均值对比',
                    'barmode': 'group',
                    'xaxis': {'title': '变量'},
                    'yaxis': {'title': '均值'}
                }
            }

        # 生成缺失数量图表
        missing_chart = {
            'data': [{
                'x': ['插补前', '插补后'],
                'y': [before_missing, after_missing],
                'type': 'bar',
                'marker': {'color': ['#ff6b6b', '#4ecdc4']}
            }],
            'layout': {
                'title': '缺失值数量对比',
                'xaxis': {'title': '状态'},
                'yaxis': {'title': '缺失数量'}
            }
        }

        # 生成分布对比图表
        distribution_charts = []
        numeric_cols = targets
        for col in numeric_cols[:5]:  # 限制图表数量
            orig_data = df[col].dropna().values
            if len(orig_data) > 0:
                imputed_data = imputed_datasets[0][col].dropna().values
                if len(imputed_data) > 0:
                    distribution_charts.append({
                        'data': [
                            {'x': orig_data.tolist(), 'name': '原始', 'type': 'histogram', 'opacity': 0.7},
                            {'x': imputed_data.tolist(), 'name': '插补后', 'type': 'histogram', 'opacity': 0.7}
                        ],
                        'layout': {
                            'title': f'{col} 分布对比',
                            'barmode': 'overlay',
                            'xaxis': {'title': col},
                            'yaxis': {'title': '频数'}
                        }
                    })

        import hashlib
        dataset_hashes = {}
        for i in range(len(imputed_datasets)):
            with open(os.path.join(session_dir, f'imputed_{i}.pkl'), 'rb') as source:
                dataset_hashes[f'imputed_{i}.pkl'] = hashlib.sha256(source.read()).hexdigest()
        result_data = {
            'dataset_hashes': dataset_hashes,
            'target_columns': targets,
            'predictor_columns': predictors,
            'predictor_encoding': predictor_encoding,
            'excluded_columns': excluded,
            'remaining_missing_note': '排除列原样保留，可能仍有缺失；未自动删除或填零',
            'before_missing': before_missing,
            'after_missing': after_missing,
            'm': len(imputed_datasets),
            'inference_status': 'multiple_imputation' if len(imputed_datasets) > 1 else 'single_completed_dataset_no_mi_inference',
            'comparison': comp_data,
            'rubin_stats': rubin_stats,
            'mean_comparison_chart': mean_comparison_chart,
            'missing_chart': missing_chart,
            'distribution_charts': distribution_charts
        }

        save_result(session_id, 'mice_results', result_data)
        
        return jsonify({
            'success': True,
            **result_data
        })
    
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    except Exception as e:
        traceback.print_exc()
        return analysis_error(e)


@app.route('/api/mice-regression', methods=['POST'])
def mice_regression():
    try:
        import hashlib
        import io
        from src.core import result_store
        sid = session.get('id')
        if not sid:
            raise ValueError('请先上传数据并完成多重插补')
        source, types = load_data(sid)
        parent = load_result(sid, 'mice_results')
        if not parent or parent.get('m',0) < 2 or not parent.get('dataset_hashes'):
            raise ValueError('请重新运行至少两份插补，以建立数据版本记录')
        if parent.get('engine') == 'r_mice':
            from pathlib import Path
            import shutil
            from src.analysis.r_mice_bridge import pooled_ols
            folder = get_session_dir(sid)
            state = result_store.status(folder, 'mice_results')
            if state['state'] != 'current': raise ValueError('插补结果已过期，请重新运行')
            runtime = app.config.get('MEDSTAT_RSCRIPT') or os.environ.get('MEDSTAT_RSCRIPT') or shutil.which('Rscript')
            if not runtime or not Path(runtime).is_file(): raise ValueError('R运行环境未配置')
            spec = request.get_json(silent=True) or {}
            result = pooled_ols(parent, folder, Path(folder)/('r_pool_'+uuid.uuid4().hex), runtime,
                                spec.get('outcome'), spec.get('predictors'))
            result['parent_runs'] = {'mice_results':state['run_id']}
            current = result_store.status(folder, 'mice_results')
            if current['state'] != 'current' or current.get('run_id') != state['run_id']:
                raise ValueError('计算期间插补结果已改变，请重新运行')
            save_result(sid, 'mice_regression', result)
            return jsonify(success=True, **result)
        folder = get_session_dir(sid)
        parent_id = result_store.status(folder, 'mice_results')['run_id']
        datasets = []
        for i in range(parent['m']):
            name = f'imputed_{i}.pkl'
            with open(os.path.join(folder,name),'rb') as handle:
                content = handle.read()
            if hashlib.sha256(content).hexdigest() != parent['dataset_hashes'].get(name):
                raise ValueError('插补数据版本不一致，请重新插补')
            datasets.append(pd.read_pickle(io.BytesIO(content)))
        specification = request.get_json(silent=True) or {}
        fields = [specification.get('outcome')] + (specification.get('predictors') if isinstance(specification.get('predictors'),list) else [])
        if any(c not in parent.get('target_columns',[]) + parent.get('predictor_columns',[]) for c in fields):
            raise ValueError('模型字段必须纳入本次插补模型；请重新设置目标及预测变量')
        engine = MICEImputer(source, types)
        engine.imputed_datasets = datasets
        result = engine.pooled_ols(specification.get('outcome'), specification.get('predictors'))
        result['validation_status'] = 'experimental_undercoverage_observed'
        result['validation_note'] = '初步MAR模拟存在区间欠覆盖；当前引擎暂不用于正式统计推断'
        result['parent_runs'] = {'mice_results':parent_id}
        if result_store.status(folder,'mice_results').get('run_id') != parent_id:
            raise ValueError('计算期间插补结果已改变，请重新运行')
        save_result(sid, 'mice_regression', result)
        return jsonify({'success':True, **result})
    except Exception as error:
        return analysis_error(error)


@app.route('/api/tableone', methods=['POST'])
def generate_tableone():
    """生成TableOne基线特征表"""
    try:
        session_id = session.get('id')
        if not session_id:
            return jsonify({'error': '没有上传数据'}), 400

        request_data = request.get_json(silent=True) or {}
        selected = request_data.get('columns')
        if selected is not None:
            if not isinstance(selected, list) or not selected:
                raise ValueError('分析字段必须是非空列表')
            selected = selected + ([request_data['group_by']] if request_data.get('group_by') else [])
        df, var_types = load_analysis_data(session_id, columns=selected)
        if df is None or var_types is None:
            return jsonify({'error': '数据加载失败'}), 400

        # 修复：处理Content-Type不正确的情况
        request_data = request.json if request.json else {}
        strata = request_data.get('group_by', None)
        pval = request_data.get('pval', True)
        smd = request_data.get('smd', True)

        table_one = TableOne(df, var_types, strata=strata, pval=pval,
                             summary=request_data.get('summary', 'mean_sd'),
                             numeric_method=request_data.get('numeric_method', 'mean'),
                             variable_options=request_data.get('variable_options'))
        result = table_one.generate()

        # 转换为前端期望的格式
        headers = ['变量']
        rows = []

        if strata:
            groups = list(df[strata].dropna().unique())
            headers.extend([str(g) for g in groups])
            if pval:
                headers.append('P值')
            if smd and len(groups) == 2:
                headers.append('SMD')
        else:
            headers.append('总体')

        # 计算SMD
        smd_values = {}
        if smd and strata and len(groups) == 2:
            for var in table_one.numeric_vars:
                var_data = result['table'][result['table']['variable'] == var]
                if len(var_data) >= 2:
                    try:
                        vals = {}
                        for g in groups:
                            row = var_data[var_data['group'] == str(g)]
                            if len(row) > 0:
                                vals[g] = {
                                    'mean': row['mean'].iloc[0],
                                    'std': row['sd'].iloc[0]
                                }
                        if len(vals) == 2:
                            g1, g2 = list(vals.keys())
                            mean_diff = vals[g1]['mean'] - vals[g2]['mean']
                            pooled_std = np.sqrt((vals[g1]['std']**2 + vals[g2]['std']**2) / 2)
                            if pooled_std > 0:
                                smd_values[var] = abs(mean_diff / pooled_std)
                    except:
                        pass

        # 处理数值变量
        for var in table_one.numeric_vars:
            var_data = result['table'][result['table']['variable'] == var]

            if strata:
                row_values = [f'{var}']
                for g in groups:
                    group_row = var_data[var_data['group'] == str(g)]
                    if len(group_row) > 0:
                        row_values.append(group_row['display'].iloc[0])
                    else:
                        row_values.append('-')
                if pval:
                    p_row = next((p for p in result['p_values'] if p['variable'] == var), None)
                    if p_row and p_row.get('p_value') is not None and np.isfinite(p_row['p_value']):
                        row_values.append(f"{p_row['p_value']:.4f}")
                    elif p_row:
                        row_values.append('不可估计')
                    else:
                        row_values.append('-')
                if smd and len(groups) == 2:
                    smd_val = smd_values.get(var)
                    if smd_val is not None:
                        row_values.append(f"{smd_val:.4f}")
                    else:
                        row_values.append('-')
                rows.append(row_values)
            else:
                if len(var_data) > 0:
                    rows.append([var, var_data['display'].iloc[0]])

        # 处理分类变量
        for var in table_one.categorical_vars:
            var_data = result['table'][result['table']['variable'] == var]
            levels = sorted(var_data['level'].unique())

            for level in levels:
                level_data = var_data[var_data['level'] == str(level)]

                if strata:
                    row_values = [f'{var}: {level}']
                    for g in groups:
                        group_row = level_data[level_data['group'] == str(g)]
                        if len(group_row) > 0:
                            row_values.append(group_row['display'].iloc[0])
                        else:
                            row_values.append('-')
                    if pval and level == levels[0]:
                        p_row = next((p for p in result['p_values'] if p['variable'] == var), None)
                        if p_row and p_row.get('p_value') is not None and np.isfinite(p_row['p_value']):
                            row_values.append(f"{p_row['p_value']:.4f}")
                        elif p_row:
                            row_values.append('不可估计')
                        else:
                            row_values.append('-')
                    else:
                        if pval:
                            row_values.append('')
                    if smd and len(groups) == 2:
                        if level == levels[0]:
                            smd_val = smd_values.get(var)
                            if smd_val is not None:
                                row_values.append(f"{smd_val:.4f}")
                            else:
                                row_values.append('-')
                        else:
                            row_values.append('')
                    rows.append(row_values)
                else:
                    if len(level_data) > 0:
                        rows.append([f'{var}: {level}', level_data['display'].iloc[0]])

        tableone_result = {
            'headers': headers, 'rows': rows, 'n': len(df),
            'configuration': result['configuration'], 'tests': result['p_values']
        }
        save_result(session_id, 'tableone', tableone_result)
        return jsonify({'success': True, **tableone_result})

    except Exception as e:
        traceback.print_exc()
        return analysis_error(e)


GROUP_CHART_LIMIT = 20  # charts returned per request; the rest are rendered on demand via /api/group-chart


def _group_box_chart(df, group_var, groups, var_name):
    x_values, y_values = [], []
    for g in groups:
        group_vals = df[df[group_var] == g][var_name].dropna()
        x_values.extend([str(g)] * len(group_vals))
        y_values.extend(group_vals.tolist())
    return {'title': f'{var_name} 按 {group_var} 分组', 'variable': var_name, 'chart_kind': 'box',
            'data': [{'type': 'box', 'x': x_values, 'y': y_values, 'name': var_name}],
            'layout': {'title': f'{var_name} 分布', 'xaxis': {'title': group_var}, 'yaxis': {'title': var_name}}}


def _group_bar_chart(result, group_var, groups, var_name):
    chart_data = {'title': f'{var_name} 按 {group_var} 分组', 'variable': var_name, 'chart_kind': 'bar', 'data': [],
                  'layout': {'title': f'{var_name} 分布', 'barmode': 'group',
                             'xaxis': {'title': group_var}, 'yaxis': {'title': '计数'}}}
    all_levels = set()
    for g in groups:
        group_key = str(g)
        if group_key in result['groups']:
            all_levels.update(result['groups'][group_key].keys())
    for level in sorted(all_levels, key=str):
        y = []
        for g in groups:
            group_key = str(g)
            y.append(result['groups'][group_key][level]['n'] if group_key in result['groups'] and level in result['groups'][group_key] else 0)
        chart_data['data'].append({'type': 'bar', 'x': [str(g) for g in groups], 'y': y, 'name': str(level)})
    return chart_data


@app.route('/api/group-chart', methods=['POST'])
def group_chart():
    """One group-analysis chart on demand (the full run returns at most GROUP_CHART_LIMIT)."""
    try:
        sid = session.get('id')
        if not sid: raise ValueError('没有上传数据')
        body = request.get_json(silent=True) or {}
        group_var, var = body.get('group_by'), body.get('variable')
        if not group_var or not var: raise ValueError('没有指定分组变量或分析变量')
        df, var_types = load_analysis_data(sid, [var, group_var])
        groups = list(df[group_var].dropna().unique())
        if len(groups) < 2: raise ValueError('分组变量不足两个组')
        var_type = var_types.get(var)
        if var_type in ('numeric_continuous', 'numeric_discrete'):
            return jsonify(success=True, **_group_box_chart(df, group_var, groups, var))
        if var_type in ('categorical', 'boolean'):
            result = GroupAnalyzer(df, var_types, group_var).analyze_categorical(var)
            return jsonify(success=True, **_group_bar_chart(result, group_var, groups, var))
        raise ValueError('该变量类型不支持分组图表')
    except Exception as error:
        return analysis_error(error)


@app.route('/api/group-analysis', methods=['POST'])
def group_analysis():
    """分组分析"""
    try:
        session_id = session.get('id')
        if not session_id:
            return jsonify({'error': '没有上传数据'}), 400
        
        request_data = request.get_json(silent=True) or {}
        selected = request_data.get('columns')
        if selected is not None:
            if not isinstance(selected, list) or not selected:
                raise ValueError('分析字段必须是非空列表')
            selected = selected + ([request_data['group_by']] if request_data.get('group_by') else [])
        df, var_types = load_analysis_data(session_id, columns=selected)
        if df is None or var_types is None:
            return jsonify({'error': '数据加载失败'}), 400
        
        # 修复：处理Content-Type不正确的情况
        request_data = request.json if request.json else {}
        group_var = request_data.get('group_by')
        
        if not group_var:
            return jsonify({'error': '没有指定分组变量'}), 400
        
        analyzer = GroupAnalyzer(df, var_types, group_var)
        results = analyzer.analyze_all()
        
        # 转换为前端期望的格式
        methods = []
        stats_headers = ['变量']
        groups = list(df[group_var].dropna().unique())
        stats_headers.extend([str(g) for g in groups])
        stats_headers.append('统计量')
        stats_headers.append('方法')
        stats_rows = []
        charts = []
        charts_total = 0
        diag = DistributionDiagnostics(df, var_types)
        
        for result in results:
            var_name = result['variable']
            
            # 确定分布和统计方法
            if result['type'] == 'numeric':
                # 使用分布诊断结果
                diag_result = diag.test_normality(var_name)
                distribution = diag_result.get('primary', {}).get('interpretation', '不可估计')
                comparison = request_data.get('numeric_method', 'mean')
                if comparison not in ('mean', 'rank'):
                    raise ValueError('数值比较方法必须为mean或rank')
                if len(groups) == 2:
                    method, test_key = (('Welch独立样本t检验', 'welch_t_test') if comparison == 'mean'
                                        else ('Mann-Whitney U检验', 'mann_whitney_u'))
                else:
                    method, test_key = (('单因素方差分析（共同方差）', 'anova') if comparison == 'mean'
                                        else ('Kruskal-Wallis检验', 'kruskal_wallis'))

                statistic = '-'
                if 'tests' in result and test_key in result['tests']:
                    statistic = estimate_text(result['tests'][test_key]['statistic'], 3)
                
                methods.append({
                    'variable': var_name,
                    'distribution': distribution,
                    'group_count': len(groups),
                    'statistic': statistic,
                    'method': method,
                    'reason': result.get('tests', {}).get(test_key, {}).get('reason')
                })
                
                # 构建统计表格行
                row_data = [var_name]
                for g in groups:
                    group_key = str(g)
                    if group_key in result['groups']:
                        g_data = result['groups'][group_key]
                        row_data.append(f"{estimate_text(g_data['mean'])} ({estimate_text(g_data['sd'])})")
                    else:
                        row_data.append('-')
                row_data.append(statistic)
                row_data.append(method)
                stats_rows.append(row_data)
                
                charts_total += 1
                if len(charts) < GROUP_CHART_LIMIT:
                    charts.append(_group_box_chart(df, group_var, groups, var_name))
                
            else:
                # 分类变量
                methods.append({
                    'variable': var_name,
                    'distribution': '-',
                    'group_count': len(groups),
                    'statistic': '-',
                    'method': result.get('tests', {}).get('selected_method', {}).get('method', '不可估计')
                })
                
                # 构建统计表格行
                row_data = [var_name]
                for g in groups:
                    group_key = str(g)
                    if group_key in result['groups']:
                        level_strs = []
                        for level, level_data in result['groups'][group_key].items():
                            level_strs.append(f"{level}: {level_data['n']} ({level_data['percent']}%)")
                        row_data.append(', '.join(level_strs))
                    else:
                        row_data.append('-')
                
                statistic = '-'
                selected = result.get('tests', {}).get('selected_method', {})
                if selected.get('statistic') is not None and np.isfinite(selected['statistic']):
                    statistic = f"{selected['statistic']:.3f}"
                
                row_data.append(statistic)
                row_data.append(result.get('tests', {}).get('selected_method', {}).get('method', '不可估计'))
                stats_rows.append(row_data)
                
                charts_total += 1
                if len(charts) < GROUP_CHART_LIMIT:
                    charts.append(_group_bar_chart(result, group_var, groups, var_name))
        
        group_result = {
            'methods': methods,
            'stats_headers': stats_headers,
            'stats_rows': stats_rows,
            'charts': charts,
            'charts_total': charts_total,
            'group_var': group_var,
            'analysis_results': results
        }
        
        save_result(session_id, 'group_analysis', group_result)
        
        return jsonify({
            'success': True,
            'methods': methods,
            'stats_headers': stats_headers,
            'stats_rows': stats_rows,
            'charts': charts,
            'charts_total': charts_total,
            'group_var': group_var,
            'analysis_results': results
        })
    
    except Exception as e:
        traceback.print_exc()
        return analysis_error(e)


@app.route('/api/correlation-analysis', methods=['POST'])
def correlation_analysis():
    """相关性分析"""
    try:
        session_id = session.get('id')
        if not session_id:
            return jsonify({'error': '没有上传数据'}), 400
        
        source, source_types = load_data(session_id)
        if source is None:
            raise ValueError('请先上传数据')
        selected = (request.get_json(silent=True) or {}).get('columns')
        if selected is None:
            selected = [c for c in source if source_types.get(c) in ('numeric_continuous', 'numeric_discrete')]
        df, var_types = load_analysis_data(session_id, columns=selected)
        if df is None or var_types is None:
            return jsonify({'error': '数据加载失败'}), 400
        
        # 修复：处理Content-Type不正确的情况
        request_data = request.json if request.json else {}
        method = request_data.get('method', 'pearson')
        
        analyzer = CorrelationAnalyzer(df, var_types)
        results = analyzer.calculate_all(method=method)
        pairwise = analyzer.pairwise_analysis()
        
        if not results:
            return jsonify({'error': '数值变量不足，无法进行相关性分析'}), 400
        
        # 构建热力图数据
        variables = results['variables']
        corr_matrix = results['correlation_matrix']
        
        z_values = []
        for var1 in variables:
            row = []
            for var2 in variables:
                row.append(corr_matrix[var1][var2])
            z_values.append(row)
        
        heatmap = {
            'data': [{
                'type': 'heatmap',
                'x': variables,
                'y': variables,
                'z': z_values,
                'colorscale': 'RdBu',
                'zmin': -1,
                'zmax': 1,
                'text': z_values,
                'hoverongaps': False
            }],
            'layout': {
                'title': f'{method.capitalize()} 相关系数热力图',
                'xaxis': {'title': '', 'tickangle': -45},
                'yaxis': {'title': ''}
            }
        }
        
        # 构建详情表格
        details = []
        for pair in pairwise:
            var1, var2 = pair['x'], pair['y']
            corr_result = None
            
            if method == 'pearson' and pair['pearson']:
                corr_result = pair['pearson']
            elif method == 'spearman' and pair['spearman']:
                corr_result = pair['spearman']
            
            if corr_result:
                details.append({
                    'var1': var1,
                    'var2': var2,
                    'correlation': corr_result['coefficient'],
                    'p_value': corr_result['p_value'],
                    'significant': corr_result['p_value'] < 0.05
                })
        
        corr_result = {
            'heatmap': heatmap,
            'details': details,
            'method': method
        }
        
        save_result(session_id, 'correlation_analysis', corr_result)
        
        return jsonify({
            'success': True,
            'heatmap': heatmap,
            'details': details,
            'method': method
        })
    
    except Exception as e:
        traceback.print_exc()
        return analysis_error(e)


@app.route('/api/visualize/histogram/<column>')
def visualize_histogram(column):
    """获取直方图数据"""
    try:
        session_id = session.get('id')
        if not session_id:
            return jsonify({'error': '数据不完整'}), 400
        
        df, _ = load_data(session_id)
        if df is None:
            return jsonify({'error': '数据加载失败'}), 400
        
        data = Visualizer.prepare_histogram_data(df, column)
        
        return jsonify({'success': True, 'data': data})
    
    except Exception as e:
        traceback.print_exc()
        return analysis_error(e)


@app.route('/api/visualize/boxplot/<column>')
def visualize_boxplot(column):
    """获取箱线图数据"""
    try:
        session_id = session.get('id')
        if not session_id:
            return jsonify({'error': '数据不完整'}), 400
        
        df, _ = load_data(session_id)
        if df is None:
            return jsonify({'error': '数据加载失败'}), 400
        
        group_var = request.args.get('group_var')
        
        data = Visualizer.prepare_boxplot_data(df, column, group_var=group_var)
        
        return jsonify({'success': True, 'data': data})
    
    except Exception as e:
        traceback.print_exc()
        return analysis_error(e)


@app.route('/api/visualize/scatter')
def visualize_scatter():
    """获取散点图数据"""
    try:
        session_id = session.get('id')
        if not session_id:
            return jsonify({'error': '数据不完整'}), 400
        
        df, _ = load_data(session_id)
        if df is None:
            return jsonify({'error': '数据加载失败'}), 400
        
        x = request.args.get('x')
        y = request.args.get('y')
        
        if not x or not y:
            return jsonify({'error': '没有指定x和y变量'}), 400
        
        data = Visualizer.prepare_scatterplot_data(df, x, y)
        
        return jsonify({'success': True, 'data': data})
    
    except Exception as e:
        traceback.print_exc()
        return analysis_error(e)


@app.route('/api/export/all', methods=['POST'])
def export_all():
    """导出所有分析结果"""
    try:
        session_id = session.get('id')
        if not session_id:
            return jsonify({'error': '数据不完整'}), 400
        
        from src.core import result_store
        invalid = [r['result_name'] for r in result_store.statuses(get_session_dir(session_id)) if r['state'] != 'current']
        if invalid:
            raise ValueError('以下结果已过期、失败或未验证，暂不混合导出，请重新运行：' + '、'.join(invalid))

        if (request.get_json(silent=True) or {}).get('format', 'zip') == 'zip':
            from src.utils.run_export import export_runs
            folder = get_session_dir(session_id)
            dependency = result_store.revision(folder)
            records = []
            for meta in result_store.statuses(folder):
                with open(os.path.join(folder, 'analysis_runs', meta['run_id'] + '.json'), encoding='utf-8') as source:
                    records.append(json.load(source))
            output = export_runs(records, artifact_root=folder)
            if dependency != result_store.revision(folder):
                raise ValueError('导出期间数据或规则发生变化，请重新导出')
            return send_file(output, mimetype='application/zip', as_attachment=True,
                             download_name='medstat_registered_results.zip')

        # 准备会话数据
        session_data = {
            'id': session_id,
            'tableone': load_result(session_id, 'tableone'),
            'group_analysis': load_result(session_id, 'group_analysis'),
            'correlation_analysis': load_result(session_id, 'correlation_analysis'),
            'missing_analysis': load_result(session_id, 'missing_analysis'),
            'outlier_detection': load_result(session_id, 'outlier_detection'),
            'distribution_diagnostics': load_result(session_id, 'distribution_diagnostics'),
            'imputation_comparison': load_result(session_id, 'imputation_comparison')
        }
        
        format = request.json.get('format', 'zip')

        sheets_dict = Exporter.prepare_export_package(session_data)

        if format == 'zip':
            output = Exporter.export_to_zip(sheets_dict)
            filename = f"medstat_results_{pd.Timestamp.now().strftime('%Y%m%d_%H%M%S')}.zip"
            return send_file(
                output,
                mimetype='application/zip',
                as_attachment=True,
                download_name=filename
            )
        else:
            output = Exporter.export_multiple_sheets(sheets_dict, format=format)
            filename = f"medstat_results_{pd.Timestamp.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
            return send_file(
                output,
                mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                as_attachment=True,
                download_name=filename
            )
    
    except Exception as e:
        traceback.print_exc()
        return analysis_error(e)


@app.route('/api/export/data', methods=['POST'])
def export_data():
    """导出原始数据或插补后的数据"""
    try:
        session_id = session.get('id')
        if not session_id:
            return jsonify({'error': '数据不完整'}), 400
        
        # 修复：处理Content-Type不正确的情况
        request_data = request.json if request.json else {}
        format = request_data.get('format', 'csv')
        use_imputed = request_data.get('use_imputed', False)
        imputation_index = request_data.get('imputation_index', 0)
        
        if use_imputed:
            session_dir = get_session_dir(session_id)
            ds_path = os.path.join(session_dir, f'imputed_{imputation_index}.pkl')
            from src.core import result_store
            parent = load_result(session_id, 'mice_results')
            if not parent or type(imputation_index) is not int or not 0 <= imputation_index < parent.get('m', 0):
                raise ValueError('请选择当前有效插补运行中的数据集索引')
            if result_store.status(session_dir, 'mice_results')['state'] != 'current':
                raise ValueError('插补结果已过期或文件已变更，请重新插补')
            if not os.path.isfile(ds_path):
                raise ValueError('插补数据文件不存在，请重新插补')
            df = pd.read_pickle(ds_path)
        else:
            df, _ = load_data(session_id)
        
        if df is None:
            return jsonify({'error': '数据加载失败'}), 400
        
        output = Exporter.export_dataframe(df, format=format)
        
        if format == 'csv':
            mimetype = 'text/csv'
            filename = f"data_{pd.Timestamp.now().strftime('%Y%m%d_%H%M%S')}.csv"
        else:
            mimetype = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            filename = f"data_{pd.Timestamp.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
        
        return send_file(
            output,
            mimetype=mimetype,
            as_attachment=True,
            download_name=filename
        )
    
    except Exception as e:
        traceback.print_exc()
        return analysis_error(e)


@app.route('/api/apply-mice-dataset', methods=['POST'])
def apply_mice_dataset():
    """应用选定的MICE插补数据集"""
    try:
        session_id = session.get('id')
        if not session_id:
            return jsonify({'error': '没有可用的插补数据集'}), 400
        
        # 修复：处理Content-Type不正确的情况
        request_data = request.json if request.json else {}
        dataset_index = request_data.get('dataset_index', 0)
        from src.core import result_store
        parent = load_result(session_id, 'mice_results')
        if not parent or type(dataset_index) is not int or not 0 <= dataset_index < parent.get('m', 0):
            raise ValueError('请选择当前有效插补运行中的数据集索引')
        if result_store.status(get_session_dir(session_id), 'mice_results')['state'] != 'current':
            raise ValueError('插补结果已过期或文件已变更，请重新插补')

        session_dir = get_session_dir(session_id)
        ds_path = os.path.join(session_dir, f'imputed_{dataset_index}.pkl')
        
        if not os.path.exists(ds_path):
            return jsonify({'error': '无效的数据集索引'}), 400
        
        df = pd.read_pickle(ds_path)
        
        # Read-only completed-data preview; never replace the cleaning source.
        # 转换为前端期望的格式：对象数组
        data_list = df.where(pd.notnull(df), None).to_dict(orient='records')
        
        return jsonify({
            'success': True,
            'data': data_list,
            'row_count': len(df),
            'column_count': len(df.columns),
            'message': '仅查看所选完成集，未替换清洗副本或分析输入'
        })

    except Exception as e:
        traceback.print_exc()
        return analysis_error(e)


@app.route('/api/stratified-analysis', methods=['POST'])
def stratified_analysis():
    """Mantel-Haenszel分层分析"""
    try:
        session_id = session.get('id')
        if not session_id:
            return jsonify({'error': '没有上传数据'}), 400

        df, var_types = load_analysis_data(session_id)
        if df is None or var_types is None:
            return jsonify({'error': '数据加载失败'}), 400

        # 修复：处理Content-Type不正确的情况
        request_data = request.json if request.json else {}
        group_var = request_data.get('group_var')
        outcome_var = request_data.get('outcome_var')
        strata_var = request_data.get('strata_var')

        if not all([group_var, outcome_var, strata_var]):
            return jsonify({'error': '缺少必要参数'}), 400

        result = MantelHaenszelTest.test(df, group_var, outcome_var, strata_var)
        result['forest_plot'] = MantelHaenszelTest.generate_forest_plot_data(
            result['strata'], 
            result['pooled_or'], 
            result['pooled_or_ci']
        )

        save_result(session_id, 'stratified_analysis', result)

        return jsonify({'success': True, **result})

    except Exception as e:
        traceback.print_exc()
        return analysis_error(e)


@app.route('/api/sensitivity-analysis', methods=['POST'])
def sensitivity_analysis():
    """敏感性分析"""
    try:
        session_id = session.get('id')
        if not session_id:
            return jsonify({'error': '没有上传数据'}), 400

        df, var_types = load_analysis_data(session_id)
        if df is None or var_types is None:
            return jsonify({'error': '数据加载失败'}), 400

        # 修复：处理Content-Type不正确的情况
        request_data = request.json if request.json else {}
        outcome_var = request_data.get('outcome_var')
        group_var = request_data.get('group_var')
        missing_col = request_data.get('missing_col')

        if not all([outcome_var, group_var]):
            return jsonify({'error': '缺少必要参数'}), 400

        scenarios = SensitivityAnalyzer.extreme_case_analysis(
            df, outcome_var, group_var, missing_col
        )
        tipping = SensitivityAnalyzer.tipping_point_analysis(
            df, outcome_var, group_var, missing_col
        )

        result = {
            'scenarios': scenarios,
            'tipping_point': tipping,
            'sensitivity_plot': SensitivityAnalyzer.generate_sensitivity_plot(scenarios)
        }

        save_result(session_id, 'sensitivity_analysis', result)

        return jsonify({'success': True, **result})

    except Exception as e:
        traceback.print_exc()
        return analysis_error(e)


@app.route('/api/interaction-analysis', methods=['POST'])
def interaction_analysis():
    """交互作用分析"""
    try:
        session_id = session.get('id')
        if not session_id:
            return jsonify({'error': '没有上传数据'}), 400

        df, var_types = load_analysis_data(session_id)
        if df is None or var_types is None:
            return jsonify({'error': '数据加载失败'}), 400

        # 修复：处理Content-Type不正确的情况
        request_data = request.json if request.json else {}
        var1 = request_data.get('var1')
        var2 = request_data.get('var2')
        outcome_var = request_data.get('outcome_var')
        model_type = request_data.get('model_type', 'logistic')

        if not all([var1, var2, outcome_var]):
            return jsonify({'error': '缺少必要参数'}), 400

        result = InteractionAnalyzer.analyze(df, var1, var2, outcome_var, model_type)
        
        if 'error' not in result:
            result['interaction_plot'] = InteractionAnalyzer.generate_interaction_plot(
                df, var1, var2, outcome_var
            )

        save_result(session_id, 'interaction_analysis', result)

        return jsonify({'success': True, **result})

    except Exception as e:
        traceback.print_exc()
        return analysis_error(e)


@app.route('/api/categorical-test', methods=['POST'])
def categorical_test():
    """分类变量统计检验"""
    try:
        session_id = session.get('id')
        if not session_id:
            return jsonify({'error': '没有上传数据'}), 400

        df, var_types = load_analysis_data(session_id)
        if df is None or var_types is None:
            return jsonify({'error': '数据加载失败'}), 400

        # 修复：处理Content-Type不正确的情况
        request_data = request.json if request.json else {}
        var_name = request_data.get('var_name')
        group_var = request_data.get('group_var')
        method = request_data.get('method', 'auto')

        if not all([var_name, group_var]):
            return jsonify({'error': '缺少必要参数'}), 400

        # 构建列联表
        contingency_table = pd.crosstab(df[group_var], df[var_name])

        result = CategoricalTestSelector.select_test(contingency_table.values, method)
        result['contingency_table'] = contingency_table.values.tolist()
        result['row_labels'] = contingency_table.index.tolist()
        result['col_labels'] = contingency_table.columns.tolist()

        save_result(session_id, 'categorical_test', result)

        return jsonify({'success': True, **result})

    except Exception as e:
        traceback.print_exc()
        return analysis_error(e)


@app.route('/api/trend-test', methods=['POST'])
def trend_test():
    """Cochran-Armitage趋势检验"""
    try:
        session_id = session.get('id')
        if not session_id:
            return jsonify({'error': '没有上传数据'}), 400

        df, var_types = load_analysis_data(session_id)
        if df is None or var_types is None:
            return jsonify({'error': '数据加载失败'}), 400

        # 修复：处理Content-Type不正确的情况
        request_data = request.json if request.json else {}
        group_var = request_data.get('group_var')
        outcome_var = request_data.get('outcome_var')
        order = request_data.get('order', None)

        if not all([group_var, outcome_var]):
            return jsonify({'error': '缺少必要参数'}), 400

        # 构建列联表
        contingency_table = pd.crosstab(df[group_var], df[outcome_var])
        group_labels = contingency_table.index.tolist()

        result = CochranArmitageTest.test(group_labels, contingency_table.values, order)

        save_result(session_id, 'trend_test', result)

        return jsonify({'success': True, **result})

    except Exception as e:
        traceback.print_exc()
        return analysis_error(e)


@app.route('/api/model-evaluation', methods=['POST'])
def model_evaluation():
    """预测模型评估"""
    print("\n" + "="*60)
    print("【模型评估API】收到请求")
    print("="*60)
    try:
        session_id = session.get('id')
        print(f"Session ID: {session_id}")
        
        if not session_id:
            print("错误：没有上传数据")
            return jsonify({'error': '没有上传数据'}), 400

        df, var_types = load_data(session_id)
        print(f"数据加载: df={df is not None}, var_types={var_types is not None}")
        
        if df is None or var_types is None:
            print("错误：数据加载失败")
            return jsonify({'error': '数据加载失败'}), 400

        # 修复：处理Content-Type不正确的情况
        request_data = request.json if request.json else {}
        print(f"请求数据: {request_data}")
        
        outcome_var = request_data.get('outcome_var')
        prediction_var = request_data.get('prediction_var')
        threshold = request_data.get('threshold', 0.5)
        old_prediction_var = request_data.get('old_prediction_var')

        print(f"outcome_var: {outcome_var}")
        print(f"prediction_var: {prediction_var}")
        print(f"threshold: {threshold}")
        print(f"old_prediction_var: {old_prediction_var}")

        # 验证参数
        if not outcome_var or not prediction_var:
            print("错误：缺少必要参数")
            return jsonify({'error': '缺少必要参数：outcome_var 和 prediction_var'}), 400

        if outcome_var not in df.columns:
            print(f"错误：结果变量不存在 - {outcome_var}")
            return jsonify({'error': f'结果变量 {outcome_var} 不存在'}), 400

        if prediction_var not in df.columns:
            print(f"错误：预测变量不存在 - {prediction_var}")
            return jsonify({'error': f'预测变量 {prediction_var} 不存在'}), 400
        
        columns = [outcome_var, prediction_var] + ([old_prediction_var] if old_prediction_var else [])
        if any(c not in df for c in columns):
            return jsonify({'error': '所选变量不存在'}), 400
        complete = df[list(dict.fromkeys(columns))].dropna()
        unique_outcome = list(pd.unique(complete[outcome_var]))
        if len(unique_outcome) != 2:
            return jsonify({'error': f'完整记录中的结果变量必须恰好两类，当前 {len(unique_outcome)} 类；多分类需专用评估'}), 400
        positive = request_data.get('positive_label')
        if positive is None:
            if set(unique_outcome) == {0, 1}: positive = 1
            else: return jsonify({'error': '请明确选择阳性类别（事件），不能自动猜测编码方向'}), 400
        def matches_label(value):
            if isinstance(value, (bool, np.bool_)):
                return str(value).lower() == str(positive).lower()
            if isinstance(value, (int, float, np.number)):
                try: return float(value) == float(positive)
                except (ValueError, TypeError): return False
            return str(value) == str(positive)
        matching = [v for v in unique_outcome if matches_label(v)]
        if len(matching) != 1: return jsonify({'error': '阳性类别不唯一或不在结果变量中'}), 400
        y_true_binary = (complete[outcome_var] == matching[0]).astype(int).to_numpy()
        try:
            y_scores = pd.to_numeric(complete[prediction_var], errors='raise').to_numpy(dtype=float)
        except (ValueError, TypeError):
            return jsonify({'error': '预测变量必须是数值概率或0/1预测结果'}), 400
        if not np.isfinite(y_scores).all() or np.any((y_scores < 0) | (y_scores > 1)):
            return jsonify({'error': '本评估页面要求0至1的预测概率或0/1预测结果'}), 400

        # 检查是否需要比较
        if old_prediction_var and old_prediction_var in df.columns:
            old_probs = pd.to_numeric(complete[old_prediction_var], errors='raise').to_numpy(dtype=float)
            print("执行模型比较...")
            results = compare_models(y_true_binary, y_scores, old_probs, threshold)
        else:
            print("执行单模型评估...")
            results = evaluate_model(y_true_binary, y_scores, None, threshold)

        print(f"评估结果键: {results.keys() if isinstance(results, dict) else 'N/A'}")
        print("评估完成，返回成功")
        
        save_result(session_id, 'model_evaluation', results)

        return jsonify({'success': True, 'results': results, 'n_used': len(complete), 'n_dropped': len(df)-len(complete), 'positive_label': str(matching[0])})

    except Exception as e:
        print(f"错误异常: {type(e).__name__}: {str(e)}")
        traceback.print_exc()
        return analysis_error(e)


@app.route('/api/regression/ols', methods=['POST'])
def regression_ols():
    """OLS线性回归分析"""
    print("\n" + "="*60)
    print("【OLS回归API】收到请求")
    print("="*60)
    try:
        session_id = session.get('id')
        if not session_id:
            return jsonify({'error': '没有上传数据'}), 400

        request_data = request.get_json(silent=True) or {}
        df, var_types = load_regression_data(session_id, request_data)
        if df is None or var_types is None:
            return jsonify({'error': '数据加载失败'}), 400

        request_data = request.json if request.json else {}
        print(f"请求数据: {request_data}")

        formula = request_data.get('formula')
        y_var = request_data.get('y_var')
        X_vars = request_data.get('X_vars', [])
        add_constant = request_data.get('add_constant', True)

        print(f"formula: {formula}, y_var: {y_var}, X_vars: {X_vars}")

        analyzer = LinearRegressionAnalyzer(df, var_types)

        if formula:
            results = analyzer.fit_ols(formula=formula)
        elif y_var and X_vars:
            results = analyzer.fit_ols(y_var=y_var, X_vars=X_vars, add_constant=add_constant)
        else:
            return jsonify({'error': '需要提供formula或(y_var, X_vars)'}), 400

        print(f"OLS回归完成: success={results.get('success')}")

        if results.get('success'):
            save_result(session_id, 'ols_regression', results)

        return jsonify(results)

    except Exception as e:
        print(f"OLS回归异常: {type(e).__name__}: {str(e)}")
        traceback.print_exc()
        return analysis_error(e)


@app.route('/api/regression/logit', methods=['POST'])
def regression_logit():
    """Logistic回归分析"""
    print("\n" + "="*60)
    print("【Logistic回归API】收到请求")
    print("="*60)
    try:
        session_id = session.get('id')
        if not session_id:
            return jsonify({'error': '没有上传数据'}), 400

        request_data = request.get_json(silent=True) or {}
        df, var_types = load_regression_data(session_id, request_data)
        if df is None or var_types is None:
            return jsonify({'error': '数据加载失败'}), 400

        request_data = request.json if request.json else {}
        print(f"请求数据: {request_data}")

        formula = request_data.get('formula')
        y_var = request_data.get('y_var')
        X_vars = request_data.get('X_vars', [])
        add_constant = request_data.get('add_constant', True)

        print(f"formula: {formula}, y_var: {y_var}, X_vars: {X_vars}")

        analyzer = LogisticRegressionAnalyzer(df, var_types)

        if formula:
            results = analyzer.fit_logit(formula=formula)
        elif y_var and X_vars:
            results = analyzer.fit_logit(y_var=y_var, X_vars=X_vars, add_constant=add_constant)
        else:
            return jsonify({'error': '需要提供formula或(y_var, X_vars)'}), 400

        print(f"Logistic回归完成: success={results.get('success')}")

        if results.get('success'):
            save_result(session_id, 'logit_regression', results)

        return jsonify(results)

    except Exception as e:
        print(f"Logistic回归异常: {type(e).__name__}: {str(e)}")
        traceback.print_exc()
        return analysis_error(e)


@app.route('/api/regression/glm', methods=['POST'])
def regression_glm():
    """GLM广义线性回归"""
    print("\n" + "="*60)
    print("【GLM回归API】收到请求")
    print("="*60)
    try:
        session_id = session.get('id')
        if not session_id:
            return jsonify({'error': '没有上传数据'}), 400

        request_data = request.get_json(silent=True) or {}
        df, var_types = load_regression_data(session_id, request_data)
        if df is None or var_types is None:
            return jsonify({'error': '数据加载失败'}), 400

        request_data = request.json if request.json else {}
        print(f"请求数据: {request_data}")

        glm_type = request_data.get('type', 'poisson')
        formula = request_data.get('formula')
        y_var = request_data.get('y_var')
        X_vars = request_data.get('X_vars', [])

        print(f"glm_type: {glm_type}, formula: {formula}")

        analyzer = GLMAnalyzer(df, var_types)

        if glm_type == 'poisson':
            if formula:
                results = analyzer.fit_poisson(formula=formula)
            elif y_var and X_vars:
                results = analyzer.fit_poisson(y_var=y_var, X_vars=X_vars)
            else:
                return jsonify({'error': '需要提供formula或(y_var, X_vars)'}), 400
        elif glm_type == 'gamma':
            if formula:
                results = analyzer.fit_gamma(formula=formula)
            elif y_var and X_vars:
                results = analyzer.fit_gamma(y_var=y_var, X_vars=X_vars)
            else:
                return jsonify({'error': '需要提供formula或(y_var, X_vars)'}), 400
        else:
            return jsonify({'error': f'不支持的GLM类型: {glm_type}'}), 400

        print(f"GLM回归完成: success={results.get('success')}")

        if results.get('success'):
            save_result(session_id, f'{glm_type}_glm', results)

        return jsonify(results)

    except Exception as e:
        print(f"GLM回归异常: {type(e).__name__}: {str(e)}")
        traceback.print_exc()
        return analysis_error(e)


@app.route('/api/regression/diagnostics', methods=['POST'])
def regression_diagnostics():
    """回归诊断"""
    print("\n" + "="*60)
    print("【回归诊断API】收到请求")
    print("="*60)
    try:
        session_id = session.get('id')
        if not session_id:
            return jsonify({'error': '没有上传数据'}), 400

        ols_result = load_result(session_id, 'ols_regression')
        print(f"OLS结果加载: {ols_result is not None}")

        if not ols_result:
            return jsonify({'error': '请先运行OLS回归分析'}), 400

        residuals = np.array(ols_result.get('residuals', []))
        fitted = np.array(ols_result.get('fittedvalues', []))

        if len(residuals) == 0 or len(fitted) == 0:
            return jsonify({'error': '回归结果数据不完整'}), 400

        diagnostics = RegressionDiagnostics(residuals, fitted)

        request_data = request.json if request.json else {}
        test_type = request_data.get('test_type', 'all')

        if test_type == 'normality' or test_type == 'all':
            normality = diagnostics.normality_tests()
        else:
            normality = None

        if test_type == 'heteroskedasticity' or test_type == 'all':
            heteroskedasticity = diagnostics.heteroskedasticity_tests()
        else:
            heteroskedasticity = None

        if test_type == 'autocorrelation' or test_type == 'all':
            autocorrelation = diagnostics.autocorrelation_tests()
        else:
            autocorrelation = None

        if test_type == 'plots':
            plots = diagnostics.residual_plots()
        else:
            plots = None

        results = {
            'success': True,
            'normality': normality,
            'heteroskedasticity': heteroskedasticity,
            'autocorrelation': autocorrelation,
            'plots': plots
        }

        print(f"诊断完成")
        return jsonify(results)

    except Exception as e:
        print(f"回归诊断异常: {type(e).__name__}: {str(e)}")
        traceback.print_exc()
        return analysis_error(e)


@app.route('/api/stats/normality', methods=['POST'])
def stats_normality():
    """正态性检验"""
    print("\n" + "="*60)
    print("【正态性检验API】收到请求")
    print("="*60)
    try:
        session_id = session.get('id')
        if not session_id:
            return jsonify({'error': '没有上传数据'}), 400

        request_data = request.get_json(silent=True) or {}
        if request_data.get('test_all', False):
            source, types = load_data(session_id)
            selected = [c for c in source if types.get(c) in ('numeric_continuous','numeric_discrete')]
        else:
            selected = [request_data.get('variable')]
        df, var_types = load_analysis_data(session_id, columns=selected)
        if df is None:
            return jsonify({'error': '数据加载失败'}), 400

        request_data = request.json if request.json else {}
        variable = request_data.get('variable')
        test_all = request_data.get('test_all', False)

        if test_all:
            results = {}
            for col in df.columns:
                if var_types.get(col) in ['numeric_continuous', 'numeric_discrete']:
                    data = df[col].dropna().values
                    if len(data) >= 3:
                        results[col] = NormalityTests.all_tests(data)
            return jsonify({'success': True, 'results': results})
        elif variable:
            if variable not in df.columns:
                return jsonify({'error': f'变量 {variable} 不存在'}), 400
            data = df[variable].dropna().values
            if len(data) < 3:
                return jsonify({'error': '样本量至少需要3个'}), 400
            results = NormalityTests.all_tests(data)
            return jsonify({'success': True, 'variable': variable, 'results': results})
        else:
            return jsonify({'error': '需要提供variable或设置test_all=true'}), 400

    except Exception as e:
        print(f"正态性检验异常: {type(e).__name__}: {str(e)}")
        traceback.print_exc()
        return analysis_error(e)


@app.route('/api/stats/ttest', methods=['POST'])
def stats_ttest():
    """t检验"""
    print("\n" + "="*60)
    print("【t检验API】收到请求")
    print("="*60)
    try:
        session_id = session.get('id')
        if not session_id:
            return jsonify({'error': '没有上传数据'}), 400

        request_data = request.get_json(silent=True) or {}
        kind = request_data.get('type', 'independent')
        if kind == 'paired':
            selected = [request_data.get('group1'), request_data.get('group2')]
        elif kind == 'one_sample':
            selected = [request_data.get('continuous_var')]
        elif request_data.get('group_by'):
            selected = [request_data.get('continuous_var'), request_data['group_by']]
        else:
            selected = [request_data.get(k) for k in ('continuous_var','group1','group2')]
        df, var_types = load_analysis_data(session_id, columns=selected)
        if df is None:
            return jsonify({'error': '数据加载失败'}), 400

        request_data = request.json if request.json else {}
        test_type = request_data.get('type', 'independent')
        group1_var = request_data.get('group1')
        group2_var = request_data.get('group2')
        continuous_var = request_data.get('continuous_var')
        pop_mean = request_data.get('pop_mean')

        if test_type == 'independent':
            group_by = request_data.get('group_by')
            if group_by:
                if group_by not in df or continuous_var not in df:
                    return jsonify({'error': '请选择有效的分组变量和连续变量'}), 400
                levels = df[group_by].dropna().unique()
                if len(levels) != 2:
                    return jsonify({'error': '独立样本t检验要求恰好两个组'}), 400
                group1_data = df.loc[df[group_by] == levels[0], continuous_var].dropna().to_numpy(dtype=float)
                group2_data = df.loc[df[group_by] == levels[1], continuous_var].dropna().to_numpy(dtype=float)
            else:
                if not group1_var or not group2_var or not continuous_var:
                    return jsonify({'error': '需要分组变量或两个不重叠的0/1组指示变量'}), 400
                if ((df[group1_var] == 1) & (df[group2_var] == 1)).any():
                    return jsonify({'error': '独立样本两组包含相同记录，请选择不重叠的分组'}), 400
                group1_data = df.loc[df[group1_var] == 1, continuous_var].dropna().to_numpy(dtype=float)
                group2_data = df.loc[df[group2_var] == 1, continuous_var].dropna().to_numpy(dtype=float)
            if min(len(group1_data), len(group2_data)) < 2:
                return jsonify({'error': '每组样本量至少需要2个'}), 400
            results = MeanComparisonTests.ttest_independent(group1_data, group2_data)

        elif test_type == 'paired':
            if not group1_var or not group2_var:
                return jsonify({'error': '需要提供group1和group2'}), 400

            pairs = df[[group1_var, group2_var]].dropna()
            paired1 = pairs.iloc[:, 0].to_numpy(dtype=float)
            paired2 = pairs.iloc[:, 1].to_numpy(dtype=float)

            min_len = min(len(paired1), len(paired2))
            if min_len < 3:
                return jsonify({'error': '配对样本量至少需要3对'}), 400

            results = MeanComparisonTests.ttest_paired(paired1[:min_len], paired2[:min_len])

        elif test_type == 'one_sample':
            if not continuous_var or pop_mean is None:
                return jsonify({'error': '需要提供continuous_var和pop_mean'}), 400

            data = df[continuous_var].dropna().values
            if len(data) < 3:
                return jsonify({'error': '样本量至少需要3个'}), 400

            results = MeanComparisonTests.ttest_one_sample(data, pop_mean)

        else:
            return jsonify({'error': f'不支持的检验类型: {test_type}'}), 400

        return jsonify({'success': True, 'test_type': test_type, 'results': results})

    except Exception as e:
        print(f"t检验异常: {type(e).__name__}: {str(e)}")
        traceback.print_exc()
        return analysis_error(e)


@app.route('/api/stats/pairwise', methods=['POST'])
def stats_pairwise():
    try:
        sid = session.get('id')
        if not sid:
            raise ValueError('没有上传数据')
        spec = request.get_json(silent=True) or {}
        y, group = spec.get('continuous_var'), spec.get('group_var')
        # Keep original category codes; never use type-prefixed fallback for grouping.
        raw, types = load_data(sid)
        if y not in raw or group not in raw:
            raise ValueError('变量不存在')
        from src.core.analysis_data import prepare_analysis
        numeric, _ = prepare_analysis(raw[[y]], {y:'numeric_continuous'})
        numeric[group] = raw[group]
        from src.analysis.pairwise import compare
        result = compare(numeric,y,group,spec.get('method','welch_holm'),spec.get('alpha',.05))
        return jsonify(success=True, results=result)
    except Exception as error:
        return analysis_error(error)


@app.route('/api/stats/anova', methods=['POST'])
def stats_anova():
    """方差分析"""
    print("\n" + "="*60)
    print("【方差分析API】收到请求")
    print("="*60)
    try:
        session_id = session.get('id')
        if not session_id:
            return jsonify({'error': '没有上传数据'}), 400

        request_data = request.get_json(silent=True) or {}
        df, var_types = load_analysis_data(session_id, columns=[request_data.get('continuous_var'),request_data.get('group_var')])
        if df is None:
            return jsonify({'error': '数据加载失败'}), 400

        request_data = request.json if request.json else {}
        continuous_var = request_data.get('continuous_var')
        group_var = request_data.get('group_var')
        parametric = request_data.get('parametric', True)

        if not continuous_var or not group_var:
            return jsonify({'error': '需要提供continuous_var和group_var'}), 400

        groups = df[group_var].dropna().unique()
        group_data_list = [df[continuous_var][df[group_var] == g].dropna().values for g in groups]

        if len(group_data_list) < 2:
            return jsonify({'error': '分组至少需要2组'}), 400

        for i, gd in enumerate(group_data_list):
            if len(gd) < 2:
                return jsonify({'error': f'组{i+1}样本量至少需要2个'}), 400

        if parametric:
            results = MeanComparisonTests.anova_one_way(*group_data_list)
        else:
            results = MeanComparisonTests.kruskal_wallis(*group_data_list)

        results['groups'] = [{'name': str(g), 'n': len(gd)} for g, gd in zip(groups, group_data_list)]

        return jsonify({'success': True, 'results': results})

    except Exception as e:
        print(f"方差分析异常: {type(e).__name__}: {str(e)}")
        traceback.print_exc()
        return analysis_error(e)


@app.route('/api/stats/correlation', methods=['POST'])
def stats_correlation():
    """相关性分析"""
    print("\n" + "="*60)
    print("【相关性分析API】收到请求")
    print("="*60)
    try:
        session_id = session.get('id')
        if not session_id:
            return jsonify({'error': '没有上传数据'}), 400

        request_data = request.get_json(silent=True) or {}
        if request_data.get('matrix', False):
            source, types = load_data(session_id)
            selected = request_data.get('columns') or [c for c in source if types.get(c) in ('numeric_continuous','numeric_discrete')]
        else:
            selected = [request_data.get('var1'),request_data.get('var2')]
        df, var_types = load_analysis_data(session_id, columns=selected)
        if df is None:
            return jsonify({'error': '数据加载失败'}), 400

        request_data = request.json if request.json else {}
        var1 = request_data.get('var1')
        var2 = request_data.get('var2')
        method = request_data.get('method', 'pearson')
        matrix = request_data.get('matrix', False)
        if method not in ('pearson', 'spearman'):
            raise ValueError('相关方法仅支持pearson或spearman')

        if matrix:
            numeric_cols = [c for c in df.columns if var_types.get(c) in ['numeric_continuous', 'numeric_discrete']]
            if len(numeric_cols) < 2:
                return jsonify({'error': '需要至少2个数值变量'}), 400

            corr_data = df[numeric_cols]
            if method == 'spearman':
                results = CorrelationTests.correlation_matrix(corr_data, method='spearman')
            else:
                results = CorrelationTests.correlation_matrix(corr_data, method='pearson')
            return jsonify({'success': True, 'results': results})

        elif var1 and var2:
            if var1 not in df.columns or var2 not in df.columns:
                return jsonify({'error': '变量不存在'}), 400

            paired = df[[var1, var2]].dropna()
            data1 = paired.iloc[:, 0].to_numpy(dtype=float)
            data2 = paired.iloc[:, 1].to_numpy(dtype=float)

            min_len = min(len(data1), len(data2))
            if min_len < 3:
                return jsonify({'error': '有效样本量至少需要3对'}), 400

            if not np.isfinite(data1).all() or not np.isfinite(data2).all() or np.ptp(data1)==0 or np.ptp(data2)==0:
                raise ValueError('相关分析要求有限且有变异的成对观测')
            if method == 'spearman':
                results = CorrelationTests.spearman_correlation(data1[:min_len], data2[:min_len])
            else:
                results = CorrelationTests.pearson_correlation(data1[:min_len], data2[:min_len])

            return jsonify({'success': True, 'var1': var1, 'var2': var2, 'method': method, 'results': results,
                            'n_used': len(paired), 'n_dropped': len(df)-len(paired), 'missing_policy': 'pairwise_complete_rows'})

        else:
            return jsonify({'error': '需要提供(var1, var2)或设置matrix=true'}), 400

    except Exception as e:
        print(f"相关性分析异常: {type(e).__name__}: {str(e)}")
        traceback.print_exc()
        return analysis_error(e)


@app.route('/api/stats/proportion', methods=['POST'])
def stats_proportion():
    """比例检验"""
    print("\n" + "="*60)
    print("【比例检验API】收到请求")
    print("="*60)
    try:
        request_data = request.json if request.json else {}
        test_type = request_data.get('type', 'binom')

        if test_type == 'binom':
            n_success = request_data.get('n_success')
            n_trials = request_data.get('n_trials')
            p0 = request_data.get('p0', 0.5)

            if n_success is None or n_trials is None:
                return jsonify({'error': '需要提供n_success和n_trials'}), 400

            results = ProportionTests.binom_test_successes(n_success, n_trials, p0)
            return jsonify({'success': True, 'test_type': test_type, 'results': results})

        elif test_type == 'chi2':
            contingency = request_data.get('contingency_table')
            if not contingency:
                return jsonify({'error': '需要提供contingency_table'}), 400

            table = np.array(contingency)
            results = ProportionTests.chi_square_test(table)
            return jsonify({'success': True, 'test_type': test_type, 'results': results})

        elif test_type == 'fisher':
            table = request_data.get('table')
            if not table:
                return jsonify({'error': '需要提供table'}), 400

            table_arr = np.array(table)
            results = ProportionTests.fisher_exact_test(table_arr)
            return jsonify({'success': True, 'test_type': test_type, 'results': results})

        else:
            return jsonify({'error': f'不支持的检验类型: {test_type}'}), 400

    except Exception as e:
        print(f"比例检验异常: {type(e).__name__}: {str(e)}")
        traceback.print_exc()
        return analysis_error(e)


@app.route('/api/stats/multiple-comparison', methods=['POST'])
def stats_multiple_comparison():
    """多重比较校正"""
    print("\n" + "="*60)
    print("【多重比较校正API】收到请求")
    print("="*60)
    try:
        request_data = request.json if request.json else {}
        method = request_data.get('method', 'bonferroni')
        p_values = request_data.get('p_values', [])
        alpha = request_data.get('alpha', 0.05)

        if not p_values:
            return jsonify({'error': '需要提供p_values列表'}), 400

        if method == 'bonferroni':
            results = MultipleComparisons.bonferroni_correction(p_values, alpha)
        elif method == 'fdr':
            results = MultipleComparisons.false_discovery_rate(p_values, alpha)
        elif method == 'tukey':
            return jsonify({'error': 'Tukey HSD请使用/api/stats/pairwise并指定method=tukey'}), 400
        else:
            return jsonify({'error': f'不支持的校正方法: {method}'}), 400

        return jsonify({'success': True, 'method': method, 'results': results})

    except Exception as e:
        print(f"多重比较校正异常: {type(e).__name__}: {str(e)}")
        traceback.print_exc()
        return analysis_error(e)


@app.route('/api/stats/effect-size', methods=['POST'])
def stats_effect_size():
    """效应量计算"""
    print("\n" + "="*60)
    print("【效应量计算API】收到请求")
    print("="*60)
    try:
        session_id = session.get('id')
        request_data = request.json if request.json else {}
        calc_type = request_data.get('type')

        if calc_type == 'cohens_d':
            if not session_id:
                return jsonify({'error': '没有上传数据'}), 400

            df, var_types = load_analysis_data(session_id)
            if df is None:
                return jsonify({'error': '数据加载失败'}), 400

            group1_var = request_data.get('group1')
            group2_var = request_data.get('group2')
            continuous_var = request_data.get('continuous_var')

            if not all([group1_var, group2_var, continuous_var]):
                return jsonify({'error': '需要提供group1, group2和continuous_var'}), 400

            group1_data = df[continuous_var][df[group1_var] == 1].dropna().values
            group2_data = df[continuous_var][df[group2_var] == 1].dropna().values

            d = EffectSizeCalculator.cohens_d(group1_data, group2_data)

            return jsonify({
                'success': True,
                'type': 'cohens_d',
                'cohens_d': float(d),
                'interpretation': '小效应量' if abs(d) < 0.5 else ('中等效应量' if abs(d) < 0.8 else '大效应量')
            })

        elif calc_type == 'eta_squared':
            f_stat = request_data.get('f_stat')
            df_between = request_data.get('df_between')
            df_within = request_data.get('df_within')

            if f_stat is None or df_between is None or df_within is None:
                return jsonify({'error': '需要提供f_stat, df_between, df_within'}), 400

            eta_sq = EffectSizeCalculator.eta_squared(f_stat, df_between, df_within)

            return jsonify({
                'success': True,
                'type': 'eta_squared',
                'eta_squared': float(eta_sq),
                'interpretation': '小效应量' if eta_sq < 0.06 else ('中等效应量' if eta_sq < 0.14 else '大效应量')
            })

        else:
            return jsonify({'error': f'不支持的计算类型: {calc_type}'}), 400

    except Exception as e:
        print(f"效应量计算异常: {type(e).__name__}: {str(e)}")
        traceback.print_exc()
        return analysis_error(e)


@app.errorhandler(404)
def not_found(error):
    """处理404错误 - 对于JS/CSS/WASM文件请求返回正确的MIME类型"""
    path = request.path
    print(f"【404错误】路径: {path}, 来源: {request.referrer}, User-Agent: {request.user_agent}")
    
    if path.endswith('.js') or path.endswith('.mjs') or '@vite/client' in path:
        return "console.error('Resource not found: " + path + "');", 404, {'Content-Type': 'application/javascript'}
    elif path.endswith('.css'):
        return "", 404, {'Content-Type': 'text/css'}
    elif path.endswith('.wasm'):
        return "", 404, {'Content-Type': 'application/wasm'}
    else:
        return '页面不存在', 404


if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5558))
    debug = os.environ.get('FLASK_DEBUG', 'False') == 'True'
    app.run(host='0.0.0.0', port=port, debug=debug)
