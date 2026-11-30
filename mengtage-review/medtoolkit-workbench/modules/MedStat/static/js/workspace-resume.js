/* Restore saved data from the authenticated session; browser storage contains UI drafts only. */
(function(){
    let workspace=null, restoring=false, epoch=0;
    const controls=['missingPolicySearch','missingPolicyCodes','missingPolicyCodeType','repairRule','repairStructuralCode','repairStructuralType','repairParameter','repairMapFrom','repairMapTo','repairMapFromType','repairMapToType','miVariableSearch','miVariableFilter','miceM','miceMaxIter','miceStrategy'];
    const initial=Object.fromEntries(controls.map(id=>[id,document.getElementById(id)?.value]));
    const status=document.createElement('div');status.id='workspaceResumeStatus';status.className='small text-muted mb-2';status.setAttribute('role','status');document.getElementById('panel-preview').before(status);
    const key=()=> 'medstat-ui-v1:'+workspace;
    function snapshot(){
        if(!workspace||restoring)return;
        const state={controls:{},selections:{},roles:{},methods:{},matrix:Array.from(miPredictorChoices),cleaning:Array.from(document.querySelectorAll('#missingPolicyColumns input:checked'),e=>e.value),panel:document.querySelector('.sidebar-nav a.active[data-panel]')?.dataset.panel||'preview'};
        for(const id of controls)state.controls[id]=document.getElementById(id)?.value;
        document.querySelectorAll('.variable-picker').forEach(box=>{const select=box.nextElementSibling;if(select?.tagName==='SELECT')state.selections[select.id]=Array.from(select.selectedOptions,o=>o.value);});
        document.querySelectorAll('.imputation-role').forEach(e=>state.roles[e.dataset.column]=e.value);
        document.querySelectorAll('.imputation-method').forEach(e=>state.methods[e.dataset.column]=e.value);
        try{sessionStorage.setItem(key(),JSON.stringify(state));}catch{status.textContent='浏览器未保存界面草稿；已应用规则仍保存在当前数据中。';}
    }
    function read(){try{return JSON.parse(sessionStorage.getItem(key())||'null');}catch{return null;}}
    function resetTransient(){
        repairPreview=null;missingPreview=null;importedCleaningPlan=null;importedCleaningToken=null;importedCleaningMapping=null;document.getElementById('cleaningMappingEditor').hidden=true;document.getElementById('cleaningMappingRows').replaceChildren();
        document.getElementById('applyCleaningPlan').disabled=true;miPredictorChoices.clear();
    }
    function clearResults(){
        ['miceResults','tableoneResults','groupbyResults','corrResults','distDiagResults'].forEach(id=>{const e=document.getElementById(id);if(e)e.style.display='none';});
        ['olsResults','logitResults','glmResults','diagResults','ttestResults','anovaResults','pairwiseResults','statCorrResults','propResults','miRegressionResult','imputationResultNote','survivalTables','survivalStatus'].forEach(id=>document.getElementById(id)?.replaceChildren());
        document.querySelectorAll('.js-plotly-plot').forEach(e=>Plotly.purge(e));
        ['miceStatBefore','miceStatAfter','miceStatDatasets'].forEach(id=>{const e=document.getElementById(id);if(e)e.textContent='—';});
        document.querySelectorAll('#panel-mice tbody,#panel-missing tbody,#panel-outliers tbody').forEach(e=>e.replaceChildren());
        document.getElementById('runMiRegression').disabled=true;
        document.getElementById('outlierStatus').replaceChildren();
        document.getElementById('exportOutliersBtn').disabled=true;
        document.getElementById('outlierPreviewSection').style.display='none';
        document.getElementById('outlierPreviewContent').replaceChildren();

    }
    window.medstatResume={inputChanged(){
        clearResults();
        if(typeof historicalRevision!=='undefined')historicalRevision=null;
        const replay=document.getElementById('replayHistoricalRun');if(replay)replay.disabled=true;
        status.textContent='数据或变量类型已更新；旧分析结果已清除，请按当前输入重新运行。';
    },restoredInput(){
        resetTransient();clearResults();
        ['repairStatus','cleaningPlanStatus','cleaningHistory'].forEach(id=>document.getElementById(id).replaceChildren());
        status.textContent='已恢复历史输入；旧结果已清除。清洗草稿尚未应用，须重新预览。';
    },uploadStarted(){epoch++;},newDataset(id){
        snapshot();workspace=id;resetTransient();
        if(typeof selectedHistoricalRun!=='undefined'){selectedHistoricalRun=null;historicalRevision=null;}
        ['runHistoryList','runHistoryDetail','runHistoryStatus'].forEach(id=>document.getElementById(id)?.replaceChildren());
        clearResults();

        for(const id of controls){const e=document.getElementById(id);if(e)e.value=initial[id];}
        document.getElementById('missingPolicyColumns').replaceChildren();
        ['cleaningPlanStatus','repairStatus','repairAudit','missingPolicyStatus','cleaningHistory'].forEach(id=>document.getElementById(id).replaceChildren());
        document.querySelectorAll('.variable-picker').forEach(box=>{const select=box.nextElementSibling;if(select?.tagName==='SELECT'){Array.from(select.options).forEach(o=>o.selected=false);select.dispatchEvent(new Event('change'));}});
        toggleRepairParameters();status.textContent='新数据已载入，上一份数据的清洗草稿和MICE配置已清除。';
    }};
    document.addEventListener('input',snapshot);
    document.addEventListener('change',snapshot);
    document.addEventListener('click',()=>setTimeout(snapshot,0));
    window.addEventListener('pagehide',snapshot);
    async function resume(){
        const started=epoch;
        try{
            const response=await fetch('/api/workspace');const data=await response.json();
            if(epoch!==started)return;
            if(!response.ok)throw Error(data.error||'无法恢复当前数据');
            if(!data.loaded)return;
            restoring=true;workspace=data.workspace_id;const state=read();
            currentData=data.data;currentVariableTypes=data.variable_types;currentMissingCounts=data.missing_counts;
            currentFilename=data.filename;currentRowCount=data.row_count;currentColumnCount=data.column_count;
            populatePreview();populateTypeTable();populateSelects();updateGroupOptions();
            await loadMissingPolicyEditor(()=>epoch===started);if(epoch!==started)return;
            resetTransient();
            if(state){
                for(const [id,value] of Object.entries(state.controls||{})){const e=document.getElementById(id);if(e&&controls.includes(id))e.value=value;}
                populateImputationExclusions();
                for(const [id,values] of Object.entries(state.selections||{})){const e=document.getElementById(id);if(e?.tagName==='SELECT'&&Array.isArray(values)){Array.from(e.options).forEach(o=>o.selected=!o.disabled&&values.includes(o.value));e.dispatchEvent(new Event('change'));}}
                document.querySelectorAll('.imputation-role').forEach(e=>{const value=state.roles?.[e.dataset.column];if(Array.from(e.options).some(o=>o.value===value&&!o.disabled))e.value=value;});
                document.querySelectorAll('.imputation-method').forEach(e=>{e.value=state.methods?.[e.dataset.column]||'';e.disabled=e.closest('div').querySelector('.imputation-role').value!=='target';});
                (state.matrix||[]).forEach(([key,value])=>miPredictorChoices.set(key,value));
                document.querySelectorAll('#missingPolicyColumns input').forEach(e=>e.checked=(state.cleaning||[]).includes(e.value));
            }else populateImputationExclusions();
            toggleRepairParameters();filterMissingPolicyColumns();updateMiSelectionSummary();filterMiVariables();
            const panel=state?.panel&&document.getElementById('panel-'+state.panel)?state.panel:'preview';
            document.querySelectorAll('.analysis-panel').forEach(e=>e.style.display=e.id==='panel-'+panel?'block':'none');
            document.querySelectorAll('.sidebar-nav a[data-panel]').forEach(e=>e.classList.toggle('active',e.dataset.panel===panel));
            status.textContent='已恢复当前数据和界面选择；草稿尚未应用，清洗/导入须重新预览。结果未自动重跑。';
        }catch(error){status.textContent='恢复失败：'+error.message;}finally{restoring=false;}
    }
    resume();
})();
