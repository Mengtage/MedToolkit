/* Step-wise cleaning workflow: overview → issue → preview → confirm. Source data stays read-only. */
(function () {
    const $ = id => document.getElementById(id);
    const state = { overview: null, step: 'overview', viewed: false };
    const STATUS = { blocked: ['必需修复', 'danger'], review: ['需要确认', 'warning'], done: ['已完成', 'success'], ready: ['可确认', 'secondary'], planned: ['后续提供', 'light'] };
    const SEVERITY = { required: ['必需修复', 'danger'], confirm: ['需要确认', 'warning'], info: ['仅提示', 'secondary'] };
    const TYPE_LABEL = { numeric_continuous: '连续数值', numeric_discrete: '离散数值', categorical: '分类', datetime: '日期时间', boolean: '布尔', text: '文本', text_keep: '按文本保留' };
    const LEGACY = { normalize: 'wfLegacyNormalize', missing: 'wfLegacyMissing', save: 'wfLegacySave' };

    function el(tag, attrs = {}, ...children) {
        const node = document.createElement(tag);
        for (const [k, v] of Object.entries(attrs)) { if (v == null) continue; if (k === 'class') node.className = v; else node.setAttribute(k, v); }
        for (const c of children.flat(Infinity)) { if (c == null || c === false) continue; node.append(c instanceof Node ? c : document.createTextNode(String(c))); }
        return node;
    }
    const button = (label, cls, onclick) => { const b = el('button', { type: 'button', class: 'btn btn-sm btn-' + cls }, label); b.onclick = onclick; return b; };
    const badge = ([label, kind], suffix = '') => el('span', { class: 'badge text-bg-' + kind + ' me-1' }, label + suffix);
    const para = (text, cls = 'small text-muted') => el('p', { class: cls }, text);
    const typeLabel = kind => TYPE_LABEL[kind] || kind || '文本';
    function table(headers, rows, scroll = true) {
        const t = el('table', { class: 'table table-sm table-striped align-middle mb-0' });
        const head = el('tr'); headers.forEach(h => head.append(el('th', {}, h)));
        const body = el('tbody');
        rows.forEach(r => { const tr = el('tr'); r.forEach((c, i) => tr.append(i === 0 ? el('th', { scope: 'row' }, c) : el('td', {}, c))); body.append(tr); });
        t.append(el('thead', {}, head), body);
        return scroll ? el('div', { class: 'wf-scroll' }, t) : t;
    }
    const detailsBlock = (summary, ...content) => el('details', {}, el('summary', {}, summary), ...content);
    async function api(url, body, attempt = 0) {
        const response = await fetch(url, body === undefined ? undefined : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
        const data = await response.json();
        if (response.status === 409 && data.code === 'dataset_busy' && attempt < 9) {  // another request holds the dataset; this one did nothing
            await new Promise(resolve => setTimeout(resolve, 700)); return api(url, body, attempt + 1);
        }
        if (!response.ok || data.success === false) throw new Error(data.error || '请求失败');
        return data;
    }
    const issue = id => (state.overview?.issues || []).find(i => i.id === id);
    const items = id => issue(id)?.items || [];

    /* Searchable, height-limited checkbox table. */
    function selectTable(host, headers, rows, checked = []) {
        const pre = new Set(checked);
        const search = el('input', { class: 'form-control form-control-sm', style: 'max-width:260px', placeholder: '按变量名筛选', 'aria-label': '按变量名筛选' });
        const count = el('span', { class: 'small text-muted' });
        const trs = rows.map(r => {
            const tr = el('tr'); const cb = el('input', { type: 'checkbox', 'aria-label': '选择 ' + r.key }); cb.dataset.key = r.key; cb.checked = pre.has(r.key);
            tr.append(el('th', {}, cb), ...r.cells.map(c => el('td', {}, c))); tr._key = r.key.toLowerCase(); return tr;
        });
        const selected = () => trs.filter(t => t.querySelector('input').checked).map(t => t.querySelector('input').dataset.key);
        const applyFilter = () => {
            const q = search.value.trim().toLowerCase();
            trs.forEach(tr => { tr.hidden = !!q && !tr._key.includes(q); });
            count.textContent = `筛选 ${trs.filter(t => !t.hidden).length} / ${trs.length} 列，已选 ${selected().length} 列`;
        };
        const setVisible = on => { trs.filter(t => !t.hidden).forEach(t => { t.querySelector('input').checked = on; }); applyFilter(); };
        search.addEventListener('input', applyFilter); trs.forEach(t => t.querySelector('input').addEventListener('change', applyFilter));
        const t = el('table', { class: 'table table-sm table-striped align-middle mb-0' });
        t.append(el('thead', {}, el('tr', {}, el('th', {}, '选'), ...headers.map(h => el('th', {}, h)))), el('tbody', {}, ...trs));
        host.append(el('div', { class: 'd-flex flex-wrap gap-2 align-items-center mb-2', role: 'group' }, search,
            button('选中筛选结果', 'outline-secondary', () => setVisible(true)), button('取消筛选结果', 'outline-secondary', () => setVisible(false)), count));
        host.append(el('div', { class: 'wf-scroll' }, t));
        applyFilter();
        return { selected, setVisible };
    }

    /* Two-stage action: show exactly what will change, optional note, then confirm. */
    function previewConfirm(host, { title, headers, rows, notes = [], onConfirm }) {
        host.replaceChildren();
        const box = el('div', { class: 'border rounded p-2 my-2 bg-white' }, el('div', { class: 'fw-bold' }, '预览：' + title),
            el('div', { class: 'small text-muted mb-2' }, '以下是即将发生的改动，尚未保存。确认后写入分析副本并留痕，可撤销。'));
        notes.forEach(n => box.append(el('div', { class: 'alert alert-info py-1 small' }, n)));
        if (rows.length) box.append(table(headers, rows));
        const note = el('input', { class: 'form-control form-control-sm my-2', placeholder: '备注（选填，记入清洗记录）', 'aria-label': '备注' });
        const confirm = button('确认应用', 'primary');
        confirm.onclick = async () => {
            confirm.disabled = true;
            try { await onConfirm(note.value); host.replaceChildren(); } catch (error) { confirm.disabled = false; box.append(el('div', { class: 'text-danger small' }, error.message)); }
        };
        box.append(note, el('div', { class: 'd-flex gap-2' }, confirm, button('取消', 'outline-secondary', () => host.replaceChildren())));
        host.append(box);
        box.scrollIntoView({ block: 'nearest' });
    }
    function flash(message) {
        const host = $('wfStepBody'); host.querySelector('.wf-flash')?.remove();
        const box = el('div', { class: 'alert alert-success py-1 small wf-flash', role: 'status' }, message); host.prepend(box);
        setTimeout(() => box.remove(), 6000);
    }
    async function changed(message) {
        repairPreview = null; missingPreview = null;
        window.medstatResume.inputChanged();
        if (typeof loadMissingPolicyEditor === 'function') await loadMissingPolicyEditor();
        await load();  // refresh this page first; the missing-data panel refreshes in the background
        if (typeof runMissingAnalysis === 'function') runMissingAnalysis();
        if (message) flash(message);
    }
    async function setTextKeep(chosen, note) {
        await api('/api/variable-types', { types: Object.fromEntries(chosen.map(v => [v, 'text_keep'])) });
        await changed(`已把 ${chosen.length} 列设为按文本保留${note ? '（备注：' + note + '）' : ''}`);
    }

    async function load() {
        try { state.overview = await api('/api/quality-overview'); }
        catch (error) {
            // Keep what the user is looking at; offer a retry instead of replacing the step with an error.
            if (!state.overview) { $('wfStepBody').replaceChildren(el('div', { class: 'alert alert-danger' }, error.message)); return; }
            const bar = $('wfStatusBar'); bar.replaceChildren(el('span', { class: 'text-danger me-2 small' }, '刷新失败：' + error.message), button('重试', 'outline-danger', load));
            return;
        }
        window.medstatExcluded = new Set(state.overview.excluded || []);
        if (typeof updateGroupOptions === 'function') updateGroupOptions();
        renderNav(); renderStatus(); renderStep();
        if (state.step === 'overview' && !state.viewed) {
            state.viewed = true;
            api('/api/workflow-state', { step: 'overview', confirmed: true }).then(() => {
                const s = state.overview.steps.find(x => x.key === 'overview'); s.confirmed = true; if (s.status === 'ready') s.status = 'done'; renderNav();
            }).catch(() => {});
        }
    }
    function renderNav() {
        const nav = $('wfSteps'); nav.replaceChildren();
        state.overview.steps.forEach(s => {
            const a = el('a', { href: '#', class: 'list-group-item list-group-item-action wf-step py-2' + (s.key === state.step ? ' active' : ''), role: 'tab', 'aria-selected': String(s.key === state.step) },
                el('span', {}, `${s.index} ${s.name}`), badge(STATUS[s.status], s.required ? ' ' + s.required : s.confirm ? ' ' + s.confirm : ''));
            a.onclick = e => { e.preventDefault(); show(s.key); };
            nav.append(a);
        });
    }
    function renderStatus() {
        const t = state.overview.totals, src = state.overview.source, box = $('wfStatusBar');
        $('wfDataset').textContent = src?.filename || '当前数据集';
        $('wfDatasetDetail').textContent = src ? `${src.rows} 行 × ${src.columns} 列${src.sheet ? ' · 工作表 ' + src.sheet : ''}` : '';
        box.replaceChildren();
        if (t.required) box.append(badge(SEVERITY.required, ' ' + t.required));
        if (t.confirm) box.append(badge(SEVERITY.confirm, ' ' + t.confirm));
        box.append(badge(t.required ? ['被挡住，先处理必需修复项', 'light'] : ['无必需修复项；分析前按所选变量检查就绪', 'success']));
    }
    function show(step) { state.step = step; if (state.overview) { renderNav(); renderStep(); } }
    async function confirmStep(key, on) {
        try { await api('/api/workflow-state', { step: key, confirmed: on }); await load(); } catch (error) { alert(error.message); }
    }
    const RENDER = { source: renderSource, dictionary: renderDictionary, overview: renderOverview, normalize: renderNormalize, missing: renderMissing, consistency: renderConsistency, save: renderSave, analysis: renderAnalysis };
    /* A refresh (e.g. after applying something) must not silently drop what the user ticked or typed. */
    function captureSelection(body) {
        return { checked: new Set(Array.from(body.querySelectorAll('tbody input[type=checkbox]:checked'), e => e.dataset.key)), searches: Array.from(body.querySelectorAll('input[aria-label="按变量名筛选"], #repairColumnSearch'), e => e.value) };
    }
    function restoreSelection(body, kept) {
        body.querySelectorAll('tbody input[type=checkbox]').forEach(e => { if (kept.checked.has(e.dataset.key)) e.checked = true; });
        const searches = body.querySelectorAll('input[aria-label="按变量名筛选"], #repairColumnSearch');
        searches.forEach((e, i) => { if (kept.searches[i]) { e.value = kept.searches[i]; e.dispatchEvent(new Event('input')); } });
    }
    function renderStep() {
        const panel = $('panel-cleaning');
        Object.values(LEGACY).forEach(id => { $(id).hidden = true; panel.append($(id)); });  // keep legacy controls alive outside the re-rendered body
        const s = state.overview.steps.find(x => x.key === state.step) || state.overview.steps[2];
        $('wfStepTitle').textContent = `${s.index} ${s.name}`; $('wfStepHelp').textContent = s.help;
        const btn = $('wfConfirmStep'); btn.disabled = s.status === 'planned';
        btn.textContent = s.confirmed ? '✓ 已标记完成（点击取消）' : '标记本步已完成';
        btn.onclick = () => confirmStep(s.key, !s.confirmed);
        const body = $('wfStepBody'); const kept = captureSelection(body); const sameStep = body.dataset.step === s.key && kept;
        body.replaceChildren(); body.dataset.step = s.key;
        RENDER[s.key](body);
        if (sameStep) restoreSelection(body, kept);
    }
    function mountLegacy(body, id) { const node = $(id); node.hidden = false; body.append(node); }

    /* 0 核对来源 */
    function renderSource(body) {
        const s = state.overview.source, converted = Object.keys(s?.converted_counts || {}).length;
        body.append(table(['项目', '内容'], [
            ['文件名', s?.filename || '—'], ['格式', s?.format || '—'],
            ['工作表', (s?.sheet || '—') + (s?.sheet_names?.length > 1 ? `（文件内共 ${s.sheet_names.length} 个：${s.sheet_names.join('、')}）` : '')],
            ['行数 / 列数', `${s?.rows} 行 × ${s?.columns} 列（不含表头；表头为第 1 行）`],
            ['表头说明', s?.header_note || '—'], ['导入时的缺失码说明', s?.missing_policy || '—'],
            ['默认文本缺失码', (s?.default_codes || []).map(c => c === '' ? '（空白）' : c).join('、')],
            ['导入时按默认码转为缺失的列', converted ? `${converted} 列（逐列数量见“缺失值分析”）` : '无'],
            ['来源文件 SHA256', (s?.source_sha256 || '').slice(0, 16) + '…'],
        ], false));
        body.append(el('div', { class: 'd-flex gap-2 mt-3' }, button('查看原始数据（只读，未应用清洗规则）', 'outline-secondary', () => showOriginalData())));
        body.append(para('如果这里不是你要分析的数据，请回到“数据上传”重新选择文件或工作表。'));
    }

    /* 1 确认数据字典 */
    const sampleText = item => Object.entries(item.samples || {}).map(([family, list]) => `${family}：${list.map(x => `${x.value}×${x.count}`).join('、')}`).join('　');
    function textKeepPicker(host, entries, hint) {
        const hostBox = el('div', { class: 'wf-resolve' });
        const picker = selectTable(host, ['变量', '当前类型', '取值示例（值×次数）', '处理后'], entries.map(e => ({ key: e.variable, cells: [e.variable, typeLabel(e.type), e.sample, e.after] })), entries.filter(e => e.problem).map(e => e.variable));
        const apply = button('所选列设为按文本保留', 'primary', () => {
            const chosen = picker.selected(); if (!chosen.length) { flash('请先勾选变量'); return; }
            previewConfirm(hostBox, { title: `${chosen.length} 列设为“按文本保留”`, headers: ['变量', '取值示例', '分析时的取值'],
                rows: chosen.map(v => { const e = entries.find(x => x.variable === v); return [v, e.sample, '全部非缺失值按文本，例如 3 → "3"；数值与文本不再冲突']; }),
                onConfirm: note => setTextKeep(chosen, note) });
        });
        host.append(el('div', { class: 'd-flex flex-wrap gap-2 align-items-center' }, apply, el('span', { class: 'small text-muted' }, hint)), hostBox);
    }
    const mixedEntry = i => ({ variable: i.variable, type: i.type, sample: sampleText(i), after: '按文本保留：不再报混合存储', problem: true });
    const conflictEntry = i => ({ variable: i.variable, type: i.type, sample: (i.samples || []).map(x => `${x.value}×${x.count}`).join('、'), after: '按文本保留：不再报非数值', problem: true });
    function renderDictionary(body) {
        const mixed = items('mixed_storage'), conflict = items('numeric_conflict'), excluded = items('excluded');
        body.append(el('h6', { class: 'mt-2' }, `混合存储：${mixed.length} 列`));
        body.append(para('同一列里同时出现数值、文本或日期，常见于随访自由文本、备注与日期混排的字段。这只说明存储方式，不是编码错误。默认建议“按文本保留”：所有非缺失值按文本参与分析，不再报错。如果其实是编码，请到“变量类型”页设为分类。'));
        mixed.length ? textKeepPicker(body, mixed.map(mixedEntry), '建议：全部设为按文本保留（已预选）') : body.append(el('div', { class: 'alert alert-success py-1 small' }, '没有混合存储的列。'));
        if (conflict.length) {
            body.append(el('h6', { class: 'mt-4' }, `数值列含非数值：${conflict.length} 列`));
            body.append(para('字典里是数值型，但列里有文本或日期。两条路：改类型（按文本保留），或到第 3 步用修正规则转换格式。'));
            const conflictBox = el('div'); textKeepPicker(conflictBox, conflict.map(conflictEntry), '或到第 3 步修正格式'); body.append(conflictBox);
            body.append(el('div', { class: 'mt-2' }, button('到第 3 步修正格式', 'outline-secondary', () => show('normalize'))));
        }
        const templateBox = el('div');
        const file = el('input', { type: 'file', accept: '.json', hidden: true, 'aria-label': '项目字典模板文件' });
        file.onchange = async () => { const f = file.files[0]; file.value = ''; if (f) await loadTemplate(templateBox, f); };
        body.append(el('h6', { class: 'mt-4' }, '导入项目字典模板（只给建议，确认后才应用）'),
            para('模板可包含 text_columns（建议按文本保留的列）、na_tokens（建议的缺失码）、placeholder_codes（占位码）。导入后逐项列出命中情况，由你决定是否应用。'),
            el('label', { class: 'btn btn-sm btn-outline-secondary' }, '选择模板文件', file), templateBox);
        if (excluded.length) {
            body.append(el('h6', { class: 'mt-4' }, `已排除的变量：${excluded.length} 列`), para('已排除的列不再出现在 TableOne / 分组分析的候选中，也不再计入待处理。可随时取消。'));
            const hostBox = el('div', { class: 'wf-resolve' });
            const picker = selectTable(body, ['变量', '状态'], excluded.map(i => ({ key: i.variable, cells: [i.variable, '已排除'] })));
            body.append(button('取消排除所选列', 'outline-secondary', () => { const c = picker.selected(); return c.length ? resolveExcel(hostBox, 'unexclude', c) : flash('请先勾选变量'); }), hostBox);
        }
        body.append(el('div', { class: 'mt-3' }, button('打开“变量类型”页逐列修改', 'outline-primary', () => switchPanel('types'))));
    }
    async function loadTemplate(box, file) {
        box.replaceChildren('读取模板…');
        let parsed;
        try { parsed = JSON.parse(await file.text()); } catch (error) { box.replaceChildren(el('div', { class: 'text-danger small' }, '模板不是有效 JSON：' + error.message)); return; }
        let data;
        try { data = await api('/api/dictionary-template', { template: parsed }); } catch (error) { box.replaceChildren(el('div', { class: 'text-danger small' }, error.message)); return; }
        box.replaceChildren(el('div', { class: 'fw-bold mt-2' }, `模板“${parsed.name || '未命名'}”的建议`));
        const text = data.text_columns || [];
        box.append(para(`建议按文本保留：${text.length} 列${data.unmatched?.length ? `；模板中有 ${data.unmatched.length} 个变量在当前数据里找不到` : ''}。未预选任何项，由你勾选。`));
        if (data.unmatched?.length) box.append(detailsBlock('查看未匹配的变量名', para(data.unmatched.join('、'))));
        if (text.length) textKeepPicker(box, text.map(t => ({ variable: t.variable, type: t.current_type, sample: t.mixed ? sampleText(items('mixed_storage').find(i => i.variable === t.variable) || {}) : '—', after: t.would_change ? '按文本保留' : '已是按文本保留', problem: false })), '来自模板');
        const groups = [['缺失码', (data.na_tokens || []).filter(t => t.columns.length), 'token'], ['占位码', (data.placeholder_codes || []).filter(p => p.columns.length), 'code']];
        for (const [title, list, key] of groups) {
            if (!list.length) continue;
            box.append(el('h6', { class: 'mt-3' }, `${title}：${list.length} 个码有命中`),
                para(title === '占位码' ? '占位码的含义由研究决定，这里只列出位置。可对所选的“码 × 列”追加为缺失码。' : '以下列出现了该码，且该列当前缺失码规则尚未包含它。可对所选的“码 × 列”追加为缺失码。'));
            const hits = list.flatMap(t => t.columns.map(c => ({ code: t[key], variable: c.variable, count: c.count, type: c.type })));
            const hostBox = el('div', { class: 'wf-resolve' });
            const picker = selectTable(box, [title.slice(0, 2), '变量', '命中次数', '列类型'], hits.map(h => ({ key: JSON.stringify([h.code, h.variable]), cells: [String(h.code), h.variable, String(h.count), typeLabel(h.type)] })));
            box.append(el('div', { class: 'd-flex gap-2 align-items-center' }, button('对所选“码 × 列”追加为缺失码', 'primary', () => {
                const chosen = picker.selected().map(k => JSON.parse(k)); if (!chosen.length) { flash('请先勾选'); return; }
                const rows = chosen.map(([code, v]) => { const h = hits.find(x => x.variable === v && String(x.code) === String(code)); return [String(code), v, String(h.count)]; });
                previewConfirm(hostBox, { title: `${chosen.length} 项追加缺失码`, headers: ['缺失码', '变量', '命中次数'], rows, onConfirm: async () => {
                    // One code at a time: each apply changes the revision, so preview → apply per code.
                    const byCode = new Map(); chosen.forEach(([code, v]) => byCode.set(code, (byCode.get(code) || []).concat(v)));
                    for (const [code, columns] of byCode) {
                        const preview = await api('/api/missing-policy', { action: 'preview', mode: 'add', columns, codes: [code] });
                        await api('/api/missing-policy', { action: 'apply', mode: 'add', columns, codes: [code], preview_token: preview.preview_token });
                    }
                    await changed('已追加缺失码');
                } });
            }), el('span', { class: 'small text-muted' }, '每个码单独预览后应用')), hostBox);
        }
    }

    /* 2 质量概览 */
    function renderOverview(body) {
        const issues = state.overview.issues.filter(i => i.id !== 'excluded');
        body.append(para('按类别汇总当前分析副本的待处理事项。“必需修复”不处理就无法完成对应分析；“需要确认”可能是真实情况也可能是错误；“仅提示”不影响分析。'));
        if (!issues.length) body.append(el('div', { class: 'alert alert-success small' }, '当前没有待处理事项。'));
        if (issues.length) body.append(table(['类别', '级别', '列数', '示例变量', ''], issues.map(i => [
            i.name, badge(SEVERITY[i.severity]), String(i.columns),
            el('span', {}, i.items.slice(0, 3).map(x => x.variable).join('、'), i.columns > 3 ? detailsBlock('全部变量', para(i.items.map(x => x.variable).join('、'))) : null),
            i.severity === 'info' ? button('查看', 'outline-secondary', () => show(i.step)) : button('去处理', i.severity === 'required' ? 'danger' : 'warning', () => show(i.step)),
        ])));
        if (items('excluded').length) body.append(para(`另有 ${items('excluded').length} 列已排除，见第 1 步。`));
    }

    /* 3 基础规范化 */
    function renderNormalize(body) {
        const failures = items('parse_failure');
        body.append(el('h6', { class: 'mt-2' }, `解析失败：${failures.length} 列`),
            para('已保存的修正规则里有值无法按规则转换。严格数值/日期/时间规则下这些值保持原样，该步不能应用；请修正格式、改用编码映射，或撤销该步。'));
        if (failures.length) body.append(table(['变量', '规则步骤', '失败数', '位置与原值（最多 10 处）'], failures.map(f => [f.variable, `第 ${f.step} 步 ${typeof f.rule === 'string' ? f.rule : f.rule.kind}`, String(f.count), (f.failures || []).map(x => `行${x.row}：${x.value}`).join('；')])));
        body.append(el('h6', { class: 'mt-4' }, '批量修正分析副本'), para('先勾选变量，再选规则；每个规则都是“预览 → 应用”。'));
        const previous = new Set(Array.from($('repairColumnChooser')?.querySelectorAll('input:checked') || [], e => e.value));
        const search = el('input', { id: 'repairColumnSearch', class: 'form-control form-control-sm', style: 'max-width:260px', placeholder: '按变量名筛选', 'aria-label': '按变量名筛选修正变量' });
        const chooser = el('div', { id: 'repairColumnChooser', class: 'wf-scroll border rounded p-2 mb-2' });
        Object.keys(currentVariableTypes || {}).forEach(name => { const label = el('label', { class: 'd-block' }); label.dataset.name = name; const input = el('input', { type: 'checkbox', value: name }); input.checked = previous.has(name); label.append(input, ' ' + name); chooser.append(label); });
        const filter = () => { const q = search.value.trim().toLowerCase(); chooser.querySelectorAll('label').forEach(l => { l.hidden = !!q && !l.dataset.name.toLowerCase().includes(q); }); };
        search.oninput = filter;
        body.append(el('div', { class: 'd-flex flex-wrap gap-2 align-items-center' }, search,
            button('选中筛选结果', 'outline-secondary', () => chooser.querySelectorAll('label:not([hidden]) input').forEach(i => { i.checked = true; })),
            button('取消筛选结果', 'outline-secondary', () => chooser.querySelectorAll('label:not([hidden]) input').forEach(i => { i.checked = false; }))), chooser);
        filter();
        mountLegacy(body, LEGACY.normalize);
    }

    /* 4 缺失语义 */
    const cellText = c => c.exact ? `行${c.row} / ${c.cell}` : `行${c.row}（按数据位置推算）`;
    async function resolveExcel(host, resolution, columns, value) {
        host.replaceChildren('加载预览…');
        try {
            const data = await api('/api/excel-pending', { action: 'preview', resolution, columns, value });
            const after = { missing: '（缺失）', value: String(value), exclude: '不再计入待处理，不参与分析', unexclude: '重新进入分析候选' }[resolution];
            const cells = Object.entries(data.cells || {}).flatMap(([v, list]) => list.map(c => [v, cellText(c), c.reason, c.formula || '—', c.cached_value == null ? '无' : String(c.cached_value), after]));
            const rows = cells.length ? cells : columns.map(v => [v, '—', '—', '—', '—', after]);
            const notes = Object.entries(data.type_changes || {}).map(([v, t]) => `字典类型建议：${v} 由“${typeLabel(t.current)}”改为“${typeLabel(t.suggested)}”（处理后整列可识别为数值，随本次确认一起写入；不同意可事后在“变量类型”页改回）。`);
            previewConfirm(host, { title: `${data.label}：${columns.length} 列${cells.length ? `，${cells.length} 个单元格` : ''}`, headers: ['变量', '位置', '原因', '公式', '缓存值', '处理后'], rows, notes,
                onConfirm: async note => { await api('/api/excel-pending', { action: 'apply', resolution, columns, value, note, preview_token: data.preview_token }); await changed(`已应用：${data.label}`); } });
        } catch (error) { host.replaceChildren(el('div', { class: 'text-danger small' }, error.message)); }
    }
    function resolveValue(host, columns) {
        host.replaceChildren();
        const input = el('input', { class: 'form-control form-control-sm', style: 'max-width:240px', placeholder: '指定值（文本或数值）', 'aria-label': '指定值' });
        host.append(el('div', { class: 'd-flex gap-2 align-items-center my-2' }, el('span', { class: 'small' }, '把所选列的 Excel 待处理单元格设为：'), input,
            button('预览', 'warning', () => { const v = input.value; if (!v.trim()) { flash('请填写指定值'); return; } resolveExcel(host, 'value', columns, /^-?\d+(\.\d+)?$/.test(v.trim()) ? Number(v) : v); }),
            button('取消', 'outline-secondary', () => host.replaceChildren())));
        input.focus();
    }
    function renderMissing(body) {
        const pending = items('excel_pending'), structural = items('structural');
        const total = pending.reduce((a, i) => a + (i.cells_total || 0), 0);
        const reasons = [...new Set(pending.flatMap(i => i.cells.map(c => c.reason)))];
        body.append(el('h6', { class: 'mt-2' }, `Excel 待处理：${pending.length} 列，${total} 个单元格`),
            para('这些单元格在原文件里是公式但没有缓存值、公式计算出错，或是错误值。MedStat 在原位置保留了标记，没有当作普通缺失。下面能看到工作表行号、公式和缓存值。'));
        if (pending.length) {
            body.append(detailsBlock('回源重新计算：怎么做', para(reasons.length === 1 && reasons[0] === '公式无缓存' ? '本文件的待处理单元格全部是“公式无缓存”，常见于由程序导出、未经 Excel 计算保存的文件。' : `原因：${reasons.join('、')}`),
                para('在 Excel 中打开原文件 → 公式 → 计算选项 设为“自动”，或按 F9 重新计算 → 另存为 .xlsx → 回到“数据上传”重新上传。重新上传会开始一个新的数据集；已保存的规则可在第 6 步导出后带入。')));
            const hostBox = el('div', { class: 'wf-resolve' });
            const picker = selectTable(body, ['变量', '待处理', '位置', '原因', '公式 → 缓存值'], pending.map(i => ({ key: i.variable, cells: [i.variable, String(i.cells_total),
                i.cells.slice(0, 5).map(cellText).join('、') + (i.cells_total > 5 ? ` 等 ${i.cells_total} 处` : ''), [...new Set(i.cells.map(c => c.reason))].join('、'),
                el('span', {}, `${i.cells[0].formula || '—'} → ${i.cells[0].cached_value == null ? '无' : i.cells[0].cached_value}`, i.cells_total > 1 ? detailsBlock('全部单元格', table(['位置', '原因', '公式', '缓存值'], i.cells.map(c => [cellText(c), c.reason, c.formula || '—', c.cached_value == null ? '无' : String(c.cached_value)]))) : null)] })));
            const chosen = () => { const c = picker.selected(); if (!c.length) flash('请先勾选变量'); return c; };
            body.append(el('div', { class: 'd-flex flex-wrap gap-2 align-items-center' },
                button('设为缺失', 'warning', () => { const c = chosen(); if (c.length) resolveExcel(hostBox, 'missing', c); }),
                button('指定值…', 'warning', () => { const c = chosen(); if (c.length) resolveValue(hostBox, c); }),
                button('排除本列', 'outline-danger', () => { const c = chosen(); if (c.length) resolveExcel(hostBox, 'exclude', c); })), hostBox,
                para('处理动作作用于所选列的全部 Excel 待处理单元格（不是单个单元格），作为该列的最后一步修正规则，可在第 3 步撤销。', 'small text-muted mt-1'));
        } else body.append(el('div', { class: 'alert alert-success py-1 small' }, '没有 Excel 待处理单元格。'));
        if (structural.length) {
            body.append(el('h6', { class: 'mt-4' }, `结构性不适用：${structural.length} 列`),
                para('按研究设计这些人本来就不适用该字段（标记以“【结构性不适用】”开头，原值附在后面）。它不是普通缺失，不能插补；含标记的列目前不能进入 MICE。保留即可，除非该列不参与本次分析。'));
            const hostBox = el('div', { class: 'wf-resolve' });
            const picker = selectTable(body, ['变量', '标记数', '适用记录数'], structural.map(i => ({ key: i.variable, cells: [i.variable, String(i.count), String(i.applicable)] })));
            body.append(button('排除本列', 'outline-danger', () => { const c = picker.selected(); if (c.length) resolveExcel(hostBox, 'exclude', c); else flash('请先勾选变量'); }), hostBox);
        }
        const empty = items('all_missing');
        if (empty.length) {
            body.append(el('h6', { class: 'mt-4' }, `全缺失：${empty.length} 列`), para('整列没有观测，无法估计分布。可以保留，也可以排除本列。'));
            const hostBox = el('div', { class: 'wf-resolve' });
            const picker = selectTable(body, ['变量', '字典类型'], empty.map(i => ({ key: i.variable, cells: [i.variable, typeLabel(i.type)] })));
            body.append(button('排除本列', 'outline-danger', () => { const c = picker.selected(); if (c.length) resolveExcel(hostBox, 'exclude', c); else flash('请先勾选变量'); }), hostBox);
        }
        body.append(el('h6', { class: 'mt-4' }, '按列设置缺失码'), para('“无”“不适用”、-999 这类值是不是缺失，由字段含义决定；只对所选列追加，先预览命中数再应用。'));
        mountLegacy(body, LEGACY.missing);
        if (!$('missingPolicyColumns').children.length && typeof loadMissingPolicyEditor === 'function') loadMissingPolicyEditor();
    }

    /* 5 一致性（后续） */
    function renderConsistency(body) {
        body.append(el('h6', { class: 'mt-2' }, '本步在第二期、第三期提供'),
            para('第二期：重复 ID、行数与组别人数是否符合设计、合理范围、时间先后、随访完整性。第三期：派生评分审计（PSQI、BPI、PHQ-9、SRS-22 重算后与导出值比对）。现在可先用现有的“缺失值分析”和“异常值检测”。'));
        const info = issue('high_missing'), constant = issue('constant');
        if (info || constant) {
            body.append(el('h6', { class: 'mt-3' }, '仅提示（不影响分析）'));
            if (info) body.append(detailsBlock(`高缺失率（≥50%）：${info.columns} 列`, table(['变量', '缺失数', '缺失率 %'], info.items.map(i => [i.variable, String(i.missing), String(i.percent)]))));
            if (constant) body.append(detailsBlock(`常量列：${constant.columns} 列`, table(['变量', '取值'], constant.items.map(i => [i.variable, String(i.sample)]))));
        }
        body.append(el('div', { class: 'd-flex gap-2 mt-3' }, button('打开缺失值分析', 'outline-secondary', () => switchPanel('missing')), button('打开异常值检测', 'outline-secondary', () => switchPanel('outliers'))));
    }

    /* 6 保存副本 */
    function renderSave(body) {
        const types = Object.values(currentVariableTypes || {}), o = state.overview;
        body.append(el('h6', { class: 'mt-2' }, '当前分析副本'),
            table(['项目', '数量'], [
                ['清洗版本（每次改动自动留一个）', String(o.steps.find(s => s.key === 'save')?.versions ?? 0)],
                ['有修正规则的列', String(Object.keys(o.rules || {}).length)],
                ['有缺失码规则的列', String(Object.keys(o.policy || {}).length)],
                ['已排除的列', String((o.excluded || []).length)],
                ['字典中“按文本保留”的列', String(types.filter(t => t === 'text_keep').length)],
            ], false),
            para('分析绑定的是当时的副本和配置；改动清洗规则后旧结果会标为过期。清洗记录包含每次动作的变量、原值、新值、备注和时间。'),
            el('div', { class: 'd-flex gap-2' }, button('导出清洗记录（JSON）', 'outline-secondary', () => download('/api/cleaning-decisions', 'medstat-cleaning-decisions.json'))));
        mountLegacy(body, LEGACY.save);
    }
    function download(url, name) {
        fetch(url).then(r => r.json()).then(data => {
            const u = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }));
            const a = el('a', { href: u, download: name }); document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(u), 1000);
        });
    }

    /* 7 分析 */
    const selectedOf = id => { const s = $(id); return s ? Array.from(s.selectedOptions, o => o.value) : []; };
    async function checkReadiness(host, columns, label) {
        host.replaceChildren('检查中…');
        try {
            const data = await api('/api/analysis-readiness', { columns });
            host.replaceChildren();
            if (data.ready) host.append(el('div', { class: 'alert alert-success small' }, `${label}：可以运行，${data.checked} 个变量均可进入分析${data.excluded_count ? `（已排除的 ${data.excluded_count} 列不在检查范围内）` : ''}。`));
            else host.append(el('div', { class: 'alert alert-danger small' }, `${label}：还不能运行，${data.blockers.length} 个变量被挡住。`),
                table(['变量', '原因', ''], data.blockers.map(b => [b.variable, b.message, el('span', { class: 'text-nowrap' }, button('去处理', 'outline-danger', () => show(b.step || 'overview')))])));
        } catch (error) { host.replaceChildren(el('div', { class: 'text-danger small' }, error.message)); }
    }
    function renderAnalysis(body) {
        body.append(el('h6', { class: 'mt-2' }, '分析就绪判断'),
            para('按所选变量检查，标准与分析接口完全相同：Excel 待处理、结构性不适用、混合存储、数值列含非数值、已排除。检查通过再去运行，就不会点到一半才报错。'));
        const host = el('div', { class: 'mt-2' });
        const tableone = [...selectedOf('tableoneColumns'), ...($$('tableoneGroupSelect')?.value ? [$$('tableoneGroupSelect').value] : [])];
        const group = [...selectedOf('groupColumns'), ...($$('groupbySelect')?.value ? [$$('groupbySelect').value] : [])];
        body.append(el('div', { class: 'd-flex flex-wrap gap-2' },
            button('检查全部变量', 'outline-primary', () => checkReadiness(host, null, '全部变量')),
            button(`检查 TableOne 所选（${tableone.length}）`, 'outline-primary', () => tableone.length ? checkReadiness(host, tableone, 'TableOne') : flash('TableOne 页还没有选变量')),
            button(`检查分组分析所选（${group.length}）`, 'outline-primary', () => group.length ? checkReadiness(host, group, '分组分析') : flash('分组分析页还没有选变量'))), host,
            el('h6', { class: 'mt-4' }, '去分析'),
            el('div', { class: 'd-flex flex-wrap gap-2' }, button('TableOne', 'primary', () => switchPanel('tableone')), button('分组分析', 'primary', () => switchPanel('groupby')),
                button('分布诊断', 'primary', () => switchPanel('distdiag')), button('MICE 插补', 'primary', () => switchPanel('mice'))));
    }
    const $$ = id => $(id);

    /* Analysis errors the cleaning page can resolve get a direct link. */
    function stepForMessage(message) {
        if (/Excel待处理|结构性不适用/.test(message)) return 'missing';
        if (/混合存储|非数值/.test(message)) return 'dictionary';
        if (/标记为排除/.test(message)) return 'dictionary';
        return null;
    }
    window.flagCleaningHelp = async function (resource, response) {
        const banner = $('cleaningHelpBanner'); if (!banner) return;
        const ANALYSIS = /^\/api\/(tableone|group-analysis|distribution-diagnostics|mice-|stats\/|regression\/|survival|correlation-analysis|stratified-analysis|sensitivity-analysis|interaction-analysis|categorical-test|trend-test|model-evaluation)/;
        if (response.ok || !ANALYSIS.test(resource)) { if (response.ok) banner.hidden = true; return; }
        const data = await response.clone().json().catch(() => null);
        const message = data?.error || '', step = stepForMessage(message);
        if (!step) { banner.hidden = true; return; }
        const names = (data?.issues || []).map(i => i.variable);
        banner.replaceChildren(el('div', {}, message + (names.length ? ` 涉及：${names.slice(0, 8).join('、')}${names.length > 8 ? ' 等' : ''}` : '')),
            el('div', { class: 'mt-1' }, button('到清洗页处理', 'danger', () => { switchPanel('cleaning'); show(step); })));
        banner.hidden = false;
    };
    window.cleaningWorkflow = { load, show };
    if (currentData) load();
})();
