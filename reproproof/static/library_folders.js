'use strict';

// The UI selects a stable folder ID. Existing name-based library integrations
// still receive the human-readable path when they display or export a record.
const libraryFolders = (() => {
  let folders = [], scope = '', totals = {total:0, unfiled:0}, editing = null;
  const expanded = new Set(), picked = new Set();
  const current = () => folders.find(f => f.id === scope);
  const targetFor = path => folders.find(f => f.path === path)?.id;
  const filter = () => scope === 'unfiled' ? {unfiled:true} : scope ? {folder_id:scope} : {};

  function setScope(id) {
    const old = current()?.path;
    if (id !== scope) {
      $('library-query').value = '';
      $('library-access').value = 'all';
    }
    scope = id;
    const next = current();
    picked.clear();
    try { localStorage.setItem('reproproof-library-folder', id); } catch {}
    if (next) {
      $('collection').value = next.path;
      $('library-destination').value = next.path;
      $('save-search-collection').value = next.path;
      for (let p = next; p; p = folders.find(f => f.id === p.parent_id)) expanded.add(p.id);
    } else {
      if ($('collection').value === old) $('collection').value = '默认文库';
      if ($('library-destination').value === old) $('library-destination').value = '';
      if ($('save-search-collection').value === old) $('save-search-collection').value = '';
    }
    $('library-export-links').hidden = true;
    render();
  }

  function option(value, text) { return new Option(text, value); }
  function render() {
    const view = $('library-collection');
    view.replaceChildren(option('', '全部文献'), option('unfiled', '未分类文献'),
                         ...folders.map(f => option(f.id, f.path)));
    view.value = scope;
    const paths=$('folder-paths');
    paths.replaceChildren(...folders.map(f => option(f.path, f.path)));
    const previous = $('folder-target').value;
    $('folder-target').replaceChildren(option('', '选择项目或子分类'), ...folders.map(f => option(f.id, f.path)));
    if (folders.some(f => f.id === previous)) $('folder-target').value = previous;
    $('folder-create').textContent = current() ? '新建子分类' : '新建项目';
    $('folder-rename').hidden = !current();
    $('folder-delete').hidden = !current() || current().paper_count > 0 || folders.some(f=>f.parent_id===scope);
    $('library-count').textContent = String(totals.total);
    const tree=$('project-tree'); tree.replaceChildren();
    function row(id,name,count,depth,children=false) {
      const line=el('div','project-row'); line.style.setProperty('--level',depth);
      line.dataset.project=id;
      if (children) {
        const toggle=el('button','project-expand',expanded.has(id)?'▾':'▸');
        toggle.type='button'; toggle.setAttribute('aria-expanded',String(expanded.has(id)));
        toggle.setAttribute('aria-label',(expanded.has(id)?'折叠':'展开')+name);
        toggle.onclick=()=>{if(expanded.has(id)) expanded.delete(id); else expanded.add(id); render();};
        line.append(toggle);
      } else line.append(el('span','project-spacer'));
      const open=el('button','project-open'); open.type='button'; open.title=name;

      open.append(icon('folder'),el('span','project-label',name),el('span','project-count',String(count)));
      open.onclick=()=>{
        if(id==='unfiled'){setScope(id);openDrawer('library');}
        else chatProjects.show(id).catch(e=>toast(e.message,true));
      };
      line.append(open); tree.append(line);
    }
    const groups=new Map();
    for (const f of folders) {
      if (!groups.has(f.parent_id)) groups.set(f.parent_id,[]);
      groups.get(f.parent_id).push(f);
    }
    function branch(parent,depth) {
      for (const f of groups.get(parent)||[]) {
        row(f.id,f.name,f.paper_count,depth,groups.has(f.id));
        if (expanded.has(f.id)) branch(f.id,depth+1);
      }
    }
    branch(null,0);
    if (totals.unfiled || scope==='unfiled') row('unfiled','未分类文献',totals.unfiled,0);
    updateChatCounts();selection();
  }

  function updateChatCounts() {
    const counts=new Map();
    for(const chat of state.chats) if(chat.project_id)counts.set(chat.project_id,(counts.get(chat.project_id)||0)+1);
    for(const line of $('project-tree').children){
      const id=line.dataset.project;
      if(id==='unfiled')continue;
      const count=counts.get(id)||0, active=id===chatProjects.id;
      const label=line.querySelector('.project-count');
      label.textContent=String(count);label.title=count+' 个对话';
      line.classList.toggle('selected',active);
      line.querySelector('.project-open').setAttribute('aria-current',active?'true':'false');
    }
  }

  function catalog(data) {
    const old = current()?.path;
    folders=data.folders; totals={total:data.total,unfiled:data.unfiled};
    if (old && old !== current()?.path) {
      for (const id of ['collection','library-destination','save-search-collection']) {
        if ($(id).value === old) $(id).value = current()?.path || (id==='collection'?'默认文库':'');
      }
    }
    if (scope && scope!=='unfiled' && !current()) setScope('');
    else render();
  }
  async function refresh() { catalog(await api('/api/library/folders')); }
  function selection() {
    $('folder-batch').hidden = !picked.size;
    $('folder-selection-count').textContent='已选 '+picked.size+' 篇';
    const destination=$('folder-target').value;
    $('folder-file').disabled = !picked.size || !destination;
    $('folder-move').hidden = !current() || ![...picked].every(id =>
      state.libraryPapers.find(p=>p.id===id)?.collections.includes(current().path));
    $('folder-move').disabled = !destination || destination===scope;
  }
  function checkbox(paper) {
    const input=el('input','project-paper-check');input.type='checkbox';input.checked=picked.has(paper.id);
    input.setAttribute('aria-label','选择文献：'+paper.title);
    input.onchange=()=>{if(input.checked)picked.add(paper.id);else picked.delete(paper.id);selection();};
    return input;
  }
  function clearPicked() { picked.clear();selection(); }
  function memberships(paper, container) {
    for(const path of paper.collections||[]) {
      const fid=targetFor(path);
      if(!fid)continue;
      const btn=el('button','text-button','从「'+path+'」移出');btn.type='button';
      btn.onclick=async()=>{
        btn.disabled=true;
        try {
          await api('/api/library/folders/'+fid+'/members',{paper_ids:[paper.id],operation:'remove'});
          await loadLibrary();toast('已移出分类，文献保留在全部文献中。');
        } catch(e){toast(e.message,true);btn.disabled=false;}
      };
      container.append(btn);
    }
  }

  function editor(mode, folder=null) {
    editing={mode,folder,fromSidebar:$('drawer').hidden};
    const deleting=mode==='delete', creating=mode==='create';
    $('folder-dialog-title').textContent = creating ? (folder?'新建子分类':'新建研究项目') : deleting?'删除空分类':'重命名分类';
    $('folder-parent').textContent = folder ? (creating?'位置：':'当前分类：')+folder.path : '';
    $('folder-name-field').hidden=deleting; $('folder-name').disabled=deleting;
    $('folder-name').value=mode==='rename'?folder.name:'';
    $('folder-confirm').textContent=creating?'创建':deleting?'删除':'保存';
    $('folder-error').textContent='';
    $('folder-dialog').showModal();
    if(!deleting)$('folder-name').focus();
  }
  async function initialize() {
    for (const id of ['collection','library-destination','save-search-collection']) $(id).setAttribute('list','folder-paths');
    $('new-library-project').onclick=()=>editor('create');
    $('folder-create').onclick=()=>editor('create',current());
    $('folder-rename').onclick=()=>editor('rename',current());
    $('folder-delete').onclick=()=>editor('delete',current());
    $('folder-dismiss').onclick=()=>$('folder-dialog').close();
    $('folder-target').onchange=selection;
    async function filePicked(operation) {
      const fid=$('folder-target').value;
      if(!fid||!picked.size)return;
      $('folder-file').disabled=$('folder-move').disabled=true;
      try {
        const r=await api('/api/library/folders/'+fid+'/members',{paper_ids:[...picked],operation,
          ...(operation==='move'?{source_id:scope}:{})});
        clearPicked();await loadLibrary();toast((operation==='move'?'已移动 ':'已新增归属 ')+r.changed+' 篇。');
      } catch(e){toast(e.message,true);selection();}
    };
    $('folder-file').onclick=()=>filePicked('add');
    $('folder-move').onclick=()=>filePicked('move');
    $('folder-use').onclick=()=>{
      const refs=[...new Set([...paperReferences(), ...[...picked].map(id=>'library:'+id)])];
      if(refs.length>4){toast('本轮最多选择 4 篇论文，请调整所选资料。',true);return;}
      if(chatProjects.page)newChat(chatProjects.id);
      $('paper-refs').value=refs.join('\n');updateSelections();closeDrawer();$('question').focus();
      toast('所选文献已加入本轮资料。');
    };
    $('folder-form').onsubmit=async event=>{
      event.preventDefault();
      const {mode,folder,fromSidebar}=editing, name=$('folder-name').value.trim();
      const button=$('folder-confirm'); button.disabled=true;
      try{
        let id=folder?.id;
        if(mode==='create') id=(await api('/api/library/folders',{name,parent_id:id||null})).id;
        else if(mode==='rename') await api('/api/library/folders/'+id+'/rename',{name});
        else {await api('/api/library/folders/'+id+'/delete',{});id=folder.parent_id||'';}
        await refresh();setScope(id);$('folder-dialog').close();
        if(fromSidebar && id) await chatProjects.show(id);
        else if(mode==='delete' && chatProjects.id===folder.id) {
          if(id)await chatProjects.show(id);else newChat();
        } else {chatProjects.render();openDrawer('library');}
      }catch(e){$('folder-error').textContent=e.message;}
      finally{button.disabled=false;}
    };
    await refresh();
    let last='';
    try { last=localStorage.getItem('reproproof-library-folder')||''; } catch {}
    if(last==='unfiled'||folders.some(f=>f.id===last)) setScope(last);
  }
  return {initialize, catalog, refresh, setScope, filter, targetFor, checkbox, memberships, clearPicked,
          current, all:()=>folders, updateChatCounts, get scope(){return scope;}};
})();
