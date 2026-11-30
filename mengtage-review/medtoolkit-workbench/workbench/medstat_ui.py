"""Authenticated local entry for the preserved MedStat UI and analysis routes."""
import hmac
import importlib.util
import sys
from pathlib import Path
from .core import ROOT


def create_app(data_root, access_token):
    from flask import request, session, redirect, jsonify
    module_root = ROOT / 'modules' / 'MedStat'
    sys.path.insert(0, str(module_root))
    spec = importlib.util.spec_from_file_location('medstat_original_app', module_root / 'app.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    app = module.app
    app.template_folder = str(module_root / "templates")
    app.static_folder = str(module_root / "static")
    # Derived from the access token so a restarted server still accepts the browser's cookie.
    # A random key made every restart look like "no records"; the local token is the only owner credential.
    import hashlib
    app.secret_key = hmac.new(access_token.encode(), b'medstat-local-session', hashlib.sha256).hexdigest()
    data_root = Path(data_root).resolve()
    data_root.mkdir(parents=True, exist_ok=True)
    app.config.update(DATA_FOLDER=str(data_root), SESSION_COOKIE_NAME='medstat_local',
                      SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Strict')

    def authenticate():
        if request.method == 'POST' and request.headers.get('Origin') not in (None, request.host_url.rstrip('/')):
            return jsonify(error='请求来源不匹配'), 403
        if request.path == '/login':
            if request.method == 'POST':
                if hmac.compare_digest(request.form.get('token', '').encode(), access_token.encode()):
                    session.clear();session['local_owner'] = True
                    return redirect('/')
                return '访问令牌不正确', 401
            return '<!doctype html><meta charset="utf-8"><title>MedStat 本地登录</title><h1>MedStat</h1><form method="post"><label>输入启动终端显示的访问令牌 <input name="token" type="password" required autocomplete="off"></label><button>进入统计页面</button></form>'
        if not session.get('local_owner'):
            if request.path.startswith('/api/'):
                return jsonify(error='请先登录本地统计页面'), 401
            return redirect('/login')
    app.before_request_funcs.setdefault(None, []).insert(0, authenticate)
    return app
