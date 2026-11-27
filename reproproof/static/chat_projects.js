'use strict';

// Each conversation belongs to one project (or the general workspace).
// The document classification selected in the library drawer is independent.
const chatProjects = (() => {
  let project = null, page = null, trash = [], editing = null, viewVersion = 0;
  const find = id => libraryFolders.all().find(f => f.id === id);
  const newDraftKey = () => project ? 'new-project-'+project : 'new';
  function address(key, value, replace=false) {
    const url = new URL(location.href);
    if (key!=='chat' || value!==url.searchParams.get('chat')) url.hash='';
    for(const name of ['project','chat','trash','draft_project']) url.searchParams.delete(name);
    if(key && value) url.searchParams.set(key,value);
    if(url.href!==location.href) history[replace?'replaceState':'pushState'](null,'',url);
  }
  function setChat(projectId) {
    ++viewVersion;page=null;project=projectId||null;
    $('project-page').hidden=true;$('workspace').classList.remove('view-project');
    const folder=find(project);
    libraryFolders.setScope(folder?.id||'');
    const back=$('chat-project-back');back.hidden=!folder;back.textContent=folder?.path||'';
    back.title=folder?'返回项目：'+folder.path:'';
    $('current-chat-menu').hidden=!state.chatId;
  }
  function row(chat, sidebar=false, deleted=false) {
    const item=el('div',sidebar?'history-row':'project-chat-row');
    const open=el('button',sidebar?'history-open':'project-chat-open');open.type='button';
    open.textContent=chat.title;open.title=chat.title;open.disabled=deleted;
    if(chat.id===state.chatId){open.classList.add('active');open.setAttribute('aria-current','page');}
    open.onclick=()=>loadChat(chat.id).catch(e=>toast(e.message,true));
    item.append(open);
    if(!sidebar){
      const time=el('time','chat-recency');
      const date=new Date(chat.trashed_at||chat.updated_at);
      time.dateTime=date.toISOString();time.textContent=date.toLocaleDateString('zh-CN');
      item.append(time);
    }
    const more=el('button',deleted?'text-button chat-restore':'chat-more',deleted?'恢复':'⋯');
    more.type='button';
    more.setAttribute('aria-label',(deleted?'恢复对话：':'管理对话：')+chat.title);
    more.onclick=()=>deleted?restore(chat).catch(e=>toast(e.message,true)):manage(chat);
    item.append(more);return item;
  }
  function render() {
    if(!page)return;
    const deleted=page==='trash',folder=find(project);
    const chats=deleted?trash:state.chats.filter(c=>c.project_id===project);
    $('project-page-title').textContent=deleted?'回收站':folder?.path||'研究项目';
    $('project-list-title').textContent=deleted?'已删除的对话':'项目对话';
    $('project-library').hidden=deleted;$('project-chat-new').hidden=deleted;
    $('project-chats').replaceChildren(...chats.map(c=>row(c,false,deleted)));
    $('project-empty').textContent=chats.length?'':deleted?'回收站为空。':'这个项目还没有对话。';
  }
  async function show(id, navigation=true) {
    const deleted=id==='trash';
    if(!deleted&&!find(id)){toast('项目已不存在，请重新选择。',true);newChat();return;}
    newChat(deleted?null:id,false);
    page=deleted?'trash':'project';
    $('workspace').classList.add('view-project');$('project-page').hidden=false;
    $('chat-project-back').hidden=true;$('current-chat-menu').hidden=true;
    $('chat-title').textContent='';
    if(navigation)address(deleted?'trash':'project',deleted?'1':id);
    render();const version=viewVersion;
    if(deleted){
      const result=await api('/api/chats?trash=true');
      if(version!==viewVersion)return;
      trash=result.chats;render();
    } else {await loadHistory();}
    if(version===viewVersion)$('project-page-title').focus();
  }
  async function restore(chat) {
    await api('/api/chats/'+chat.id+'/restore',{});
    trash=trash.filter(c=>c.id!==chat.id);await loadHistory();render();toast('对话已恢复。');
  }
  function manage(chat) {
    editing={chat,op:null};
    $('chat-manage-title').textContent='管理对话';$('chat-manage-description').textContent=chat.title;
    $('chat-commands').hidden=false;$('chat-name-field').hidden=true;$('chat-project-field').hidden=true;
    $('chat-manage-save').hidden=true;$('chat-manage-error').textContent='';
    $('chat-manage').showModal();
  }
  function action(op) {
    const chat=editing.chat;editing.op=op;
    $('chat-commands').hidden=true;$('chat-name-field').hidden=op!=='rename';
    $('chat-project-field').hidden=op!=='move';$('chat-manage-save').hidden=false;
    $('chat-manage-title').textContent={rename:'重命名对话',move:'移动对话',trash:'删除对话'}[op];
    $('chat-manage-save').textContent=op==='trash'?'移入回收站':'保存';
    if(op==='trash')$('chat-manage-description').textContent='「'+chat.title+'」将移入回收站，可恢复到原项目。';
    if(op==='rename'){const name=$('chat-name');name.value=chat.title;name.focus();name.select();}
    if(op==='move'){
      const target=$('chat-project-target');
      target.replaceChildren(new Option('未归入项目',''),...libraryFolders.all().map(f=>new Option(f.path,f.id)));
      target.value=chat.project_id||'';target.focus();
    }
  }
  async function save(event){
    event.preventDefault();if(!editing?.op)return;
    const {chat,op}=editing,button=$('chat-manage-save');
    const payload=op==='move'?{project_id:$('chat-project-target').value||null}:op==='rename'?{title:$('chat-name').value.trim()}:{};
    if(op==='rename' && !payload.title){$('chat-manage-error').textContent='请输入对话名称。';return;}
    button.disabled=true;
    try{
      const result=await api('/api/chats/'+chat.id+'/'+op,payload);
      $('chat-manage').close();
      if(chat.id===state.chatId){
        if(op==='trash'){
          if(project)await show(project);else newChat();
        } else if(op==='move')setChat(result.project_id);
        else $('chat-title').textContent=result.title;
      }
      await loadHistory();render();
      toast({rename:'对话已重命名。',move:'已更新对话所属项目。',trash:'对话已移入回收站。'}[op]);
    }catch(e){$('chat-manage-error').textContent=e.message;}
    finally{button.disabled=false;}
  }
  async function fromUrl(remember) {
    const params=new URLSearchParams(location.search);
    if(params.has('trash'))return show('trash',false);
    if(params.has('project'))return show(params.get('project'),false);
    if(params.has('draft_project'))return newChat(find(params.get('draft_project'))?.id||null,false);
    const id=params.get('chat')||(remember?accountLocal.getItem('reproproof-current-chat'):null);
    if(id&&state.chats.some(c=>c.id===id))return loadChat(id,false);
    newChat(null,false);
  }
  function initialize() {
    $('chat-trash-open').onclick=()=>show('trash').catch(e=>toast(e.message,true));
    $('project-chat-new').onclick=()=>newChat(project);
    $('project-library').onclick=()=>{libraryFolders.setScope(project);openDrawer('library');};
    $('chat-project-back').onclick=()=>show(project).catch(e=>toast(e.message,true));
    $('current-chat-menu').onclick=()=>{const chat=state.chats.find(c=>c.id===state.chatId);if(chat)manage(chat);};
    for(const op of ['move','rename','trash'])$('chat-'+op).onclick=()=>action(op);
    $('chat-manage-form').onsubmit=save;$('chat-manage-close').onclick=()=>$('chat-manage').close();
    window.addEventListener('popstate',()=>fromUrl(false).catch(e=>toast(e.message,true)));
  }
  return {get id(){return project;},get page(){return page;},row,show,render,initialize,setChat,address,fromUrl,newDraftKey};
})();
