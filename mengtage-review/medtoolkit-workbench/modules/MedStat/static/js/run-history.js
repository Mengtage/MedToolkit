let selectedHistoricalRun=null, historicalRevision=null;
const replayEndpoints=new Set(['/api/missing-analysis','/api/outlier-detection','/api/distribution-diagnostics','/api/mice-impute','/api/tableone','/api/group-analysis','/api/correlation-analysis','/api/survival','/api/regression/ols','/api/regression/logit','/api/regression/glm','/api/stats/normality','/api/stats/ttest','/api/stats/pairwise','/api/stats/anova','/api/stats/correlation','/api/stats/proportion']);
async function loadRunHistory(){
    const response=await fetch('/api/run-history');const data=await response.json();const box=document.getElementById('runHistoryList');box.replaceChildren();
    if(!response.ok){document.getElementById('runHistoryStatus').textContent=data.error;return;}
    data.runs.forEach(run=>{const b=document.createElement('button');b.className='btn btn-sm btn-outline-secondary d-block my-1';b.dataset.runId=run.run_id;b.textContent=run.created_at+' · '+run.result_name+' · '+(run.outcome==='failed'?'失败':'已完成')+' · '+run.run_id.slice(0,8);b.onclick=()=>showHistoricalRun(run.run_id);box.append(b);});
    if(!data.runs.length)box.textContent='当前数据尚无分析运行记录';
}
async function showHistoricalRun(id){
    historicalRevision=null;const response=await fetch('/api/run-history?run_id='+encodeURIComponent(id));const data=await response.json();if(!response.ok){document.getElementById('runHistoryStatus').textContent=data.error;return;}
    selectedHistoricalRun=data.record;const box=document.getElementById('runHistoryDetail');box.replaceChildren();
    const title=document.createElement('h6');title.textContent='历史记录：'+data.record.result_name+'（不代表当前结果）';box.append(title);
    const config=document.createElement('pre');config.style.whiteSpace='pre-wrap';config.textContent='参数：\n'+JSON.stringify(data.record.configuration.parameters,null,2);box.append(config);
    const details=document.createElement('details');const summary=document.createElement('summary');summary.textContent='查看当时结果与版本';const content=document.createElement('pre');content.style.whiteSpace='pre-wrap';content.textContent=JSON.stringify(data.record,null,2);details.append(summary,content);box.append(details);
    const download=document.createElement('button');download.className='btn btn-sm btn-outline-secondary me-2';download.textContent='下载此运行记录';download.onclick=()=>{const url=URL.createObjectURL(new Blob([JSON.stringify(data.record,null,2)],{type:'application/json'}));const a=document.createElement('a');a.href=url;a.download='medstat-run-'+id+'.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);};box.append(download);
    const restore=document.createElement('button');restore.className='btn btn-sm btn-outline-primary me-2';restore.id='restoreRunInput';restore.textContent='恢复此运行的数据与清洗规则';restore.disabled=!data.record.input_snapshot_id;restore.onclick=()=>restoreHistoricalInput(id);box.append(restore);
    const replay=document.createElement('button');replay.className='btn btn-sm btn-primary';replay.id='replayHistoricalRun';replay.textContent='按上述参数重新运行';replay.disabled=true;replay.onclick=replayHistoricalRun;box.append(replay);
    document.getElementById('runHistoryStatus').textContent=data.program_matches?'可先恢复输入，再核对参数重新运行。':'程序版本已变化；恢复输入后，重新运行使用当前程序。';
}
async function restoreHistoricalInput(id){
    const response=await fetch('/api/run-history',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({run_id:id})});const data=await response.json();if(!response.ok){document.getElementById('runHistoryStatus').textContent=data.error;return;}
    const fresh=await fetch('/api/workspace');const workspace=await fresh.json();if(!fresh.ok){document.getElementById('runHistoryStatus').textContent=workspace.error;return;}
    currentData=workspace.data;currentVariableTypes=workspace.variable_types;currentMissingCounts=workspace.missing_counts;currentRowCount=workspace.row_count;currentColumnCount=workspace.column_count;
    window.medstatResume.restoredInput();
    populatePreview();populateTypeTable();populateSelects();updateGroupOptions();populateImputationExclusions();
    await loadMissingPolicyEditor();
    if(selectedHistoricalRun?.run_id!==id){historicalRevision=null;document.getElementById('runHistoryStatus').textContent='输入已恢复，但当前选中另一条记录，请重新核对';return;}
    historicalRevision=data.current_revision;const canReplay=replayEndpoints.has(data.record.configuration.endpoint)&&!Object.keys(data.record.parent_runs||{}).length;
    document.getElementById('replayHistoricalRun').disabled=!canReplay;
    document.getElementById('runHistoryStatus').textContent='已恢复输入；尚未重跑。'+(canReplay?'请核对上述参数后重新运行。':'此运行依赖其他模型或当前不支持直接重跑，请到相应分析页设置。');
}
async function replayHistoricalRun(){
    const run=selectedHistoricalRun;const status=document.getElementById('runHistoryStatus');const button=document.getElementById('replayHistoricalRun');button.disabled=true;
    if(!run||!historicalRevision||!replayEndpoints.has(run.configuration.endpoint)){status.textContent='请先恢复并核对输入';return;}
    const revision=historicalRevision;historicalRevision=null;
    try{status.textContent='正在按历史参数创建新运行…';const response=await fetch(run.configuration.endpoint,{method:'POST',headers:{'Content-Type':'application/json','X-Medstat-Revision':revision},body:JSON.stringify(run.configuration.parameters)});const data=await response.json();if(!response.ok||data.success===false)throw Error(data.error||'运行失败');const renderers={'/api/mice-impute':displayMiceResults,'/api/regression/ols':displayOLSResults,'/api/regression/logit':displayLogitResults,'/api/regression/glm':displayGLMResults,'/api/tableone':displayTableoneResults,'/api/group-analysis':displayGroupbyResults,'/api/correlation-analysis':displayCorrelationResults,'/api/missing-analysis':displayMissingAnalysis};if(renderers[run.configuration.endpoint])renderers[run.configuration.endpoint](data);status.textContent='已创建新的运行记录，旧记录保留。新运行：'+(data.analysis_run?.run_id||'请刷新列表查看');await loadRunHistory();}catch(error){status.textContent='重新运行失败：'+error.message;}
}
