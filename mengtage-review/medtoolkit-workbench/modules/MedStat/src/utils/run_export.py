"""Export registered current runs, with file hashes and offline Plotly figures."""
import hashlib
import json
from io import BytesIO
import re
from pathlib import Path
import zipfile
import pandas as pd


def export_runs(records, artifact_root=None):
    if not records:
        raise ValueError('没有已登记的分析结果可导出，请先运行分析')
    stream = BytesIO()
    manifest = {'schema_version': 1, 'scope': 'registered_current_runs', 'runs': [], 'files': [],
                'figure_format': 'self-contained HTML and Plotly JSON; not PNG/PDF',
                'limitations': ['未保存到服务端的临时页面图表不在此导出范围内']}
    with zipfile.ZipFile(stream, 'w', zipfile.ZIP_DEFLATED) as archive:
        def write(name, content, kind):
            raw = content.encode('utf-8') if isinstance(content, str) else content
            archive.writestr(name, raw)
            manifest['files'].append({'path': name, 'kind': kind, 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()})
        def encode(value):
            return json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2)
        for index, record in enumerate(records, 1):
            label = re.sub(r'[^a-zA-Z0-9_-]', '_', record['result_name'])
            base = f'{index:03d}_{label}/{record["run_id"]}'
            manifest['runs'].append({k:record.get(k) for k in ('run_id','result_name','dependency_revision','program_revision','created_at','configuration')})
            write(base+'/run.json', encode(record), 'run_record')
            tables, figures = [0], [0]
            def visit(value, trail):
                if isinstance(value, dict):
                    if isinstance(value.get('headers'), list) and isinstance(value.get('rows'), list):
                        rows = value['rows']
                        if not all(isinstance(row, list) for row in rows):
                            raise ValueError('表格行格式无效，导出已停止')
                        width = max([len(value['headers'])] + [len(row) for row in rows])
                        headers = list(value['headers']) + [f'附加列{i+1}' for i in range(len(value['headers']), width)]
                        frame = pd.DataFrame([row + [None]*(width-len(row)) for row in rows], columns=headers)
                        frame = frame.map(lambda x: "'"+x if isinstance(x,str) and x.startswith(('=','+','-','@')) else x)
                        tables[0] += 1
                        name = base+f'/tables/{tables[0]:03d}'
                        write(name+'.csv', frame.to_csv(index=False).encode('utf-8-sig'), 'table_csv')
                        write(name+'.source.json', encode({'source_path':trail, 'representation':'headers_rows'}), 'table_location')
                        for key, item in value.items():
                            if key not in ('headers','rows'): visit(item,trail+[str(key)])
                        return
                    if isinstance(value.get('data'), list) and isinstance(value.get('layout'), dict):
                        figures[0] += 1
                        name = base+f'/figures/{figures[0]:03d}'
                        figure = {'data':value['data'], 'layout':value['layout']}
                        # Failed figure generation fails the export, never silently drops a figure.
                        if any(not isinstance(trace, dict) for trace in figure['data']):
                            raise ValueError('图表轨迹必须为对象，导出已停止')
                        vendor = Path(__file__).resolve().parents[2] / 'static/vendor/plotly.min.js'
                        library = vendor.read_text(encoding='utf-8')
                        spec = json.dumps(figure, ensure_ascii=False, allow_nan=False).replace('<', '\\u003c')
                        html = ('<!doctype html><meta charset="utf-8"><title>分析图表</title>'
                                '<div id="figure"></div><pre id="error"></pre><script>'+library+'</script>'
                                '<script>const figure='+spec+';'
                                'Plotly.newPlot("figure",figure.data,figure.layout,{responsive:true})'
                                '.catch(e=>document.getElementById("error").textContent="图表显示失败："+e.message);</script>')
                        write(name+'.html', html, 'figure_html')
                        write(name+'.json', encode({'source_path':trail, **figure}), 'figure_spec')
                        return
                    for key, item in value.items():
                        visit(item, trail+[str(key)])
                elif isinstance(value, list):
                    if value and all(isinstance(row, dict) for row in value) and all(
                            not isinstance(v, (dict,list)) for row in value for v in row.values()):
                        tables[0] += 1
                        name = base+f'/tables/{tables[0]:03d}'
                        frame = pd.DataFrame(value)
                        # Literal text in spreadsheet-oriented CSV, not executable formulae.
                        frame = frame.map(lambda x: "'"+x if isinstance(x,str) and x.startswith(('=','+','-','@')) else x)
                        write(name+'.csv', frame.to_csv(index=False).encode('utf-8-sig'), 'table_csv')
                        write(name+'.source.json', encode({'source_path':trail}), 'table_location')
                    else:
                        for i,item in enumerate(value):visit(item,trail+[str(i)])
            for artifact in record['result'].get('artifacts', []):
                if artifact_root is None:
                    raise ValueError('缺少运行产物目录，无法完整导出')
                root = Path(artifact_root).resolve()
                path = (root / artifact['path']).resolve()
                if not path.is_relative_to(root) or not path.is_file():
                    raise ValueError('运行产物路径无效')
                content = path.read_bytes()
                if hashlib.sha256(content).hexdigest() != artifact['sha256']:
                    raise ValueError('运行产物发生变化，请重新运行分析')
                write(base + '/artifacts/' + path.relative_to(root).as_posix(), content, 'runtime_artifact')
            visit(record['result'], ['result'])
            manifest['runs'][-1].update(table_count=tables[0], figure_count=figures[0])
        write('README.txt', '各目录对应一次当前分析运行。run.json保留完整结果、配置和版本。tables为可识别的记录表，figures为可离线打开的交互图及原始图定义。未保存的临时页面图不在本包中；本包不提供PNG/PDF。manifest.json列出全部其他文件及校验值。', 'readme')
        archive.writestr('manifest.json', encode(manifest))
    stream.seek(0)
    return stream
