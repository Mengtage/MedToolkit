/* Visible, keyboard-operable variable choices; native selects retain form state. */
(function () {
    const ids = ['survivalTime','survivalEvent','survivalGroup','survivalPredictors','miRegressionY','miRegressionX','tableoneOverrideTargets','tableoneColumns','groupColumns','distDiagTargetSelect','distDiagGroupSelect','tableoneGroupSelect','groupbySelect',
        'evalOutcomeVar','evalPredictionVar','evalOldPredictionVar','olsYVar','olsXVars','logitYVar',
        'logitXVars','glmYVar','glmXVars','ttestGroup1','ttestGroup2','ttestContVar',
        'anovaContVar','anovaGroupVar','corrVar1','corrVar2'];
    ids.forEach(id => {
        const select=document.getElementById(id);if(!select)return;
        const box=document.createElement('div');box.className='variable-picker mb-2';
        const input=document.createElement('input');input.type='search';input.id=id+'Search';input.className='form-control form-control-sm';input.placeholder='输入变量名检索';input.setAttribute('aria-label','检索变量 '+id);
        const selected=document.createElement('div');selected.className='d-flex flex-wrap gap-1 my-1';selected.setAttribute('role','group');selected.setAttribute('aria-label','已选变量 '+id);
        selected.style.cssText='max-height:160px;overflow:auto;border:1px solid #dee2e6;border-radius:4px;padding:4px';
        const chosen=document.createElement('div');chosen.className='d-flex justify-content-between align-items-center';
        const count=document.createElement('small');count.id=id+'SelectedCount';count.setAttribute('aria-live','polite');
        const clear=document.createElement('button');clear.type='button';clear.className='btn btn-sm btn-outline-secondary';clear.textContent='清空已选';clear.setAttribute('aria-label','清空已选变量 '+id);
        clear.onclick=()=>{allOptions().filter(o=>o.value&&o.selected&&!o.disabled).forEach(o=>{o.selected=false;});select.dispatchEvent(new Event('change',{bubbles:true}));render();};
        chosen.append(count,clear);chosen.hidden=!select.multiple;
        const list=document.createElement('div');list.id=id+'Choices';list.style.cssText='max-height:160px;overflow:auto;border:1px solid #dee2e6;border-radius:4px';input.setAttribute('aria-controls',list.id);
        const status=document.createElement('small');status.id=id+'SearchStatus';status.setAttribute('aria-live','polite');
        box.append(input,chosen,selected,list,status);select.before(box);select.hidden=true;select.style.display='none';
        function allOptions(){return Array.from(select.options);}
        function set(option,on){if(!select.multiple){select.value=on?option.value:'';}else option.selected=on;select.dispatchEvent(new Event('change',{bubbles:true}));render();}
        function render(){
            const terms=input.value.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
            const options=Array.from(select.options),matches=options.filter(o=>o.value && terms.every(t=>(o.textContent+' '+o.value).toLocaleLowerCase().includes(t)));
            const picked=options.filter(o=>o.value&&o.selected);
            count.textContent=`已选 ${picked.length} 项`;clear.disabled=!picked.some(o=>!o.disabled);
            selected.replaceChildren();list.replaceChildren();
            options.filter(o=>o.value&&o.selected).forEach(o=>{const b=document.createElement('button');b.type='button';b.className='btn btn-sm btn-outline-primary';b.textContent=o.textContent+' ×';b.setAttribute('aria-label','移除 '+o.textContent);b.onclick=()=>set(o,false);selected.append(b);});
            if(select.multiple&&matches.some(o=>!o.disabled)){const b=document.createElement('button');b.type='button';b.className='btn btn-sm btn-outline-secondary';b.textContent='选择当前筛选结果（'+matches.filter(o=>!o.disabled).length+'）';b.onclick=()=>{matches.filter(o=>!o.disabled).forEach(o=>o.selected=true);select.dispatchEvent(new Event('change',{bubbles:true}));render();};list.append(b);}
            matches.forEach(o=>{const b=document.createElement('button');b.type='button';b.className='btn btn-sm text-start w-100';b.textContent=(o.selected?'✓ ':'')+o.textContent;b.disabled=o.disabled;b.setAttribute('aria-pressed',String(o.selected));b.dataset.value=o.value;b.onclick=()=>set(o,!o.selected);list.append(b);});
            if(!matches.length){const empty=document.createElement('div');empty.textContent='没有匹配变量';list.append(empty);}
            status.textContent='匹配 '+matches.length+' 项，已选 '+options.filter(o=>o.value&&o.selected).length+' 项；搜索保留已选变量';
        }
        input.addEventListener('input',render);select.addEventListener('change',render);
        box.addEventListener('keydown',e=>{const buttons=Array.from(list.querySelectorAll('button:not(:disabled)'));if(e.key==='Escape'){input.focus();return;}if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();let i=buttons.indexOf(document.activeElement);i=e.key==='ArrowDown'?Math.min(i+1,buttons.length-1):Math.max(i-1,0);buttons[i]?.focus();}if(e.key==='Enter'&&e.target===input){e.preventDefault();buttons.find(b=>b.dataset.value)?.click();}});
        new MutationObserver(render).observe(select,{childList:true,subtree:true,characterData:true});render();
    });
})();
