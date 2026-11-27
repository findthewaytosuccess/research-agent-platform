'use strict';

const $ = id => document.getElementById(id);
const state = { uploads: [], selectedUploads: new Set(), chatId: null, chats: [], messages: [], catalog: null, servers: [], selectedServers: new Set(), busy: false, uploadBusy: false, chatSeq: 0, followTail: true, pollToken: 0, evidence: null, drawerFocus: null, tool: null, libraryPapers: [], librarySeq: 0, ideas: [], ideasSeq: 0, selectedIdeaId: null, selectedIdea: null, editingIdea: null, ideaReferenceSeq: 0, citationOptions: [], evidenceOptions: [], manuscripts: [], selectedManuscript: null };
const starters = {
  literature: { question: '帮我调研 polymer composites thermal conductivity 的相关文献，比较研究方法、证据及仍需验证的问题。', sources: [], cases: [] },
  organize: { question: '请整理 Adam 与 AMSGrad 的相关文献，按优化与收敛性主题建立文库，输出证据矩阵和 BibTeX 引用。', sources: [], cases: [], refs: ['https://arxiv.org/abs/1412.6980', 'https://arxiv.org/abs/1904.09237'], collection: '优化算法与收敛性', planOnly: true },
  reproduction: { question: '请复现 https://arxiv.org/abs/1904.09237 中的凸优化反例，先制定方案再执行有限步数实验。', sources: [], cases: [], refs: ['https://arxiv.org/abs/1904.09237'], collection: 'Adam 收敛反例复现', planOnly: false },
  materials: { question: '材料 A 三次导热率记录的平均数是多少？比较 A 与 B 的材料性能还需要什么证据？', sources: ['open_question/field_note.md', 'open_question/review_note.md'], cases: ['table/mean.json'] },
  ode: { question: '请运行前向欧拉法的 100 步和 4 步实验，比较终点误差，并独立核验是否满足给定容限。', sources: ['ode/source.md'], cases: ['ode/pass.json', 'ode/coarse.json'] },
  filter: { question: '只比较已有的经典线性滤波资料，提出估计误差的可检验假设和实验设计，列出还缺少哪些证据。', sources: ['open_question/kalman_bibliography.md', 'open_question/kalman_design.md'], cases: [] },
};
const stageNames = { classify_intent: '理解研究问题', prepare_query: '整理检索词', discover: '检索公开文献', fetch: '获取论文内容', local_documents: '读取本地资料', index_documents: '建立文献索引', retrieve: '检索相关证据', synthesize: '比较与综合证据', protocol: '设计实验协议', execute: '执行与独立核验', report: '生成研究报告', organize: '整理文献与引用', organize_library: '整理文献与引用', reproduction: '规划论文复现', reproduce: '执行论文复现流程', resolve_paper: '定位目标论文', extract_contract: '提取复现条件', plan_reproduction: '制定复现方案', preflight_reproduction: '检查复现条件', execute_reproduction: '运行复现实验', verify_reproduction: '独立核验复现结果', mcp_discover: '发现可用工具', mcp_choose: '选择研究工具', mcp_execute: '调用已授权工具', mcp_tools: '调用研究工具' };
const fileLabels = { 'research.md': '研究报告', 'documents.json': '文献与来源', 'retrieval.json': '检索证据片段', 'synthesis.json': '文献发现与比较', 'graph-trace.json': '完整研究轨迹', 'trace.json': '执行轨迹', 'receipt.json': '实验回执', 'verification.json': '独立核验结果', 'protocol.json': '冻结实验协议', 'observation.json': '实际观测', 'intent.json': '意图识别记录', 'index.json': '知识库索引', 'sources.json': '原文定位', 'checks.json': '实验核验清单', 'mcp-trace.json': 'MCP 工具调用记录', 'mcp-results.json': 'MCP 工具结果', 'plan.html': '排版复现方案', 'plan.md': '复现方案', 'preflight.json': '环境与证据预检', 'reproduction-verification.json': '复现独立核验', 'reproduction-plan.json': '结构化复现方案', 'reproduction-report.html': '排版复现报告', 'reproduction-report.md': '论文复现报告', 'reproduction.json': '复现流程记录', 'references.bib': 'BibTeX 引用', 'evidence-matrix.md': '文献证据矩阵', 'evidence-matrix.csv': '文献整理表格', 'library.json': '文库记录', 'library-index.json': '文献整理索引' };

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}
function icon(name, className = '') {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('class', 'icon ' + className);
  svg.setAttribute('aria-hidden', 'true');
  const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
  use.setAttribute('href', '#i-' + name);
  svg.append(use);
  return svg;
}
async function api(path, body) {
  const options = body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
  const response = await fetch(path, options);
  let value;
  try { value = await response.json(); } catch (_) { throw new Error('服务返回了无法读取的响应。'); }
  if (!response.ok) throw new Error(value.error || value.message || '请求未完成，请稍后重试。');
  return value;
}
function toast(text, error = false) {
  $('toast').textContent = text;
  $('toast').classList.toggle('error', error);
  $('toast').hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { $('toast').hidden = true; }, 4200);
}
function safeLink(raw) {
  if (typeof raw==='string' && /^\/\?chat=[0-9a-f]{32}#message-[0-9a-f]{32}$/.test(raw)) return raw;
  if(typeof raw==='string' && /^\/deep-research\?session=[0-9a-f]{32}(&[a-z]+=[a-z0-9-]+)*$/.test(raw))return raw;
  if (typeof raw !== 'string') return null;
  if (raw.startsWith('/artifacts/') && !raw.includes('\\')) return raw;
  try { const url = new URL(raw); return ['http:', 'https:'].includes(url.protocol) ? url.href : null; } catch (_) { return null; }
}

// Source text is untrusted: render a small Markdown subset through DOM nodes.
function inline(parent, text) {
  const pattern = /(\\[\\\[\]*`]|`[^`\n]+`|\*\*[^*\n]+\*\*|\[(?:\\.|[^\]\\\n])+\]\([^\s)]+\))/g;
  let last = 0;
  for (const match of text.matchAll(pattern)) {
    parent.append(document.createTextNode(text.slice(last, match.index)));
    const part = match[0];
    if (part.startsWith('\\')) parent.append(document.createTextNode(part.slice(1)));
    else if (part.startsWith('`')) parent.append(el('code', '', part.slice(1, -1)));
    else if (part.startsWith('**')) parent.append(el('strong', '', part.slice(2, -2)));
    else {
      const split = part.lastIndexOf('](');
      const label = part.slice(1,split).replace(/\\([\\\[\]*`])/g, '$1');
      const href = safeLink(part.slice(split + 2, -1));
      if (href) { const a = el('a', '', label); a.href = href; a.target = '_blank'; a.rel = 'noopener noreferrer'; parent.append(a); }
      else parent.append(document.createTextNode(label));
    }
    last = match.index + part.length;
  }
  parent.append(document.createTextNode(text.slice(last)));
}
function renderMarkdown(container, content) {
  container.replaceChildren();
  const lines = String(content || '').replace(/\r\n/g, '\n').split('\n');
  let index = 0;
  while (index < lines.length) {
    const line = lines[index];
    if (!line.trim()) { index++; continue; }
    if (/^```/.test(line)) {
      const wrapper = el('div', 'code-block');
      const label = el('div', 'code-label', line.slice(3).trim() || '文本'); wrapper.append(label);
      const code = []; index++;
      while (index < lines.length && !/^```/.test(lines[index])) code.push(lines[index++]);
      const copy = el('button', 'code-copy'); copy.type = 'button'; copy.append(icon('copy'), document.createTextNode('复制代码')); copy.onclick = () => copyText(code.join('\n'), copy, '复制代码'); label.append(copy);
      const pre = el('pre'); pre.append(el('code', '', code.join('\n'))); wrapper.append(pre); container.append(wrapper); index++; continue;
    }
    if (/^#{1,4}\s/.test(line)) { const level = line.match(/^#+/)[0].length; const heading = el('h' + level); inline(heading, line.slice(level).trim()); container.append(heading); index++; continue; }
    if (/^\s*\|/.test(line) && index + 1 < lines.length && /^[\s|:-]+$/.test(lines[index + 1])) {
      const table = el('table'); const head = el('thead'); const header = el('tr');
      const cells = row => row.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(x => x.trim());
      cells(line).forEach(text => { const cell = el('th'); inline(cell, text); header.append(cell); }); head.append(header); table.append(head); index += 2;
      const body = el('tbody');
      while (index < lines.length && /^\s*\|/.test(lines[index])) { const row = el('tr'); cells(lines[index++]).forEach(text => { const cell = el('td'); inline(cell, text); row.append(cell); }); body.append(row); }
      table.append(body); const wrapper = el('div', 'table-wrap'); wrapper.append(table); container.append(wrapper); continue;
    }
    if (/^\s*(?:[-*]|\d+\.)\s/.test(line)) {
      const ordered = /^\s*\d+\./.test(line); const list = el(ordered ? 'ol' : 'ul');
      while (index < lines.length && /^\s*(?:[-*]|\d+\.)\s/.test(lines[index])) { const li = el('li'); inline(li, lines[index++].replace(/^\s*(?:[-*]|\d+\.)\s/, '')); list.append(li); }
      container.append(list); continue;
    }
    if (/^>/.test(line)) { const quote = el('blockquote'); inline(quote, line.replace(/^>\s?/, '')); container.append(quote); index++; continue; }
    const parts = [line]; index++;
    while (index < lines.length && lines[index].trim() && !/^(?:#{1,4}\s|```|>|\s*[-*]\s|\s*\d+\.\s|\s*\|)/.test(lines[index])) parts.push(lines[index++]);
    const p = el('p'); inline(p, parts.join('\n')); container.append(p);
  }
}

function scrollToBottom(force = false) {
  const scroller = $('conversation-scroll');
  if (force) state.followTail = true;
  if (state.followTail) requestAnimationFrame(() => { scroller.scrollTop = scroller.scrollHeight; updateScrollButton(); });
  else updateScrollButton();
}
function updateScrollButton() { const scroller = $('conversation-scroll'); $('scroll-bottom').hidden = !state.messages.length || scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 120; }
function syncConversationLayout() { $('workspace').classList.toggle('is-empty', !state.messages.length); updateScrollButton(); }
function resizeComposer() {
  const node = $('question'); node.style.height = 'auto'; node.style.height = Math.min(node.scrollHeight, 200) + 'px';
  $('send').disabled = state.sending || state.uploadBusy || !node.value.trim(); $('send').classList.toggle('busy', state.sending);
  $('send').setAttribute('aria-label', state.sending ? '消息提交中' : '发送研究问题');
  $('character-count').textContent = node.value.length + ' / ' + node.maxLength; $('character-count').hidden = node.value.length < 1300;
  syncConversationLayout();
}
function saveDraft() { try { const key = 'reproproof-draft-' + (state.chatId || chatProjects.newDraftKey()); if ($('question').value) accountSession.setItem(key, $('question').value); else accountSession.removeItem(key); } catch (_) {} }
function restoreDraft() { try { $('question').value = accountSession.getItem('reproproof-draft-' + (state.chatId || chatProjects.newDraftKey())) || ''; } catch (_) { $('question').value = ''; } resizeComposer(); }
function closeSidebar() { const restore = matchMedia('(max-width: 760px)').matches && $('sidebar').contains(document.activeElement); $('sidebar').classList.remove('open'); $('sidebar-overlay').hidden = true; syncSidebar(); if (restore) $('sidebar-toggle').focus(); }
function syncSidebar() {
  const mobile = matchMedia('(max-width: 760px)').matches;
  const expanded = mobile ? $('sidebar').classList.contains('open') : !document.body.classList.contains('sidebar-collapsed');
  $('sidebar').inert = !expanded || !$('drawer').hidden; $('sidebar-toggle').setAttribute('aria-expanded', String(expanded));
  $('sidebar-toggle').setAttribute('aria-label', expanded ? '收起研究记录' : '展开研究记录');
}
function toggleSidebar() {
  if (matchMedia('(max-width: 760px)').matches) { const open = $('sidebar').classList.toggle('open'); $('sidebar-overlay').hidden = !open; syncSidebar(); if (open) $('sidebar-close').focus(); }
  else { document.body.classList.toggle('sidebar-collapsed'); try { accountLocal.setItem('reproproof-sidebar-collapsed', String(document.body.classList.contains('sidebar-collapsed'))); } catch (_) {} syncSidebar(); }
}
let popoverTrigger = null;
function closePopovers(restoreFocus = false) {
  document.querySelectorAll('.popover').forEach(node => { node.hidden = true; });
  document.querySelectorAll('[aria-haspopup="menu"]').forEach(node => node.setAttribute('aria-expanded', 'false'));
  if (restoreFocus) popoverTrigger?.focus(); popoverTrigger = null;
}
function togglePopover(id, trigger) {
  const opening = $(id).hidden; closePopovers(); if (!opening) return;
  $(id).hidden = false; trigger.setAttribute('aria-expanded', 'true'); popoverTrigger = trigger;
  const rect = trigger.getBoundingClientRect(); const menu = $(id);
  menu.style.left = Math.max(8, Math.min(rect.left, innerWidth - menu.offsetWidth - 8)) + 'px';
  if (id === 'model-menu') { menu.style.top = rect.bottom + 8 + 'px'; menu.style.bottom = 'auto'; }
  else { menu.style.bottom = innerHeight - rect.top + 8 + 'px'; menu.style.top = 'auto'; }
  menu.querySelector('[role^="menuitem"]')?.focus();
}
function syncNetwork() { $('network-toggle').setAttribute('aria-pressed', String($('network').checked)); $('network-toggle').title = $('network').checked ? '联网检索已开启，点击关闭' : '联网检索已关闭，点击开启'; }
async function copyText(text, button, label = '复制') {
  try { await navigator.clipboard.writeText(text); if (button) { button.replaceChildren(icon('check'), document.createTextNode('已复制')); clearTimeout(button.copyTimer); button.copyTimer = setTimeout(() => button.replaceChildren(icon('copy'), document.createTextNode(label)), 2000); } toast('已复制到剪贴板'); }
  catch (_) { toast('无法访问剪贴板，请选择文本复制。', true); }
}
function openDrawer(panel = 'settings') {
  const alreadyOpen = !$('drawer').hidden; if (!alreadyOpen) state.drawerFocus = popoverTrigger || document.activeElement;
  closePopovers();
  $('drawer').hidden = false; $('drawer-overlay').hidden = false;
  switchPanel(panel); $('drawer-close').focus(); closeSidebar(); $('workspace').inert = true; $('sidebar').inert = true;
}
function switchPanel(panel) {
  const names = { settings: '研究设置', materials: '研究资料', mcp: '工具与连接', library: '文献库', evidence: '研究证据', ideas: 'Idea 库与论文写作', 'scientific-tools': '绘图与科研工具' };
  $('drawer-title').textContent = names[panel] || '研究工作区';
  document.querySelectorAll('[data-drawer-panel]').forEach(node => { node.hidden = node.dataset.drawerPanel !== panel; });
  document.querySelectorAll('[data-panel]').forEach(node => { node.classList.toggle('active', node.dataset.panel === panel); node.setAttribute('aria-pressed', String(node.dataset.panel === panel)); });
  $('drawer-body')?.scrollTo(0, 0);
  if (panel === 'mcp') loadMCP().catch(error => toast(error.message, true));
  if (panel === 'evidence') renderEvidence();
  if (panel === 'library') loadLibrary().catch(error => toast(error.message, true));
  if (panel === 'ideas' || panel === 'materials') loadIdeas().catch(error => toast(error.message, true));
  if (panel === 'materials') loadManuscripts().catch(error => toast(error.message, true));
  if (panel === 'scientific-tools') loadScientificTools().catch(error => toast(error.message, true));
}
function closeDrawer() { if ($('drawer').hidden) return; $('drawer').hidden = true; $('drawer-overlay').hidden = true; $('workspace').inert = false; syncSidebar(); if (state.drawerFocus && document.contains(state.drawerFocus) && !state.drawerFocus.closest('[inert]')) state.drawerFocus.focus(); else $('question').focus(); }

function renderHistory() {
  $('chat-list').replaceChildren(...state.chats.map(chat=>chatProjects.row(chat,true)));
  $('history-empty').hidden=state.chats.length>0;
  libraryFolders.updateChatCounts();chatProjects.render();
}
let historySequence=0;
async function loadHistory() {
  const sequence=++historySequence,data=await api('/api/chats');
  if(sequence!==historySequence)return;
  state.chats=data.chats||[];renderHistory();
}
function createChatForView(title, projectId=chatProjects.id) {
  return api('/api/chats',{title, project_id:projectId});
}
function renderUploads() {
  const box=$('chat-uploads'); box.replaceChildren();
  for(const file of state.uploads){
    const label=el('label','file-choice'); const input=el('input');
    input.type='checkbox'; input.checked=state.selectedUploads.has(file.id);
    input.onchange=()=>{if(input.checked)state.selectedUploads.add(file.id);else state.selectedUploads.delete(file.id);updateSelections();};
    label.append(input,el('span','',file.name)); box.append(label);
  }
}
async function encodedAttachment(file) {
  if (!file.size || file.size > 12 * 1024 * 1024) throw new Error('每份附件限 12 MiB，且不能为空。');
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error('读取附件失败。'));
    reader.onload = () => resolve(String(reader.result).split(',')[1]);
    reader.readAsDataURL(file);
  });
}
async function uploadFiles(providedFiles) {
  const input=$('file-upload'), files=Array.from(providedFiles || input.files || []); input.value='';
  if(!files.length)return;
  if (state.uploadBusy || state.busy) throw new Error('请等待当前任务完成后再添加附件。');
  for (const file of files) { if (file.size > 12*1024*1024) throw new Error('“' + file.name + '”超过 12 MiB，请选择更小的文件。'); if (!/\.(pdf|csv|md|txt)$/i.test(file.name)) throw new Error('支持 PDF、CSV、Markdown 和 TXT 文件。'); }
  state.uploadBusy = true; resizeComposer(); $('composer-state').textContent = '正在添加 ' + files.length + ' 份附件…';
  const sequence = state.chatSeq;
  let chatId = state.chatId;
  try {
  if(!chatId){let chat=await createChatForView('新研究'); if (sequence !== state.chatSeq) return; chatId=chat.id; saveDraft(); state.chatId=chatId; saveDraft(); try{accountSession.removeItem('reproproof-draft-'+chatProjects.newDraftKey());accountLocal.setItem('reproproof-current-chat',chatId);}catch(_){} await loadHistory();}
  for(const file of files){
    const encoded=await encodedAttachment(file);
    const record=await api('/api/uploads',{chat_id:chatId,name:file.name,content:encoded});
    if(state.chatId===chatId && sequence===state.chatSeq){state.uploads.push(record);state.selectedUploads.add(record.id);renderUploads();updateSelections();}
  }
  if (sequence === state.chatSeq) { toast('已添加 ' + files.length + ' 份附件'); $('composer-state').textContent = '附件已保存在本机，本轮使用本地或离线处理。'; }
  } catch (error) { if(sequence===state.chatSeq)$('composer-state').textContent='附件未全部添加：'+error.message;throw error;
  } finally { state.uploadBusy = false; resizeComposer(); }
}
$('file-upload').onchange=()=>uploadFiles().catch(e=>toast(e.message,true));
async function loadChat(id, navigation=true) {
  saveDraft(); closePopovers(); const sequence = ++state.chatSeq;
  const [chat, attachments] = await Promise.all([api('/api/chats/' + encodeURIComponent(id)),api('/api/uploads?chat_id='+encodeURIComponent(id))]);
  if (sequence !== state.chatSeq) return;
  saveDraft();
  selectFiles('sources', []); selectFiles('cases', []); $('paper-refs').value=''; $('plan-only').checked=false;
  state.uploads=attachments.uploads || [];state.selectedUploads.clear();renderUploads();window.pairedForm.reset();
  state.pollToken++; state.chatId = chat.id; state.messages = turnMessages(chat.messages || [], chat.id); state.busy = false; state.evidence = null;
  chatProjects.setChat(chat.project_id); if(navigation)chatProjects.address('chat',chat.id);
  state.selectedIdeaId = null; state.selectedIdea = null; renderIdeaSelector();
  state.selectedManuscript = null; renderManuscriptSelector(); updateSelections();
  $('chat-title').textContent = chat.title || '研究记录'; closeSidebar(); renderMessages(); renderHistory(); restoreDraft(); $('composer-state').textContent = '根据证据回答，重要结论请核验。';
  try { accountLocal.setItem('reproproof-current-chat', state.chatId); } catch (_) {}
  const pending = [...state.messages].reverse().filter(m => m.role === 'assistant' && m.job_id && !m.result && (!m.content || ['pending', 'running', 'queued'].includes(m.status)));
  for(const task of pending)watchTurn(id,task.job_id);
  showConversationState().catch(()=>{});
  const sourceMessage=/^#message-([0-9a-f]{32})$/.exec(location.hash);
  const origin=sourceMessage && document.getElementById('message-'+sourceMessage[1]);
  if (origin) origin.scrollIntoView({block:'center'}); else scrollToBottom(true);
}
function newChat(projectId=null, navigation=true) {
  saveDraft(); state.chatSeq++; if($('search-dialog').open)$('search-dialog').close(); closePopovers(); closeDrawer();
  state.uploads=[];state.selectedUploads.clear();renderUploads();window.pairedForm.reset();
  state.pollToken++; state.chatId = null; state.messages = []; state.busy = false; state.evidence = null;
  chatProjects.setChat(projectId);
  if(navigation)chatProjects.address(projectId?'draft_project':null,projectId);
  state.selectedIdeaId = null; state.selectedIdea = null; renderIdeaSelector();
  state.selectedManuscript = null; renderManuscriptSelector();
  $('chat-title').textContent = '新的研究'; $('paper-refs').value = ''; selectFiles('sources', []); selectFiles('cases', []); $('plan-only').checked = false; updateSelections(); renderMessages(); renderHistory(); restoreDraft(); closeSidebar(); $('composer-state').textContent = '根据证据回答，重要结论请核验。';
  try { accountLocal.removeItem('reproproof-current-chat'); } catch (_) {}
  $('project-memory-panel').hidden=true;
  if ($('conversation-memory').open) showConversationState().catch(e=>toast(e.message,true));
  $('question').focus();
}

function renderMessage(message) {
  const article = el('article', 'message ' + (message.role === 'user' ? 'user' : 'assistant'));
  article.dataset.messageId = message.id || message.job_id || '';
  if (message.id) article.id='message-'+message.id;
  if (message.role === 'user') { article.append(el('div', 'user-bubble', message.content || '')); return article; }
  const heading = el('div', 'assistant-heading');
  const avatar = el('span', 'assistant-avatar'); avatar.setAttribute('aria-hidden', 'true');
  heading.append(avatar, el('span', '', 'ReproProof')); article.append(heading);
  const content = el('div', 'assistant-content'); article.append(content);
  if (message.streaming) {
    content.classList.add('live-reply');
    content.textContent = message.content || '正在回复…';
  } else if (message.content) renderMarkdown(content, message.content);
  else content.hidden = true;
  if (message.content && !message.streaming) addMessageActions(article, message);
  if (message.status === 'failed' || message.status === 'cancelled') article.classList.add('error');
  if (!message.content && message.job_id && !message.result) showProgress(article, { status: 'running', message: '正在恢复研究状态…' });
  return article;
}
function addMessageActions(article, message) {
  article.querySelector('.message-actions')?.remove();
  const row = el('div', 'message-actions');
  const copy = el('button'); copy.type = 'button'; copy.append(icon('copy'), el('span', '', '复制')); copy.onclick = () => copyText(message.content || message.result?.answer || '', copy);
  const evidence = el('button'); evidence.type = 'button'; evidence.append(icon('book'), el('span', '', '查看证据')); evidence.onclick = () => { state.evidence = message; openDrawer('evidence'); };
  row.append(copy); if (message.result || message.artifacts?.length || message.report_url) row.append(evidence);
  if (message.connectionLost && message.job_id) { const reconnect = el('button', '', '重新连接任务'); reconnect.type = 'button'; reconnect.onclick=()=>{message.connectionLost=false;message.content='';const updated=renderMessage(message);article.replaceWith(updated);state.busy=true;resizeComposer();pollJob(message.job_id,message,updated,++state.pollToken);};row.append(reconnect); }
  if (message.status === 'failed') { const restore = el('button', '', '取回问题'); restore.type = 'button'; restore.onclick = () => { const index = state.messages.indexOf(message); const previous = state.messages.slice(0,index).reverse().find(item=>item.role==='user'); if (previous) { if ($('question').value.trim()) { toast('输入框中已有草稿，请先保存或发送。'); return; } $('question').value = previous.content; saveDraft(); resizeComposer(); $('question').focus(); } }; row.append(restore); }
  const href = safeLink(message.report_url);
  if (href) { const report = el('a'); report.href = href; report.target = '_blank'; report.rel = 'noopener'; report.append(icon('external'), el('span', '', '完整报告')); row.append(report); }
  const plan = (message.artifacts || []).find(item => typeof item.name === 'string' && item.name.split('/').pop() === 'plan.html');
  const planHref = safeLink(plan?.url);
  if (planHref) { const anchor = el('a'); anchor.href = planHref; anchor.target = '_blank'; anchor.rel = 'noopener'; anchor.append(icon('book'), el('span', '', '排版复现方案')); row.append(anchor); }
  const formattedReport = (message.artifacts || []).find(item => typeof item.name === 'string' && item.name.split('/').pop() === 'report.html');
  const formattedHref = safeLink(formattedReport?.url);
  if (formattedHref) { const anchor = el('a'); anchor.href = formattedHref; anchor.target = '_blank'; anchor.rel = 'noopener'; anchor.append(icon('external'), el('span', '', '排版复现报告')); row.append(anchor); }
  for (const [extension, label] of [['.tex', 'LaTeX 源码'], ['.docx', 'Word 文稿'], ['.vsdx', 'Visio 图稿'], ['.pptx','可编辑 PPT 图稿'], ['figure.svg','SVG 图稿'], ['figure.png','图稿预览'], ['figure.pdf','图稿 PDF'], ['figure-source.zip','绘图复现包'], ['manuscript-bundle.zip','模板源码包']]) {
    const artifact = (message.artifacts || []).find(item => typeof item.name === 'string' && item.name.toLowerCase().endsWith(extension));
    const outputHref = safeLink(artifact?.url);
    if (outputHref) { const anchor = el('a'); anchor.href = outputHref; anchor.target = '_blank'; anchor.rel = 'noopener'; anchor.append(icon('external'), el('span', '', label)); row.append(anchor); }
  }
  const manuscriptPdf = (message.artifacts || []).find(item => item.name?.split('/').pop() === 'manuscript.pdf' && !/(?:review|preview)\//.test(item.name));
  if (safeLink(manuscriptPdf?.url)) { const anchor = el('a'); anchor.href = safeLink(manuscriptPdf.url); anchor.target = '_blank'; anchor.rel = 'noopener'; anchor.append(icon('external'), el('span', '', 'PDF 文稿')); row.append(anchor); }
  if (message.result?.manuscript_run) {
    const format = el('button', '', '调整排版'); format.type = 'button'; format.disabled = state.busy;
    format.onclick = async () => { try { await loadManuscripts(); const target = state.manuscripts.find(item => item.id === message.result.manuscript_run); if (!target) throw new Error('文稿源文件暂不可用，请刷新资料列表。'); selectManuscript(target); $('question').value = '请把这篇文稿重新排版：标题纯黑，中文宋体、英文 Times New Roman；表格白底三线表，文字水平和垂直居中。请检查并修正排版问题。'; resizeComposer(); $('question').focus(); } catch (error) { toast(error.message, true); } };
    row.append(format);
  }
  const reproduction = message.result?.reproduction;
  if (reproduction?.status === 'plan_only' && reproduction.plan?.status === 'ready' && typeof reproduction.study_dir === 'string') {
    const execute = el('button'); execute.type = 'button'; execute.append(icon('flask'), el('span', '', '执行此方案'));
    execute.onclick = () => continueReproduction(reproduction.study_dir, execute);
    row.append(execute);
  }
  article.append(row);
}
function renderMessages() {
  $('messages').replaceChildren(); $('welcome').hidden = state.messages.length > 0;
  for (const message of state.messages) { $('messages').append(renderMessage(message)); if (message.role === 'assistant' && (message.result || message.artifacts)) state.evidence = message; }
  renderEvidence(); syncConversationLayout();
}
Object.assign(stageNames, { paper_reproduction:'推进论文复现', reproduce_paper:'推进论文复现', organize_library:'整理文献与导出', acquire_explicit:'获取指定论文', repro_acquire:'获取论文与冻结来源', repro_make_plan:'提取条件与制定方案', repro_check_environment:'检查环境与冻结方案', repro_execute:'运行基线、方法与消融', repro_verify:'独立重算与核验', repro_report:'生成复现报告' });
Object.assign(stageNames,{paper_writing:'生成论文文稿',write_manuscript:'生成论文文稿',writing_idea:'冻结idea版本',writing_evidence:'核查文献与实验依据',writing_draft:'撰写并检查主张',writing_figures:'生成数据图与流程图',writing_export:'导出论文格式',writing_render:'渲染与检查排版'});
Object.assign(stageNames,{format_manuscript:'调整论文排版',formatting_load_source:'读取原稿',formatting_load_skill:'加载排版技能',formatting_plan:'制定排版计划',formatting_export:'执行文稿导出',formatting_render:'生成页面预览',formatting_check:'机器检查',formatting_verify:'机器检查',formatting_repair:'修正检查发现的问题',formatting_report:'生成排版结果',formatting_complete:'完成排版流程'});
Object.assign(stageNames,{writing_autonomous_formatting:'进入自主排版检查',formatting_plan_formatting:'制定排版计划',formatting_font_preflight:'检查字体环境',formatting_inspect_source:'检查原稿版式',formatting_redraw_figures:'统一图件文字',formatting_export_manuscript:'执行文稿导出',formatting_render_manuscript:'生成页面预览',formatting_verify_manuscript:'机器检查',formatting_repair_layout:'根据检查结果修正',formatting_failure:'排版流程受阻'});
Object.assign(stageNames,{formatting_choose_tool:'选择排版工具'});
Object.assign(fileLabels,{'formatting-plan.json':'排版计划','skill-snapshot.json':'本次使用的技能','formatting-trace.json':'排版工具轨迹','formatting-result.json':'排版结果','formatting-report.md':'排版报告','layout-checks.json':'机器版式检查','check-result.json':'检查结果','repair-record.json':'修正记录','source-validation.json':'原稿核对记录','source-snapshot.json':'原稿快照'});
function showProgress(article, job) {
  if (!article) return;
  let card = article.querySelector('.progress-card');
  if (!card) { card = el('div', 'progress-card'); const head = el('div', 'progress-head'); head.append(el('span', 'spinner'), el('span', 'progress-title', '正在研究'), el('span', 'progress-time')); card.append(head, el('div', 'progress-detail'), el('div', 'progress-steps')); article.append(card); }
  const event = job.progress || {}; const formattingStage=event.formatting_stage || (event.writing_stage?.startsWith('formatting_') ? event.writing_stage.slice(11) : null);
  const node = formattingStage ? 'formatting_' + formattingStage : (event.writing_stage ? 'writing_' + event.writing_stage : (event.reproduction_stage ? 'repro_' + event.reproduction_stage : (event.node || '')));
  card.querySelector('.progress-title').textContent = stageNames[node] || (job.status === 'queued' ? '研究已排队' : '正在研究');
  card.querySelector('.progress-time').textContent = typeof job.elapsed_seconds === 'number' ? job.elapsed_seconds.toFixed(1) + ' 秒' : '';
  card.querySelector('.progress-detail').textContent = event.reproduction_stage ? ((event.status === 'completed' ? '已完成：' : event.status === 'failed' ? '阶段受阻：' : '正在进行：') + (stageNames[node] || '复现阶段')) : (event.title ? '正在处理：' + event.title : (job.message || '正在读取资料并选择下一步…'));
  const steps = card.querySelector('.progress-steps');
  if (node && ![...steps.children].some(item => item.dataset.node === node)) { const chip = el('span', 'stage-chip', stageNames[node] || node); chip.dataset.node = node; steps.append(chip); }
  [...steps.children].forEach(chip => { chip.className = 'stage-chip ' + (chip.dataset.node === node ? 'current' : 'done'); });
}
async function reportText(job) {
  if (typeof job.result?.answer === 'string' && job.result.answer) return job.result.answer;
  if (typeof job.answer === 'string' && job.answer) return job.answer;
  const href = safeLink(job.report_url);
  if (href?.startsWith('/artifacts/')) {
    const response = await fetch(href);
    if (response.ok) { const source = await response.text(); if ((response.headers.get('content-type') || '').includes('text/html')) { const parsed = new DOMParser().parseFromString(source, 'text/html'); return parsed.querySelector('pre')?.textContent || parsed.body.textContent; } return source; }
  }
  return job.result?.stop_reason || job.message || '已生成研究记录，请在证据侧栏查看产物。';
}
async function pollJob(id, message, article, token) {
  let failures = 0;
  while (token === state.pollToken) {
    try {
      const job = await api('/api/jobs/' + encodeURIComponent(id));
      if (token !== state.pollToken) return;
      failures = 0;
      if (job.status === 'completed' || job.status === 'failed' || job.status === 'cancelled') {
        message.result = job.result; message.artifacts = job.artifacts || []; message.report_url = job.report_url; message.status = job.status;
        message.content = job.status === 'completed' ? await reportText(job) : (job.message || '研究没有完成，请检查服务状态或参数后重试。');
        if (token !== state.pollToken) return;
        state.busy = false;
        if (article?.isConnected) { const updated = renderMessage(message); if (job.status !== 'completed') updated.classList.add('error'); article.replaceWith(updated); }
        state.evidence = message; state.busy = false; resizeComposer(); renderEvidence(); scrollToBottom();
        $('composer-state').textContent = job.status === 'completed' ? '研究记录已保存。你可以继续提出问题。' : '研究未完成，已保留当前记录。';
        if (message.artifacts.some(item => item.name === 'library-result.json')) {
          loadLibrary().catch(error => toast(error.message, true));
        }
        loadHistory().catch(error => toast('研究已保存，但历史列表暂未刷新：' + error.message, true)); return;
      }
      showProgress(article, job); scrollToBottom();
    } catch (error) {
      if (token !== state.pollToken) return;
      failures++;
      if (failures <= 3) { showProgress(article, {status:'running',message:'连接暂时中断，正在重新连接（'+failures+'/3）…'});await new Promise(resolve=>setTimeout(resolve,Math.min(1000*2**failures,5000)));continue; }
      message.connectionLost = true; resizeComposer(); message.content = '暂时无法读取研究进度：' + error.message + '\n任务可能仍在后端运行，可重新连接以继续查看。';
      $('composer-state').textContent='连接中断，请重新连接当前任务，或稍后重新打开研究记录。';
      if (article?.isConnected) { const updated = renderMessage(message); updated.classList.add('error'); article.replaceWith(updated); }
      return;
    }
    await new Promise(resolve => setTimeout(resolve, 700));
  }
}
function paperReferences() { return [...new Set($('paper-refs').value.split(/\r?\n/).map(value => value.trim()).filter(Boolean))]; }
function selectedFiles(kind) { return [...$(kind).querySelectorAll('input:checked')].map(node => node.value); }
async function continueReproduction(studyDir, button) {
  if (state.busy) { toast('本会话还有研究正在运行，请等它完成后再执行方案。'); return; }
  if (!state.chatId) { toast('请先打开对应研究会话。', true); return; }
  const chatId = state.chatId;
  const token = ++state.pollToken;
  state.busy = true; button.disabled = true; resizeComposer();
  $('composer-state').textContent = '正在提交已冻结方案的执行请求…';
  const user = { id: 'local-user-' + Date.now(), role: 'user', content: '按已冻结方案执行复现' };
  const message = { id: 'local-assistant-' + Date.now(), role: 'assistant', content: '', status: 'pending' };
  state.messages.push(user, message); $('welcome').hidden = true; $('messages').append(renderMessage(user));
  const article = renderMessage(message); showProgress(article, { status: 'queued', message: '正在核对已冻结的方案与执行条件…' });
  $('messages').append(article); scrollToBottom(true);
  try {
    const job = await api('/api/reproduction/continue', { study_dir: studyDir, chat_id: chatId });
    message.job_id = job.id; message.status = job.status;
    loadHistory().catch(error => toast('执行已提交，但历史列表暂未刷新：' + error.message, true));
    button.replaceChildren(icon('check'), el('span', '', '已提交执行'));
    if (state.chatId !== chatId || state.pollToken !== token) return;
    pollJob(job.id, message, article, token);
  } catch (error) {
    button.disabled = false;
    if (state.chatId !== chatId || state.pollToken !== token) { toast('方案执行未提交：' + error.message, true); return; }
    state.busy = false; message.status = 'failed'; message.content = '方案执行未提交：' + error.message;
    if (article.isConnected) { const updated = renderMessage(message); updated.classList.add('error'); article.replaceWith(updated); }
    resizeComposer(); $('composer-state').textContent = '执行请求未提交，原方案保持不变。'; toast(error.message, true);
  }
}
// One authenticated POST carries both live preview events and the committed receipt.
async function streamTurn(payload, receive) {
  const response = await fetch('/api/turns', {
    method: 'POST', headers: {'Content-Type':'application/json', Accept:'application/x-ndjson'},
    body: JSON.stringify(payload)
  });
  if (!response.ok || !response.headers.get('Content-Type')?.includes('application/x-ndjson')) {
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || '请求未完成。');
    return result;
  }
  const reader = response.body.getReader(), decoder = new TextDecoder();
  let buffer = '';
  try {
    while (true) {
      const {value, done} = await reader.read();
      buffer += decoder.decode(value, {stream: !done});
      let end;
      while ((end = buffer.indexOf('\n')) >= 0) {
        const line = buffer.slice(0, end);
        buffer = buffer.slice(end + 1);
        if (!line.trim()) continue;
        const event = JSON.parse(line);
        if (event.event === 'done') return event.receipt;
        if (event.event === 'error') throw new Error(event.error);
        receive(event);
      }
      if (done) throw new Error('答复连接已中断，可以重试同一条消息。');
    }
  } finally { reader.releaseLock(); }
}

let activeTurn = null;
function turnMessages(messages, chat) {
  const turn = activeTurn;
  if (!turn || turn.chat !== chat) return messages;
  return messages.filter(m => m !== turn.user && m !== turn.assistant &&
    m.id !== turn.user.id && m.id !== turn.assistant.id).concat(turn.user, turn.assistant);
}

async function sendQuestion(event) {
  event.preventDefault(); const question = $('question').value.trim(); if (!question || state.sending || state.uploadBusy) return;
  let pairedSpec;
  try { pairedSpec = window.pairedForm.read(); } catch (error) { toast(error.message,true); return; }
  const payload = { question, chat_id: state.chatId, sources: selectedFiles('sources'), cases: selectedFiles('cases'), max_actions: Number($('actions').value), max_experiments: Number($('experiments').value), mode: 'agent', provider: $('provider').value, intent_provider: $('intent-provider').value, network: $('network').checked, embedding: $('embedding').value, paper_limit: Number($('papers').value), mcp_servers: [...state.selectedServers], paper_refs: paperReferences(), collection: $('collection').value.trim() || '默认文库', reproduction_execute: !$('plan-only').checked, upload_ids: [...state.selectedUploads], source_scope: $('source-scope').value };
  const folderId = libraryFolders.targetFor(payload.collection);
  if (folderId) payload.folder_id = folderId;
  if (pairedSpec) payload.paired_spec = pairedSpec;
  if (state.selectedIdeaId) payload.idea_id = state.selectedIdeaId;
  Object.assign(payload,templateSelection('paper'));
  if (state.selectedManuscript) payload.manuscript_run = state.selectedManuscript.id;
  const sequence = state.chatSeq;
  const id = crypto.randomUUID().replaceAll('-', '');
  const turn = {chat:payload.chat_id, user:{id:'local-user-'+id, role:'user', content:question},
    assistant:{id:'local-assistant-'+id, role:'assistant', content:'', streaming:true}};
  // Restore/replace a transient pair when the same failed submission is retried.
  if (state.messages.at(-1)?.retryQuestion === question) state.messages.splice(-2);
  activeTurn = turn;
  state.sending = true;
  state.messages.push(turn.user, turn.assistant);
  $('question').value = '';
  saveDraft(); resizeComposer(); renderMessages(); scrollToBottom(true);
  $('composer-state').textContent = '正在发送…';
  const selectedTable = $('conversation-table').value, review = $('conversation-review').checked;
  const visible = () => state.chatId === turn.chat && (turn.chat !== null || sequence === state.chatSeq);
  try {
    if (!payload.chat_id) {
      const chat = await createChatForView(question.slice(0,35));
      turn.chat = payload.chat_id = chat.id;
      if (sequence === state.chatSeq) {
        state.chatId = chat.id; chatProjects.address('chat',chat.id,true); $('current-chat-menu').hidden=false; $('chat-title').textContent = chat.title;
        accountLocal.setItem('reproproof-current-chat',chat.id);
        accountSession.removeItem('reproproof-draft-'+chatProjects.newDraftKey()); saveDraft();
      }
    }
    const signature=JSON.stringify([payload,selectedTable,review]);
    const key='reproproof-pending-turn-'+turn.chat;
    let saved;
    try { saved=JSON.parse(accountSession.getItem(key)||'null'); } catch {}
    payload.request_id=saved?.key===signature?saved.id:id;
    accountSession.setItem(key,JSON.stringify({key:signature,id:payload.request_id}));
    payload.dataset=selectedTable||null; payload.project_review=review;
    const receipt = await streamTurn(payload, event => {
      if (event.event === 'accepted') {
        turn.user.id=event.user_id; turn.assistant.id=event.assistant_id;
        if (visible()) { state.messages=turnMessages(state.messages,turn.chat); renderMessages(); }
      } else if (event.event === 'delta' || event.event === 'reset') {
        turn.assistant.content = event.event === 'reset' ? '' : turn.assistant.content + event.text;
        if (visible()) {
          const content = $('messages').querySelector('[data-message-id="'+turn.assistant.id+'"] .assistant-content');
          if (content) content.textContent = turn.assistant.content || '正在回复…';
          scrollToBottom();
        }
      }
    });
    accountSession.removeItem(key);
    activeTurn = null;
    Object.assign(turn.assistant, {streaming:false, content:receipt.reply, job_id:receipt.job_id,
      status:receipt.action === 'error' ? 'failed' : 'completed'});
    if (visible()) {
      renderMessages(); scrollToBottom();
      $('composer-state').textContent = receipt.job_id ? '研究已提交，可继续交流。' : '答复已保存。';
      await refreshTurnChat(turn.chat).catch(() => {});
      if (visible() && receipt.job_id) watchTurn(turn.chat,receipt.job_id);
    }
    loadHistory().catch(()=>{});
  } catch (err) {
    Object.assign(turn.assistant, {streaming:false, status:'failed', content:err.message, retryQuestion:question});
    if (visible()) {
      if (!$('question').value) $('question').value = question;
      saveDraft(); renderMessages(); scrollToBottom();
      $('composer-state').textContent='连接未完成，可重试本条消息。';
    }
  } finally {
    activeTurn=null; state.sending=false; resizeComposer();
    if (visible() && !$('question').value) $('question').focus();
  }
}

const watchingTurns=new Set();
let refreshSequence=0;
async function refreshTurnChat(id){
  if (id!==state.chatId) return;
  const sequence=++refreshSequence;
  const c=await api('/api/chats/'+id);
  if(sequence!==refreshSequence || id!==state.chatId)return;
  state.messages=turnMessages(c.messages,id);renderMessages();await showConversationState();scrollToBottom();
}
async function watchTurn(chat,id){
  if(watchingTurns.has(id))return;watchingTurns.add(id);
  try{while(chat===state.chatId){const j=await api('/api/jobs/'+id);if(chat!==state.chatId)break;
    if(!['running','queued'].includes(j.status)){
      await refreshTurnChat(chat);libraryFolders.refresh().catch(()=>{});break;
    }
    const message = state.messages.find(m => m.job_id === id && m.role === 'assistant');
    const article = message && $('messages').querySelector('[data-message-id="'+message.id+'"]');
    if (article) { showProgress(article, j); scrollToBottom(); }
    if (!activeTurn) $('composer-state').textContent='研究进行中，可继续交流。';
    await new Promise(r=>setTimeout(r,900));}}
  catch(e){if(chat===state.chatId)$('composer-state').textContent=e.message}finally{watchingTurns.delete(id);}
}
function renderProjectMemory(chat, memory, update, button) {
  const panel=$('project-memory-panel'), rules=$('project-memory-rules'), notes=$('project-memory-notes');
  const generation=(panel.renderGeneration || 0)+1;
  panel.renderGeneration=generation;
  const scopeKey=memory ? [chat,memory.project,memory.private,memory.revision].join('/') : '';
  if(panel.memoryScope!==scopeKey) {
    panel.memoryScope=scopeKey;
    panel.selectedNote=null;
    $('project-memory-query').value='';
  }
  rules.replaceChildren(); notes.replaceChildren();
  panel.hidden=!memory;
  if (!memory) return;
  const at={project:memory.project,private:memory.private,revision:memory.revision};
  const run=q=>update(q,{memory_at:at});
  function editRule(name, value) {
    const title=name || prompt('约定名称，例如“主指标”')?.trim();
    if (!title) return;
    const body=prompt('适用于本项目的默认约定',value || '')?.trim();
    if (body) run('/memory set '+title+' = '+body);
  }
  function origin(entry) {
    return button('查看原话',async()=>{
      try {
        await loadChat(entry.chat);
        if (state.chatId===entry.chat) {
          document.querySelector('[data-message-id="'+CSS.escape(entry.source)+'"]')?.scrollIntoView({block:'center'});
        }
      } catch(e) { toast(e.message,true); }
    });
  }
  for(const [name,rule] of Object.entries(memory.rules)) {
    const row=el('p','',name+' · '+rule.text+' ');
    if (rule.source_visible) row.append(origin(rule));
    row.append(button('编辑',()=>editRule(name,rule.text)),button('撤销',()=>run('/memory unset '+name)));
    rules.append(row);
  }
  $('project-memory-add').onclick=()=>editRule();
  const toggle=$('project-memory-auto'); toggle.checked=memory.auto;
  toggle.onchange=()=>run('/memory auto '+(toggle.checked?'on':'off'));
  const endpoint='/api/conversations/'+chat+'/project-memory';
  let searchVersion=0;
  const rows=new Map();
  function renderNotes(index) {
    if (panel.renderGeneration!==generation) return;
    if (!index.some(entry=>entry.id===panel.selectedNote)) panel.selectedNote=null;
    const next=[];
    for (const entry of index) {
      // Keep the same DOM node across a search response so an in-flight read can finish.
      let row=rows.get(entry.id);
      if (!row) {
        row=el('p');
        const detail=el('span');
        const readDetail=async()=>{
          if (panel.selectedNote!==entry.id) {
            for (const sibling of rows.values()) sibling.lastElementChild.replaceChildren();
          }
          panel.selectedNote=entry.id;
          try {
            const response=await api(endpoint+'?ref='+encodeURIComponent(entry.id));
            if(state.chatId!==chat || panel.renderGeneration!==generation ||
               panel.selectedNote!==entry.id || !row.isConnected) return;
            const item=response.detail;
            detail.replaceChildren(el('span','',item.text+' · 条件 v'+item.state_version+' · '+item.created_at+' '),origin(item));
            if(item.type==='research'){
              const a=el('a','','打开研究版本');
              a.href='/deep-research?session='+encodeURIComponent(item.sid)+'&revision='+encodeURIComponent(item.revision)+'&chat='+encodeURIComponent(item.chat);
              detail.append(a);
            }
            detail.append(button('从项目记忆隐藏',()=>run('/memory forget '+entry.id)));
          } catch(e) { if (panel.renderGeneration===generation) toast(e.message,true); }
        };
        row.append(button((entry.type==='research'?'研究回执':'历史决定')+' · '+entry.text,readDetail),detail);
        rows.set(entry.id,row);
        if (panel.selectedNote===entry.id) readDetail();
      }
      next.push(row);
    }
    notes.replaceChildren(...next);
    for (const [id,row] of rows) if (!row.isConnected) rows.delete(id);
  }
  renderNotes(memory.index);
  $('project-memory-find').onclick=async()=>{
    const seq=++searchVersion;
    try {
      const result=await api(endpoint+'?q='+encodeURIComponent($('project-memory-query').value));
      if (state.chatId===chat && seq===searchVersion && result?.project===at.project && result.revision===at.revision)
        renderNotes(result.index);
    } catch(e) {toast(e.message,true);}
  };
}
async function showConversationState(){
  const chat=state.chatId;const data=chat?await api('/api/conversations/'+chat+'/state'):{version:0,items:[],tasks:[]};if(chat!==state.chatId)return;
  const budget = data.budget;
  $('memory-state').textContent = '条件版本 ' + data.version + (budget ? ' · 累计占额 ' + budget.accounted_tokens + ' / ' + budget.token_limit + ' tokens'
    + (budget.unknown_reserved_tokens ? '（含用量未确认 ' + budget.unknown_reserved_tokens + '）' : '')
    + (budget.inflight_tokens ? ' · 在途预留 ' + budget.inflight_tokens : '') : '');
  $('memory-tasks').replaceChildren();
  if(data.events?.length){
    const details=el('details'),heading=el('summary','','运行轨迹与用量');details.append(heading);
    for(const event of data.events){
      const p=event.payload;const info=[event.at,p.role||p.tool||event.kind,p.actual!=null?p.actual+' tokens':null,p.artifact_ref,p.error].filter(Boolean);
      details.append(el('p','',info.join(' · ')));
    }
    $('memory-tasks').append(details);
  }
  async function update(message,extra){
    if (state.chatId !== chat) return;
    try {
      const receipt=await api('/api/turns',{question:message,chat_id:chat,request_id:crypto.randomUUID().replaceAll('-',''),sources:[],cases:[],max_actions:1,max_experiments:0,provider:$('provider').value,mode:'agent',network:false,...extra});
      if (receipt.action === 'error') toast(receipt.reply,true);
      if (state.chatId === chat) await refreshTurnChat(chat);
    } catch(e) { toast(e.message,true); }
  }
  function button(label,fn){const b=el('button','',label);b.type='button';b.onclick=fn;return b}
  renderProjectMemory(chat,data.project_memory,update,button);
  for(const v of data.items.filter(item=>item.kind!=="project_rule")){const p=el('p','',v.body+' ');p.append(button('查看原话',()=>document.querySelector('[data-message-id="'+CSS.escape(v.source)+'"]')?.scrollIntoView({block:'center'})),button('修正',()=>{const q=prompt('更新这项研究条件',v.body);if(q?.trim())update(q.trim(),{edit:[{op:'replace',kind:v.kind,quote:q.trim(),target:v.id}]})}),button('撤销',()=>{const q='撤销条件：'+v.body;update(q,{edit:[{op:'retract',kind:v.kind,quote:q,target:v.id}]})}));$('memory-tasks').append(p)}
  for(const t of data.tasks){const p=el('p','',t.status+' · '+t.progress.slice(0,100)+' ');if(['queued','running','paused','pause_requested'].includes(t.status)){const paused=t.status.startsWith('pause');p.append(button(paused?'继续':'暂停',()=>update(paused?'继续研究':'暂停研究',{target:t.id,command:paused?'resume':'pause'})),button('取消',()=>update('取消研究',{target:t.id,command:'cancel'})))}if(t.revision){const a=el('a','','打开研究版本');a.href='/deep-research?session='+t.sid+'&revision='+t.revision+'&chat='+chat;p.append(a)}$('memory-tasks').append(p)}
}
document.querySelector('a[href="/deep-research"]')?.addEventListener('click',e=>{if(state.chatId){e.preventDefault();location.href='/deep-research?chat='+state.chatId}});
$('conversation-memory').ontoggle=async()=>{if(!$('conversation-memory').open)return;try{await showConversationState();const d=await api('/api/research-capabilities');const select=$('conversation-table'),prior=select.value;select.replaceChildren(new Option('无',''),...Object.entries(d.datasets).map(([id,m])=>new Option(m.name,id)));select.value=prior}catch(e){toast(e.message,true)}};
$('conversation-find').onclick=async()=>{const chat=state.chatId;if(!chat)return;const q=$('conversation-query').value;try{const v=await api('/api/conversations/'+chat+'/recall?'+(/^[a-f0-9]{32}$/.test(q)?'message=':'q=')+encodeURIComponent(q));if(chat!==state.chatId)return;$('memory-matches').replaceChildren(...v.matches.map(x=>el('p','',x.role+' · '+x.text+' · '+x.message_id)))}catch(e){toast(e.message,true)}};
function fillFiles(kind, values) {
  $(kind).replaceChildren();
  values.forEach(item => { const label = el('label', 'file-choice'); const input = el('input'); input.type = 'checkbox'; input.value = item.path; input.onchange = updateSelections;
    const text = el('span'); text.append(el('strong', '', item.path.split('/').pop()), el('small', '', item.path)); label.append(input, text); $(kind).append(label); });
}
function selectFiles(kind, paths) { $(kind).querySelectorAll('input').forEach(node => { node.checked = paths.includes(node.value); }); }
function updateSelections() {
  const container = $('selection-chips'); container.replaceChildren();
  for(const f of state.uploads.filter(file=>state.selectedUploads.has(file.id))){
    const chip=el('span','selection-chip',f.name); const close=el('button');close.type='button';close.setAttribute('aria-label','移除 '+f.name);close.append(icon('close'));close.onclick=()=>{state.selectedUploads.delete(f.id);renderUploads();updateSelections();};chip.append(close);container.append(chip);
  }
  if (state.selectedManuscript) { const chip = el('span','selection-chip','文稿 · '+state.selectedManuscript.title); const remove = el('button'); remove.type='button'; remove.setAttribute('aria-label','移除待排版文稿'); remove.append(icon('close')); remove.onclick=()=>{state.selectedManuscript=null;renderManuscriptSelector();updateSelections();};chip.append(remove);container.append(chip); }
  if (state.selectedIdeaId) { const chip = el('span', 'selection-chip', 'Idea · ' + (state.selectedIdea?.title || '已选择')); const remove = el('button'); remove.type = 'button'; remove.setAttribute('aria-label', '移除本轮 idea'); remove.append(icon('close')); remove.onclick = () => { state.selectedIdeaId = null; state.selectedIdea = null; renderIdeaSelector(); updateSelections(); }; chip.append(remove); container.append(chip); }
  for (const kind of ['sources', 'cases']) for (const path of selectedFiles(kind)) { const chip = el('span', 'selection-chip'); chip.append(document.createTextNode(path.split('/').pop())); const close = el('button'); close.type = 'button'; close.setAttribute('aria-label', '移除 ' + path); close.append(icon('close')); close.onclick = () => { [...$(kind).querySelectorAll('input')].find(n => n.value === path).checked = false; updateSelections(); }; chip.append(close); container.append(chip); }
  for (const reference of paperReferences()) { const chip = el('span', 'selection-chip'); chip.append(document.createTextNode('论文 · ' + reference)); const remove = el('button'); remove.type = 'button'; remove.setAttribute('aria-label', '移除论文 ' + reference); remove.append(icon('close')); remove.onclick = () => { $('paper-refs').value = paperReferences().filter(value => value !== reference).join('\n'); updateSelections(); }; chip.append(remove); container.append(chip); }
  if ($('plan-only').checked) { const chip = el('span', 'selection-chip', '复现 · 仅制定方案'); const remove = el('button'); remove.type = 'button'; remove.setAttribute('aria-label','移除仅制定方案'); remove.append(icon('close')); remove.onclick=()=>{$('plan-only').checked=false;updateSelections();};chip.append(remove);container.append(chip); }
  for (const server of state.selectedServers) { const chip = el('span', 'selection-chip', '工具 · ' + server); const remove = el('button'); remove.type='button'; remove.setAttribute('aria-label','移除工具 '+server); remove.append(icon('close')); remove.onclick=()=>{state.selectedServers.delete(server);updateSelections();};chip.append(remove);container.append(chip); }
  container.hidden = container.children.length === 0;
  $('selected-tools-count').textContent = state.selectedServers.size; $('selected-tools-count').hidden = !state.selectedServers.size;
}
function renderManuscriptSelector() {
  const select=$('selected-manuscript'); select.replaceChildren();
  const automatic=el('option','','使用本会话最近文稿');automatic.value='';select.append(automatic);
  for (const item of state.manuscripts) { const version=String(item.id).split('/').pop().slice(-8);const stamp=item.updated_at ? ' · '+String(item.updated_at).slice(0,16).replace('T',' ') : '';const option=el('option','',item.title+' · '+(item.private_input?'仅本地':'已允许远程')+' · 记录 '+version+stamp);option.value=item.id;select.append(option); }
  select.value=state.selectedManuscript?.id || '';
  $('manuscript-status').textContent=state.selectedManuscript ? (state.selectedManuscript.private_input?'该文稿仅本地使用；自动模式将走离线排版规划。':'当前文稿允许使用所选远程模型规划排版。') : '未指定时，排版请求只关联本会话最近生成的文稿。';
}
function templateSelection(prefix) {
  return {template_id:$(prefix+'-template').value || null,template_stage:$(prefix+'-template-stage').value,submission_id:$(prefix+'-submission-id').value.trim()};
}
async function loadTemplates() {
  const data=await api('/api/templates');
  for (const prefix of ['paper','idea']) {
    const select=$(prefix+'-template');
    for (const item of data.templates || []) {
      const option=el('option','',item.venue ? item.venue+' · '+item.id+' · '+item.format : item.id+' · 不可用');
      option.value=item.id;option.disabled=item.available===false;select.append(option);
    }
  }
}
async function loadManuscripts() {
  const result=await api('/api/manuscripts');state.manuscripts=result.manuscripts || [];
  if (state.selectedManuscript) state.selectedManuscript=state.manuscripts.find(item=>item.id===state.selectedManuscript.id) || null;
  renderManuscriptSelector();updateSelections();
}
function selectManuscript(item) {
  state.selectedManuscript=item;state.selectedIdeaId=null;state.selectedIdea=null;
  renderIdeaSelector();renderManuscriptSelector();updateSelections();
  toast('已选择待排版文稿；在输入框说明要求后发送。');
}
async function loadCatalog() {
  state.catalog = await api('/api/catalog'); fillFiles('sources', state.catalog.sources || []); fillFiles('cases', state.catalog.cases || []);
  if (state.catalog.local_models_disabled) {
    $('embedding').value = 'lexical';
    $('embedding').querySelector('option[value="fastembed"]').disabled = true;
  }
  $('model-status').textContent = state.catalog.session_model ? '当前模型：' + state.catalog.session_model.id : '模型状态暂不可用';
  $('jev-status').textContent = state.catalog.jev_available ? 'Jev 服务端密钥已配置。' : 'Jev 尚未配置单独的 TypeSafe 密钥。';
  const resources = state.catalog.resource_search || {};
  $('resource-search-status').textContent = '学术来源：' + (resources.academic_providers || []).join('、') + '。' + (resources.web_search_configured ? '网页检索已配置。' : '网页检索服务尚未配置，学术检索仍可使用。') + ' 学校订阅通过浏览器访问，再导入论文。';
  $('deepseek-menu-status').textContent = state.catalog.deepseek_available ? '已配置 · 适合公开资料的研究与推理' : '需要先在服务端配置密钥';
}
function updateModel() { const names = { auto: '自动', deepseek: 'DeepSeek', local: '平台 Qwen', offline: '离线' }; if(window.reproSession?.user?.model) names[window.reproSession.user.model.provider] = window.reproSession.user.model.id; $('provider-display').textContent = names[$('provider').value]; document.querySelectorAll('[data-provider]').forEach(button=>button.setAttribute('aria-checked',String(button.dataset.provider===$('provider').value))); }
function renderEvidence() {
  $('evidence-links').replaceChildren(); $('evidence-summary').replaceChildren();
  const data = state.evidence;
  const files = (data?.artifacts || []).map(item => item.name);
  $('save-search').hidden = !(data?.job_id && files.includes('documents.json') &&
      (files.includes('papers.json') || files.some(name => /^papers\/.+\/metadata\.json$/.test(name))));
  if ($('save-search').dataset.job !== (data?.job_id || '')) {
    $('save-search').dataset.job = data?.job_id || '';
    $('save-search-collection').value = $('collection').value.trim();
    $('save-search-status').textContent = '';
  }
  if (!data) { $('evidence-description').textContent = '研究完成后，报告、来源片段和实验回执会显示在这里。'; return; }
  const result = data.result || {};
  $('evidence-description').textContent = result.stop_reason || '原文、研究动作与实验结果分别保存，便于继续核查。';
  [['流程', result.status], ['科学状态', result.scientific_status || 'pending_verification'], ['文献', result.paper_count], ['证据片段', result.retrieved_chunks]].forEach(([label, value]) => { if (value !== undefined) $('evidence-summary').append(el('span', 'evidence-stat', label + ' · ' + value)); });
  const artifacts = [...(data.artifacts || [])];
  artifacts.sort((a, b) => (a.name === 'research.md' ? -1 : b.name === 'research.md' ? 1 : a.name.localeCompare(b.name)));
  for (const item of artifacts) { const href = safeLink(item.url); if (!href) continue; const basename = item.name.split('/').pop(); const anchor = el('a', 'evidence-link'); anchor.href = href; anchor.target = '_blank'; anchor.rel = 'noopener'; const text = el('span', '', fileLabels[basename] || basename); text.append(el('small', '', item.name)); anchor.append(icon(basename.includes('receipt') ? 'check' : 'book'), text, icon('external')); $('evidence-links').append(anchor); }
  if (!artifacts.length) $('evidence-links').append(el('div', 'empty-panel', '当前没有可查看的证据文件。'));
}

$('save-search').onsubmit = async event => {
  event.preventDefault();
  const form = event.currentTarget, button = form.querySelector('button');
  const job = form.dataset.job;
  button.disabled = true;
  try {
    const result = await api('/api/library/save-research', {chat_id: state.chatId, job_id: job,
      collection: $('save-search-collection').value.trim() || '默认文库',
      folder_id: libraryFolders.targetFor($('save-search-collection').value.trim())});
    if (form.dataset.job === job) $('save-search-status').textContent =
      result.collection + ' · 新增 ' + result.added + '，更新 ' + result.updated + '，已收录 ' + result.unchanged + '。';
    await loadLibrary();
  } catch (error) { if (form.dataset.job === job) $('save-search-status').textContent = error.message; }
  finally { button.disabled = false; }
};

const evidenceLevels = { fulltext: '全文', abstract: '摘要', metadata: '题录' };
const readingLevels = { unread: '未读', reading: '阅读中', reviewed: '已读' };
const acquisitionLevels = { fulltext_acquired: '已验证正文', abstract_only: '当前仅有摘要', metadata_only: '当前仅有题录', access_failed: '全文获取暂未成功' };
async function loadLibrary() {
  const sequence = ++state.librarySeq;
  const query = new URLSearchParams(libraryFolders.filter());
  if ($('library-query').value.trim()) query.set('q', $('library-query').value.trim());
  $('library-status').textContent = '正在读取文献库…';
  try {
    const data = await api('/api/library?' + query.toString());
    if (sequence !== state.librarySeq) return;
    state.libraryPapers = data.papers || [];
    libraryFolders.catalog(data);
    renderLibrary();
  } catch (error) {
    if (sequence !== state.librarySeq) return;
    if (query.has('folder_id') && error.message.includes('不存在')) {
      await libraryFolders.refresh();
      if (!libraryFolders.scope) return loadLibrary();
    }
    $('library-status').textContent = '文献库暂未读取：' + error.message;
    throw error;
  }
}
function libraryField(labelText, control) {
  const wrapper = el('label', 'library-edit-field');
  wrapper.append(el('span', '', labelText), control);
  return wrapper;
}
function renderLibrary() {
  const container = $('library-papers'); container.replaceChildren();
  libraryFolders.clearPicked();
  const missing = state.libraryPapers.filter(paper => paper.access_level !== 'fulltext').length;
  const filter = $('library-access').value;
  const papers = state.libraryPapers.filter(paper => filter === 'all' ||
      (filter === 'fulltext' ? paper.access_level === 'fulltext' : paper.access_level !== 'fulltext'));
  $('library-status').textContent = '共 ' + state.libraryPapers.length + ' 篇，待补全文 ' + missing + ' 篇，当前显示 ' + papers.length + ' 篇。';
  if (!papers.length) {
    container.append(el('div', 'empty-panel', '这里还没有匹配的文献。可以先发起文献调研，或在“资料”中提供论文标识并要求整理。'));
    return;
  }
  for (const paper of papers) {
    const card = el('article', 'library-card');
    const heading=el('div','project-paper-heading');
    const title = el('h4', '', paper.title || '未提供题名');
    heading.append(libraryFolders.checkbox(paper),title); card.append(heading);
    const meta = el('div', 'library-meta');
    meta.append(el('span', 'library-level ' + (paper.access_level || 'metadata'), evidenceLevels[paper.access_level] || '级别未知'));
    meta.append(el('span', 'library-reading', readingLevels[paper.reading_status] || '未读'));
    if (paper.year) meta.append(el('span', '', String(paper.year)));
    if (paper.metadata_origin === 'local_document') meta.append(el('span', '', '本地资料'));
    card.append(meta);
    if (Array.isArray(paper.authors) && paper.authors.length) card.append(el('p', 'library-authors', paper.authors.slice(0, 4).join(' · ') + (paper.authors.length > 4 ? ' 等' : '')));
    if (paper.doi || paper.arxiv_id) card.append(el('p', 'library-identifier', paper.doi ? 'DOI ' + paper.doi : 'arXiv ' + paper.arxiv_id));
    const memberships = paper.collections || (paper.collection ? [paper.collection] : []);
    if (memberships.length || (paper.tags || []).length) card.append(el('p', 'library-tags', [...memberships, ...(paper.tags || []).map(tag => '#' + tag)].join(' · ')));
    const actions = el('div', 'library-actions');
    const reproduce = el('button', 'library-reproduce', '复现这篇'); reproduce.type = 'button';
    reproduce.onclick = () => {
      if(chatProjects.page)newChat(chatProjects.id);
      $('paper-refs').value = 'library:' + paper.id;
      if (libraryFolders.current() || paper.collection) $('collection').value = libraryFolders.current()?.path || paper.collection;
      const task = $('plan-only').checked ? '本轮仅制定完整复现方案并列出证据缺口，不执行实验。' : '请先制定完整方案并检查证据与环境，再按可执行的固定流程运行实验并独立核验。';
      $('question').value = '请复现选中的论文《' + String(paper.title || '未提供题名').slice(0, 300) + '》的实验。' + task;
      updateSelections(); resizeComposer(); closeDrawer(); $('question').focus();
      toast('论文已加入本轮资料。请确认问题和执行选项后发送。');
    };
    actions.append(reproduce);
    if (paper.access_level === 'fulltext' && paper.local_text_path) {
      const pdf = /\.pdf$/i.test(paper.raw_path || '') && !!paper.raw_sha256;
      const download = el('a', '', pdf ? '下载 PDF 原文' : '下载全文文本');
      download.href = '/api/library/fulltext/' + encodeURIComponent(paper.id);
      download.download = ''; actions.append(download);
      if (!pdf && paper.public && paper.acquisition?.verified_format === 'html') {
        const source = /^https:\/\/arxiv\.org\/html\/((?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z]{2})?\/\d{7})(?:v\d+)?)$/i.exec(paper.acquired_url || '');
        if (source) {
          const official = el('a', '', '打开 arXiv 官方 PDF');
          official.href = 'https://arxiv.org/pdf/' + source[1];
          official.target = '_blank'; official.rel = 'noopener noreferrer'; actions.append(official);
        }
      }
    }
    const href = safeLink(paper.url);
    if (href) { const source = el('a', '', '原始来源'); source.href = href; source.target = '_blank'; source.rel = 'noopener noreferrer'; source.append(icon('external')); actions.append(source); }
    if (paper.acquisition) {
      card.append(el('p', 'field-help', acquisitionLevels[paper.acquisition.status] || '获取状态待核实'));
      if (paper.acquisition.reason) card.append(el('p', 'field-help', paper.acquisition.reason));
    }
    for (const option of (paper.access_options || []).slice(0, 24)) {
      const accessHref = safeLink(option.url);
      if (!accessHref) continue;
      const link = el('a', '', option.label || '访问资源');
      link.href = accessHref; link.target = '_blank'; link.rel = 'noopener noreferrer';
      link.append(icon('external')); actions.append(link);
    }
    card.append(actions);
    if (paper.access_level !== 'fulltext' && paper.metadata_origin === 'publication_metadata') {
      const picker = el('input'); picker.type = 'file'; picker.accept = 'application/pdf,.pdf'; picker.hidden = true;
      const attach = el('button', 'secondary-button', '补入已取得的 PDF'); attach.type = 'button';
      const feedback = el('p', 'field-help', '从学校或开放仓库取得 PDF 后，在此补入。全文保存在本机。');
      feedback.setAttribute('role', 'status');
      attach.onclick = () => picker.click();
      picker.onchange = async () => {
        const file = picker.files[0]; picker.value = ''; if (!file) return;
        attach.disabled = true; feedback.textContent = '正在核对 PDF 和题录…';
        try {
          await api('/api/library/attach-pdf', {paper_id: paper.id, content: await encodedAttachment(file)});
          await loadLibrary(); toast('全文已归入原文献，标签和笔记已保留。');
        } catch (error) { feedback.textContent = error.message; }
        finally { attach.disabled = false; }
      };
      card.append(attach, picker, feedback);
    }
    const details = el('details', 'library-edit'); details.append(el('summary', '', '阅读标记与研究笔记'));
    const tags = el('input'); tags.type = 'text'; tags.maxLength = 2400; tags.value = (paper.tags || []).join(', '); tags.placeholder = '用逗号分隔，例如：待复现, 对照组';
    const reading = el('select');
    Object.entries(readingLevels).forEach(([value, label]) => { const option = el('option', '', label); option.value = value; reading.append(option); });
    reading.value = paper.reading_status || 'unread';
    const notes = el('textarea'); notes.rows = 4; notes.maxLength = 20000; notes.value = paper.notes || ''; notes.placeholder = '记录你的判断、疑问和下一步；这里的笔记不会冒充论文原文。';
    const collection = el('input'); collection.type = 'text'; collection.maxLength = 120; collection.placeholder = '可选：添加到另一个文库';
    details.append(libraryField('标签', tags), libraryField('阅读状态', reading), libraryField('研究笔记', notes), libraryField('加入文库（保留原归属）', collection));
    const save = el('button', 'secondary-button', '保存整理记录'); save.type = 'button';
    const status = el('p', 'field-help'); status.setAttribute('role', 'status');
    save.onclick = async () => {
      save.disabled = true; status.textContent = '正在保存…';
      const data = { paper_id: paper.id, tags: [...new Set(tags.value.split(/[,，]/).map(value => value.trim()).filter(Boolean))], reading_status: reading.value, notes: notes.value };
      if (collection.value.trim()) data.collection = collection.value.trim();
      try { await api('/api/library/update', data); status.textContent = '已保存。'; toast('文献整理记录已保存。'); await loadLibrary(); }
      catch (error) { status.textContent = '未保存：' + error.message; }
      finally { save.disabled = false; }
    };
    details.append(save, status);
    libraryFolders.memberships(paper,details);
    card.append(details); container.append(card);
  }
}
async function exportLibrary() {
  $('library-export').disabled = true;
  try {
    const data = await api('/api/library/export', libraryFolders.filter());
    const container = $('library-export-links'); container.replaceChildren(); container.hidden = false;
    container.append(el('p', 'field-help', '已导出 ' + (data.count ?? '当前') + ' 条文献。导出范围按文库选择，搜索词不缩小导出范围。'));
    for (const file of data.exports || []) {
      const href = safeLink(file.url); if (!href) continue;
      const link = el('a', 'evidence-link', fileLabels[file.name?.split('/').pop()] || file.name || '导出文件');
      link.href = href; link.target = '_blank'; link.rel = 'noopener'; link.append(icon('external')); container.append(link);
    }
    toast('文献矩阵与引用已导出。');
  } catch (error) { toast(error.message, true); }
  finally { $('library-export').disabled = false; }
}

const ideaStatuses = { idea: '想法', planned: '已规划', tested: '已有试验记录', writing: '撰写中' };
const ideaTextFields = { title: 'idea-title', research_question: 'idea-question', motivation: 'idea-motivation', hypothesis: 'idea-hypothesis', proposed_method: 'idea-method', expected_contribution: 'idea-contribution', limitations: 'idea-limitations' };
Object.assign(stageNames, { paper_writing: '撰写论文', load_idea: '读取 idea 与写作依据', gather_evidence: '核对实验与引用', outline: '组织论文提纲', draft: '撰写有依据的正文', verify_claims: '检查主张与证据', figures: '生成研究图表', export_manuscript: '导出与排版文稿' });
Object.assign(fileLabels, { 'paper.tex': 'LaTeX 论文源码', 'manuscript.tex': 'LaTeX 论文源码', 'paper.docx': 'Word 论文文稿', 'manuscript.docx': 'Word 论文文稿', 'paper.pdf': 'PDF 文稿', 'manuscript.pdf': 'PDF 文稿', 'manuscript.json': '结构化论文内容', 'writing-trace.json': '论文写作轨迹', 'writing-result.json': '文稿导出结果', 'claim-ledger.json': '主张与证据记录', 'diagram.vsdx': '可编辑 Visio 图稿', 'workflow.vsdx': '可编辑 Visio 流程图', 'figure-manifest.json': '图表与数据来源' });

function commaValues(text) { return [...new Set(text.split(/[,，]/).map(value => value.trim()).filter(Boolean))]; }
function renderIdeaSelector() {
  const select = $('selected-idea'); const values = [...state.ideas];
  if (state.selectedIdea && !values.some(idea => idea.id === state.selectedIdeaId)) values.unshift(state.selectedIdea);
  select.replaceChildren(); const empty = el('option', '', '不使用 idea'); empty.value = ''; select.append(empty);
  for (const idea of values) { const option = el('option', '', idea.title || '未命名 idea'); option.value = idea.id; select.append(option); }
  select.value = state.selectedIdeaId || '';
}
function selectIdea(idea, notify = true) {
  state.selectedManuscript=null;renderManuscriptSelector();
  state.selectedIdeaId = idea.id; state.selectedIdea = idea; renderIdeaSelector(); updateSelections();
  if (notify) toast('已选择 idea：' + idea.title);
}
async function loadIdeas() {
  const sequence = ++state.ideasSeq;
  $('ideas-status').textContent = '正在读取 idea 库…';
  try {
    const data = await api('/api/ideas?q=' + encodeURIComponent($('ideas-query').value.trim()));
    if (sequence !== state.ideasSeq) return;
    state.ideas = data.ideas || [];
    const selected = state.ideas.find(idea => idea.id === state.selectedIdeaId);
    if (selected) state.selectedIdea = selected;
    $('ideas-count').textContent = $('ideas-query').value.trim() ? '·' : String(state.ideas.length);
    $('ideas-status').textContent = '当前显示 ' + state.ideas.length + ' 条 idea。工作状态不是科学核验结论。';
    renderIdeas(); renderIdeaSelector(); updateSelections();
  } catch (error) { if (sequence === state.ideasSeq) $('ideas-status').textContent = 'Idea 库暂未读取：' + error.message; throw error; }
}
function renderIdeas() {
  const container = $('ideas-list'); container.replaceChildren();
  if (!state.ideas.length) { container.append(el('div', 'empty-panel', '还没有匹配的 idea。新建一条想法，保存问题与待检假设，再关联文献和实验记录。')); return; }
  for (const idea of state.ideas) {
    const card = el('article', 'library-card idea-card');
    card.classList.toggle('selected', idea.id === state.selectedIdeaId);
    card.append(el('h4', '', idea.title || '未命名 idea'));
    const meta = el('div', 'library-meta');
    meta.append(el('span', 'library-reading', ideaStatuses[idea.status] || idea.status || '想法'), el('span', 'idea-privacy', idea.allow_remote ? '已允许远程写作' : '仅本地'), el('span', '', '版本 ' + (idea.version || 1)));
    card.append(meta);
    if (idea.research_question) card.append(el('p', 'idea-preview', idea.research_question));
    if ((idea.tags || []).length) card.append(el('p', 'library-tags', idea.tags.map(tag => '#' + tag).join(' · ')));
    const actions = el('div', 'library-actions');
    const choose = el('button', 'library-reproduce', idea.id === state.selectedIdeaId ? '本轮已选择' : '用于本轮'); choose.type = 'button'; choose.onclick = () => { selectIdea(idea); renderIdeas(); };
    const edit = el('button', 'text-button', '编辑与写作'); edit.type = 'button'; edit.onclick = () => openIdeaEditor(idea.id).catch(error => toast(error.message, true));
    actions.append(choose, edit); card.append(actions); container.append(card);
  }
}
function referenceChoices(container, rows, selected, key, labelOf) {
  container.replaceChildren(); const existing = new Set();
  for (const row of rows) {
    const value = row[key]; if (typeof value !== 'string' || !value || existing.has(value)) continue; existing.add(value);
    const label = el('label', 'idea-reference'); const checkbox = el('input'); checkbox.type = 'checkbox'; checkbox.value = value; checkbox.checked = selected.includes(value);
    label.append(checkbox, el('span', '', labelOf(row))); container.append(label);
  }
  for (const value of selected) if (!existing.has(value)) {
    const label = el('label', 'idea-reference unavailable'); const checkbox = el('input'); checkbox.type = 'checkbox'; checkbox.value = value; checkbox.checked = true;
    label.append(checkbox, el('span', '', '已保存的引用（当前列表未找到）：' + value)); container.append(label);
  }
  if (!container.children.length) container.append(el('p', 'field-help', '当前没有可选择的记录。可以先整理文献或完成实验。'));
}
async function loadIdeaReferences(idea = state.editingIdea || {}) {
  const sequence = ++state.ideaReferenceSeq; $('idea-editor').dataset.refsLoading = 'true';
  const citations = idea.citation_ids || [], evidence = idea.evidence_paths || [];
  referenceChoices($('idea-citations'), state.citationOptions, citations, 'id', p => (p.title || p.id) + ' · ' + (evidenceLevels[p.access_level] || '级别未知'));
  referenceChoices($('idea-evidence'), state.evidenceOptions, evidence, 'path', run => (run.title || '实验记录') + ' · ' + (run.status || '状态待核对'));
  const results = await Promise.allSettled([api('/api/library'), api('/api/evidence-runs')]);
  if (sequence !== state.ideaReferenceSeq) return;
  if (results[0].status === 'fulfilled') state.citationOptions = results[0].value.papers || [];
  if (results[1].status === 'fulfilled') state.evidenceOptions = results[1].value.runs || [];
  referenceChoices($('idea-citations'), state.citationOptions, citations, 'id', p => (p.title || p.id) + ' · ' + (evidenceLevels[p.access_level] || '级别未知'));
  referenceChoices($('idea-evidence'), state.evidenceOptions, evidence, 'path', run => (run.title || '实验记录') + ' · ' + (run.status || '状态待核对'));
  $('idea-editor').dataset.refsLoading = 'false';
  const failures = results.filter(result => result.status === 'rejected');
  if (failures.length) $('idea-save-status').textContent = '部分可选依据未加载，已保留原选项：' + failures.map(result => result.reason.message).join('；');
}
async function openIdeaEditor(id = null) {
  const idea = id ? await api('/api/ideas/' + encodeURIComponent(id)) : { title: '', language: 'zh', status: 'idea', allow_remote: false, tags: [], authors: [], citation_ids: [], evidence_paths: [] };
  state.editingIdea = idea;
  $('idea-formatting-request').value='';
  $('idea-editor').hidden = false; $('idea-editor-title').textContent = id ? '编辑 idea 与写作依据' : '新建 idea';
  for (const [field, elementId] of Object.entries(ideaTextFields)) $(elementId).value = idea[field] || '';
  $('idea-status').value = idea.status || 'idea'; $('idea-language').value = idea.language || 'zh';
  $('idea-tags').value = (idea.tags || []).join(', '); $('idea-authors').value = (idea.authors || []).join(', ');
  $('idea-allow-remote').checked = idea.allow_remote === true;
  $('idea-version').textContent = id ? '版本 ' + idea.version + ' · 每次修改都会保留历史版本。' : '新 idea 默认不允许远程传输。';
  $('idea-save-status').textContent = ''; $('idea-editor').dataset.dirty = 'false';
  await loadIdeaReferences(idea);
  $('idea-title').focus();
}
function ideaFormValue() {
  const result = {};
  for (const [field, elementId] of Object.entries(ideaTextFields)) result[field] = $(elementId).value;
  return { ...result, status: $('idea-status').value, language: $('idea-language').value,
    tags: commaValues($('idea-tags').value), authors: commaValues($('idea-authors').value),
    citation_ids: [...$('idea-citations').querySelectorAll('input:checked')].map(input => input.value),
    evidence_paths: [...$('idea-evidence').querySelectorAll('input:checked')].map(input => input.value),
    allow_remote: $('idea-allow-remote').checked };
}
async function saveIdea(event) {
  event?.preventDefault();
  if ($('idea-editor').dataset.refsLoading === 'true') { toast('正在读取可选依据，请稍候。'); return null; }
  if (!$('idea-title').value.trim()) { $('idea-title').focus(); toast('请先填写 idea 题目。', true); return null; }
  $('idea-save').disabled = true; $('idea-save-status').textContent = '正在保存 idea…';
  const value = ideaFormValue(); const id = state.editingIdea?.id;
  try {
    const saved = await api(id ? '/api/ideas/update' : '/api/ideas/create', id ? { idea_id: id, ...value } : value);
    state.editingIdea = saved; selectIdea(saved, false); $('idea-editor').dataset.dirty = 'false';
    $('idea-editor-title').textContent = '编辑 idea 与写作依据'; $('idea-version').textContent = '版本 ' + saved.version + ' · 历史版本已保留。';
    $('idea-save-status').textContent = '已保存。' + (saved.allow_remote ? '已允许当前 idea 的远程写作。' : '当前 idea 仅在本地使用。');
    loadIdeas().catch(error => toast('Idea 已保存，列表暂未刷新：' + error.message, true));
    return saved;
  } catch (error) { $('idea-save-status').textContent = '未保存：' + error.message; toast(error.message, true); return null; }
  finally { $('idea-save').disabled = false; }
}
async function startWritingIdea() {
  if (state.busy) { toast('本会话仍在研究，请等它完成后再写作。'); return; }
  if (state.writingSubmitting) return;
  state.writingSubmitting = true; $('idea-write').disabled = true;
  try {
  let idea = state.editingIdea;
  if (!idea?.id || $('idea-editor').dataset.dirty === 'true') { idea = await saveIdea(); if (!idea) return; }
  try { idea = await api('/api/ideas/' + encodeURIComponent(idea.id)); }
  catch (error) { toast('无法读取已保存的 idea：' + error.message, true); return; }
  let provider = $('provider').value;
  if (!idea.allow_remote && provider === 'deepseek') { $('idea-save-status').textContent = '此 idea 尚未允许远程传输。请在研究设置选择本地/离线，或明确授权并保存。'; toast('此 idea 未启用远程写作。', true); return; }
  if (!idea.allow_remote && provider === 'auto') { provider = 'offline'; toast('此 idea 未启用远程授权，本次使用离线写作。'); }
  selectIdea(idea, false); state.busy = true; $('idea-write').disabled = true; resizeComposer();
  const token = ++state.pollToken; let chatId = state.chatId;
  try {
    if (!chatId) {
      const chat = await createChatForView(('撰写 ' + idea.title).slice(0, 100));
      if (state.pollToken !== token) return;
      state.chatId = chatId = chat.id; $('chat-title').textContent = chat.title;
      try { accountLocal.setItem('reproproof-current-chat', chatId); } catch (_) {}
    }
    const user = { id: 'local-user-' + Date.now(), role: 'user', content: '基于 idea「' + idea.title + '」生成论文草稿'+($('idea-template').value ? '，使用 '+$('idea-template').value+' 模板。' : '（通用 LaTeX 与 Word）。') };
    const message = { id: 'local-assistant-' + Date.now(), role: 'assistant', content: '', status: 'pending' };
    state.messages.push(user, message); $('welcome').hidden = true; $('messages').append(renderMessage(user));
    const article = renderMessage(message); showProgress(article, { status: 'queued', message: '正在冻结 idea 并核对所选文献与实验依据…' }); $('messages').append(article); closeDrawer(); scrollToBottom(true);
    try {
      const job = await api('/api/writing/jobs', { idea_id: idea.id, provider, formats: ['latex', 'docx'], diagram_engine: $('idea-diagram-engine').value, chat_id: chatId, request:$('idea-formatting-request').value.trim(), ...templateSelection('idea') });
      message.job_id = job.id; message.status = job.status;
      loadHistory().catch(error => toast('写作已提交，历史列表暂未刷新：' + error.message, true));
      if (state.chatId !== chatId || state.pollToken !== token) return;
      pollJob(job.id, message, article, token);
    } catch (error) {
      if (state.chatId === chatId && state.pollToken === token) { state.busy = false; message.status = 'failed'; message.content = '写作未提交：' + error.message; article.replaceWith(renderMessage(message)); resizeComposer(); }
      toast(error.message, true);
    }
  } catch (error) { if (state.pollToken === token) { state.busy = false; resizeComposer(); } toast(error.message, true); }
  finally { $('idea-write').disabled = false; }
  } finally { state.writingSubmitting = false; $('idea-write').disabled = false; }
}
async function loadScientificTools() {
  $('scientific-tools-status').textContent = '正在检查已登记的科研能力…';
  try {
    const result = await api('/api/tools'); const container = $('scientific-tools-list'); container.replaceChildren();
    for (const tool of result.tools || []) {
      const card = el('article', 'library-card'); card.append(el('h4', '', tool.name || '未命名工具'));
      const meta = el('div', 'library-meta'); meta.append(el('span', tool.available ? 'library-level fulltext' : 'library-level metadata', tool.available ? '当前可用' : '尚未就绪'));
      if (tool.kind) meta.append(el('span', '', ({open_source_library:'开源库',desktop_application:'桌面应用',compiler:'编译器',scientific_tool:'科研工具',local_tool:'本地工具'})[tool.kind] || '已登记能力')); card.append(meta);
      card.append(el('p', 'idea-preview', tool.description || '暂无说明。'));
      if (tool.reason) card.append(el('p', 'field-help', tool.reason));
      const url = safeLink(tool.homepage || tool.source_url || tool.source);
      if (url) { const a = el('a', 'tool-source-link', '项目或接口说明'); a.href = url; a.target = '_blank'; a.rel = 'noopener noreferrer'; card.append(a); }
      container.append(card);
    }
    $('scientific-tools-status').textContent = '工具由后端登记；可用状态不等于本轮已调用。';
    if (!container.children.length) container.append(el('div', 'empty-panel', '没有返回工具能力，请检查后端配置。'));
  } catch (error) { $('scientific-tools-status').textContent = '工具状态未读取：' + error.message; throw error; }
}

async function loadMCP() {
  const data = await api('/api/mcp'); state.servers = data.servers || [];
  const existing = new Set(state.servers.filter(server => server.enabled !== false).map(server => server.name));
  state.selectedServers.forEach(name => { if (!existing.has(name)) state.selectedServers.delete(name); });
  $('connection-count').textContent = existing.size;
  if (data.config && !$('mcp-config').matches(':focus') && !$('mcp-config').dataset.dirty) $('mcp-config').value = JSON.stringify(data.config, null, 2);
  $('mcp-servers').replaceChildren();
  if (!state.servers.length) $('mcp-servers').append(el('div', 'empty-panel', '还没有连接工具。可以先启用本地示例，体验工具发现与调用。'));
  for (const server of state.servers) {
    const card = el('div', 'server-card'); const head = el('div', 'server-heading'); head.append(icon('tool'), el('strong', '', server.name), el('span', '', server.transport || 'MCP')); card.append(head);
    const automatic = server.auto_tools || []; const allowed = server.allowed_tools || [];
    card.append(el('p', '', server.enabled === false ? '此服务器已停用。' : '允许工具 ' + allowed.length + ' 个 · 可自动使用 ' + automatic.length + ' 个'));
    const actions = el('div', 'server-actions'); const label = el('label'); const input = el('input'); input.type = 'checkbox'; input.checked = state.selectedServers.has(server.name); input.disabled = server.enabled === false || !automatic.length; input.setAttribute('aria-label', '允许本次研究使用 ' + server.name + ' 的自动工具'); input.onchange = () => { input.checked ? state.selectedServers.add(server.name) : state.selectedServers.delete(server.name); updateSelections(); }; label.append(input, document.createTextNode('用于本次研究')); const inspect = el('button', '', '查看能力'); inspect.disabled = server.enabled === false; inspect.onclick = () => inspectServer(server.name, inspect); actions.append(label, inspect); card.append(actions); $('mcp-servers').append(card);
  }
  updateSelections();
}
async function inspectServer(name, button) {
  button.disabled = true; const section = $('mcp-inspection'); section.hidden = false; section.className = 'inspection'; section.replaceChildren(el('p', 'field-help', '正在连接 ' + name + ' 并发现能力…'));
  try {
    const info = await api('/api/mcp/inspect', { server: name }); section.replaceChildren(el('h3', '', name + ' · 可用能力'));
    for (const tool of info.tools || []) { const row = el('div', 'tool-row'); const title = el('strong', '', tool.name); if (tool.automatic_allowed || tool.automatic) title.append(el('span', 'tool-kind', '可自动')); if (tool.allowed === false) title.append(el('span', 'tool-kind', '未授权')); row.append(title, el('p', '', tool.description || '未提供工具说明。')); const test = el('button', '', tool.allowed === false ? '需先加入允许工具列表' : '查看参数并试运行'); test.disabled = tool.allowed === false; test.onclick = () => prepareTool(name, tool); row.append(test); section.append(row); }
    for (const [type, values] of [['资源', info.resources || []], ['提示模板', info.prompts || []]]) { if (!values.length) continue; section.append(el('h4', '', type + ' · ' + values.length)); values.forEach(value => section.append(el('p', 'field-help', value.name || value.uri || '未命名'))); }
    if (!(info.tools || []).length) section.append(el('p', 'field-help', '该服务器未返回工具，可查看资源或提示模板。'));
  } catch (error) { section.replaceChildren(el('p', 'field-help', '连接未完成：' + error.message)); }
  button.disabled = false;
}
function schemaExample(schema) {
  if (!schema || typeof schema !== 'object') return {};
  if (schema.default !== undefined) return schema.default;
  if (schema.examples?.length) return schema.examples[0];
  if (schema.enum?.length) return schema.enum[0];
  if (schema.type === 'array') return [];
  if (schema.type === 'number' || schema.type === 'integer') return schema.minimum ?? 0;
  if (schema.type === 'boolean') return false;
  if (schema.type === 'string') return '';
  const result = {}; for (const key of schema.required || []) result[key] = schemaExample(schema.properties?.[key]); return result;
}
function prepareTool(server, tool) {
  state.tool = { server, tool: tool.name }; $('mcp-call-panel').hidden = false; $('mcp-call-title').textContent = tool.name;
  $('mcp-call-description').textContent = tool.description || '请核对参数，再显式调用此工具。';
  $('mcp-arguments').value = JSON.stringify(schemaExample(tool.inputSchema), null, 2); $('mcp-call-result').hidden = true; $('mcp-arguments').focus();
}

let searchFocus = null;
let searchSequence=0;
async function renderSearch() {
  const query = $('history-query').value.trim().toLocaleLowerCase();
  const seq=++searchSequence,chat=state.chatId;
  const matches = state.chats.filter(chat => (chat.title || '').toLocaleLowerCase().includes(query));
  let snippets=[];
  if(query && chat){try{snippets=(await api('/api/conversations/'+chat+'/recall?q='+encodeURIComponent(query))).matches}catch{}}
  if(seq!==searchSequence||chat!==state.chatId)return;
  const box = $('search-results'); box.replaceChildren();
  for(const m of snippets){const b=el('button','search-result','本会话 · '+m.text.slice(0,100));b.type='button';b.onclick=()=>{$('search-dialog').close();document.querySelector('[data-message-id="'+CSS.escape(m.message_id)+'"]')?.scrollIntoView({block:'center'})};box.append(b)}
  if (!matches.length&&!snippets.length) { box.append(el('div','search-empty',query ? '没有找到相关研究，试试其他关键词。' : '还没有研究记录，从一个新问题开始吧。')); return; }
  for (const [index,chat] of matches.entries()) {
    const button = el('button','search-result' + (index===0 ? ' selected' : '')); button.type='button';
    button.append(icon('chat'),el('span','',chat.title || '未命名研究')); button.title=chat.title || '未命名研究';
    const date = new Date(chat.updated_at); if (!Number.isNaN(date.valueOf())) button.append(el('small','',new Intl.DateTimeFormat('zh-CN',{month:'short',day:'numeric'}).format(date)));
    button.onclick=()=>{ $('search-dialog').close(); loadChat(chat.id).catch(error=>toast(error.message,true)); };
    box.append(button);
  }
}
function openSearch() {
  closeDrawer(); closePopovers(); searchFocus=document.activeElement; closeSidebar();
  $('history-query').value=''; renderSearch(); if (!$('search-dialog').open) $('search-dialog').showModal(); $('history-query').focus();
  loadHistory().then(()=>{if($('search-dialog').open)renderSearch();}).catch(error=>toast(error.message,true));
}
$('search-chats').onclick = openSearch;
$('search-close').onclick = ()=>$('search-dialog').close();
$('history-query').oninput = renderSearch;
$('search-dialog').addEventListener('close',()=>{if(searchFocus && document.contains(searchFocus) && !searchFocus.closest('[inert]'))searchFocus.focus();else $('question').focus();});
$('search-dialog').addEventListener('click',event=>{const rect=$('search-dialog').getBoundingClientRect();if(event.target===$('search-dialog') && (event.clientX<rect.left || event.clientX>rect.right || event.clientY<rect.top || event.clientY>rect.bottom))$('search-dialog').close();});
$('search-dialog').addEventListener('keydown',event=>{
  if(event.key==='Escape'){event.preventDefault();event.stopPropagation();$('search-dialog').close();return;}
  const buttons=[...$('search-results').querySelectorAll('button')]; if(!buttons.length)return;
  let current=buttons.findIndex(button=>button.classList.contains('selected'));
  if(event.key==='ArrowDown' || event.key==='ArrowUp') { event.preventDefault(); current=(current+(event.key==='ArrowDown'?1:-1)+buttons.length)%buttons.length; buttons.forEach((button,index)=>button.classList.toggle('selected',index===current));buttons[current].focus(); }
  else if(event.key==='Enter' && event.target===$('history-query')) {event.preventDefault();buttons[Math.max(0,current)].click();}
});

$('model-button').onclick=()=>togglePopover('model-menu',$('model-button'));
$('sources-button').onclick=()=>togglePopover('attachment-menu',$('sources-button'));
$('tools-button').onclick=()=>togglePopover('tools-menu',$('tools-button'));
document.querySelectorAll('[data-provider]').forEach(button=>{button.onclick=()=>{$('provider').value=button.dataset.provider;updateModel();closePopovers(true);};});
document.querySelectorAll('[data-open-panel]').forEach(button=>{button.onclick=()=>openDrawer(button.dataset.openPanel);});
$('upload-trigger').onclick=()=>{closePopovers(true);$('file-upload').click();};
$('network-toggle').onclick=()=>{$('network').checked=!$('network').checked;syncNetwork();};
$('network').addEventListener('change',syncNetwork);
document.addEventListener('click',event=>{if(!event.target.closest('.popover,[aria-haspopup="menu"]'))closePopovers();});
document.querySelectorAll('.popover').forEach(menu=>menu.addEventListener('keydown',event=>{
  const items=[...menu.querySelectorAll('[role^="menuitem"]:not(:disabled)')];const current=items.indexOf(document.activeElement);
  if(['ArrowDown','ArrowUp','Home','End'].includes(event.key)){event.preventDefault();let index=event.key==='Home'?0:event.key==='End'?items.length-1:(current+(event.key==='ArrowDown'?1:-1)+items.length)%items.length;items[index]?.focus();}
  if(event.key==='Tab')closePopovers(true);
}));
$('scroll-bottom').onclick=()=>scrollToBottom(true);
$('conversation-scroll').addEventListener('scroll',()=>{const node=$('conversation-scroll');state.followTail=node.scrollHeight-node.scrollTop-node.clientHeight<100;updateScrollButton();closePopovers();},{passive:true});
window.addEventListener('resize',()=>{closePopovers();closeSidebar();resizeComposer();});
// The composer can change width after a sidebar transition or mobile viewport change.
let measuredComposerWidth = 0;
if (typeof ResizeObserver === 'function') new ResizeObserver(([entry])=>{const width=Math.round(entry.contentRect.width);if(width!==measuredComposerWidth){measuredComposerWidth=width;requestAnimationFrame(resizeComposer);}}).observe($('composer'));
let dragDepth=0;
const isFileDrag=event=>Array.from(event.dataTransfer?.types || []).includes('Files');
document.addEventListener('dragenter',event=>{if(!isFileDrag(event))return;event.preventDefault();dragDepth++;if($('drawer').hidden && !$('search-dialog').open)$('drop-overlay').hidden=false;});
document.addEventListener('dragover',event=>{if(isFileDrag(event)){event.preventDefault();event.dataTransfer.dropEffect='copy';}});
document.addEventListener('dragleave',event=>{if(!isFileDrag(event))return;dragDepth=Math.max(0,dragDepth-1);if(!dragDepth)$('drop-overlay').hidden=true;});
document.addEventListener('drop',event=>{if(!isFileDrag(event))return;event.preventDefault();dragDepth=0;$('drop-overlay').hidden=true;if(!$('drawer').hidden || $('search-dialog').open){toast('请关闭弹窗后，将文件拖入对话区。');return;}uploadFiles(event.dataTransfer.files).catch(error=>toast(error.message,true));});
window.addEventListener('blur',()=>{dragDepth=0;$('drop-overlay').hidden=true;});
window.addEventListener('pagehide',saveDraft);

$('composer').addEventListener('submit', sendQuestion);
$('question').addEventListener('input', ()=>{resizeComposer();saveDraft();});
$('question').addEventListener('keydown', event => { if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); $('composer').requestSubmit(); } });
$('new-chat').onclick = () => newChat();
document.querySelector('.brand').addEventListener('click',event=>{if(event.button===0 && !event.ctrlKey && !event.metaKey && !event.shiftKey){event.preventDefault();newChat();}});
$('header-new-chat').onclick = () => newChat(chatProjects.id);
$('sidebar-toggle').onclick = toggleSidebar;
$('sidebar-close').onclick = ()=>{if(matchMedia('(max-width: 760px)').matches)closeSidebar();else toggleSidebar();$('sidebar-toggle').focus();};
$('sidebar-overlay').onclick = closeSidebar;
$('drawer-overlay').onclick = closeDrawer; $('drawer-close').onclick = closeDrawer;
document.querySelectorAll('[data-panel]').forEach(button => { button.onclick = () => switchPanel(button.dataset.panel); });
[['ideas-button', 'ideas'], ['scientific-tools-button', 'scientific-tools'], ['library-button', 'library'], ['settings-button', 'settings'], ['options-button', 'settings'], ['connections-button', 'mcp'], ['evidence-button', 'evidence']].forEach(([id, panel]) => { $(id).onclick = () => openDrawer(panel); });
document.querySelectorAll('[data-starter]').forEach(button => { button.onclick = () => { const sample = starters[button.dataset.starter]; $('question').value = sample.question; selectFiles('sources', sample.sources); selectFiles('cases', sample.cases); $('paper-refs').value = (sample.refs || []).join('\n'); if (sample.collection) $('collection').value = sample.collection; if (sample.planOnly !== undefined) $('plan-only').checked = sample.planOnly; updateSelections(); resizeComposer(); $('question').focus(); }; });
$('provider').onchange = updateModel;
document.querySelectorAll('[data-starter]').forEach(button=>button.addEventListener('click',saveDraft));
$('paper-refs').addEventListener('input', updateSelections);
$('plan-only').addEventListener('change', updateSelections);
$('library-search-form').addEventListener('submit', event => { event.preventDefault(); loadLibrary().catch(error => toast(error.message, true)); });
$('library-discover').onsubmit = async event => {
  event.preventDefault();
  if (state.busy) { toast('请等当前研究结束后再开始检索。'); return; }
  const topic = $('library-topic').value.trim();
  if (!topic) return;
  const collection = $('library-destination').value.trim() || libraryFolders.current()?.path || '默认文库';
  const button = event.currentTarget.querySelector('button');
  button.disabled = true;
  try {
    const job = await api('/api/jobs', {question: '整理文献：' + topic, mode: 'agent', provider: 'offline',
      intent_provider: 'offline', network: true, embedding: 'lexical', source_scope: 'expand',
      sources: [], cases: [], max_actions: 1, max_experiments: 0, paper_limit: 3,
      collection, folder_id:libraryFolders.targetFor(collection), chat_project_id:chatProjects.id});
    closeDrawer(); await loadChat(job.chat_id); await loadHistory();
  } catch (error) { toast(error.message, true); }
  finally { button.disabled = false; }
};
$('library-query').addEventListener('input', () => { clearTimeout(loadLibrary.timer); loadLibrary.timer = setTimeout(() => loadLibrary().catch(error => toast(error.message, true)), 350); });
$('library-collection').onchange = () => {
  libraryFolders.setScope($('library-collection').value);
  loadLibrary().catch(error => toast(error.message,true));
};
$('library-access').onchange = renderLibrary;
$('library-refresh').onclick = () => loadLibrary().catch(error => toast(error.message, true));
$('library-export').onclick = exportLibrary;
$('ideas-search-form').addEventListener('submit', event => { event.preventDefault(); loadIdeas().catch(error => toast(error.message, true)); });
$('ideas-query').addEventListener('input', () => { clearTimeout(loadIdeas.timer); loadIdeas.timer = setTimeout(() => loadIdeas().catch(error => toast(error.message, true)), 350); });
$('ideas-refresh').onclick = () => loadIdeas().catch(error => toast(error.message, true));
$('idea-new').onclick = () => openIdeaEditor().catch(error => toast(error.message, true));
$('idea-editor-close').onclick = () => { $('idea-editor').hidden = true; state.ideaReferenceSeq++; };
$('idea-editor').addEventListener('submit', saveIdea);
$('idea-editor').addEventListener('input', () => { $('idea-editor').dataset.dirty = 'true'; });
$('idea-editor').addEventListener('change', () => { $('idea-editor').dataset.dirty = 'true'; });
$('idea-write').onclick = startWritingIdea;
$('idea-references-refresh').onclick = () => loadIdeaReferences({ ...(state.editingIdea || {}), citation_ids: [...$('idea-citations').querySelectorAll('input:checked')].map(input => input.value), evidence_paths: [...$('idea-evidence').querySelectorAll('input:checked')].map(input => input.value) }).catch(error => toast(error.message, true));
$('open-idea-editor').onclick = () => openDrawer('ideas');
$('selected-idea').onchange = async () => { const id = $('selected-idea').value; if (!id) { state.selectedIdeaId = null; state.selectedIdea = null; updateSelections(); return; } try { selectIdea(await api('/api/ideas/' + encodeURIComponent(id)), false); } catch (error) { toast(error.message, true); renderIdeaSelector(); } };
$('idea-template').onchange=()=>{$('idea-write').textContent=$('idea-template').value ? '按选定模板生成文稿' : '生成 LaTeX 与 Word';};
$('manuscripts-refresh').onclick=()=>loadManuscripts().catch(error=>toast(error.message,true));
$('selected-manuscript').onchange=()=>{const item=state.manuscripts.find(value=>value.id===$('selected-manuscript').value);if(item)selectManuscript(item);else{state.selectedManuscript=null;renderManuscriptSelector();updateSelections();}};
$('scientific-tools-refresh').onclick = () => loadScientificTools().catch(error => toast(error.message, true));
$('tools-open-ideas').onclick = () => openDrawer('ideas');
$('draw-network').onclick=()=>{closeDrawer();$('question').value='请直接使用绘图模板中的残差块页面，生成可编辑PPT神经网络结构图。';resizeComposer();$('question').focus();};
$('draw-satellite').onclick=()=>{closeDrawer();$('question').value='请画一个卫星与地面协同通信场景示意图，输出可编辑PPT、Visio和Python预览。标注卫星、地面站、用户终端、星间链路和地面回传。';resizeComposer();$('question').focus();};
$('mcp-refresh').onclick = () => loadMCP().catch(error => toast(error.message, true));
$('mcp-config').oninput = () => { $('mcp-config').dataset.dirty = 'true'; };
$('mcp-demo').onclick = async () => { $('mcp-demo').disabled = true; try { await api('/api/mcp/demo', {}); delete $('mcp-config').dataset.dirty; await loadMCP(); toast('本地示例已配置，可查看能力或加入本次研究。'); } catch (error) { toast(error.message, true); } finally { $('mcp-demo').disabled = false; } };
$('mcp-save').onclick = async () => { try { const config = JSON.parse($('mcp-config').value); await api('/api/mcp/config', { config }); delete $('mcp-config').dataset.dirty; await loadMCP(); $('mcp-config-status').textContent = '服务器配置已保存。'; } catch (error) { $('mcp-config-status').textContent = '未保存：' + error.message; } };
$('mcp-call').onclick = async () => { if (!state.tool) return; $('mcp-call').disabled = true; $('mcp-call-result').hidden = false; $('mcp-call-result').textContent = '正在调用工具…'; try { const args = JSON.parse($('mcp-arguments').value); const value = await api('/api/mcp/call', { ...state.tool, arguments: args }); $('mcp-call-result').textContent = JSON.stringify(value, null, 2); } catch (error) { $('mcp-call-result').textContent = '调用未完成：' + error.message; } finally { $('mcp-call').disabled = false; } };
document.addEventListener('keydown', event => {
  if (event.key === 'Escape') { if($('search-dialog').open || $('folder-dialog').open || $('chat-manage').open)return;if(document.querySelector('.popover:not([hidden])'))closePopovers(true);else if(!$('drawer').hidden)closeDrawer();else{closeSidebar();$('drop-overlay').hidden=true;} }
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') { event.preventDefault(); openSearch(); }
  if ((event.ctrlKey || event.metaKey) && event.shiftKey && event.key.toLowerCase() === 'o') { event.preventDefault(); newChat(); }
  if (event.key === 'Tab' && !$('drawer').hidden) {
    const focusable = [...$('drawer').querySelectorAll('button:not(:disabled), input:not(:disabled), select, textarea, a[href], summary')].filter(node => node.getClientRects().length);
    if (!focusable.length) return; const first = focusable[0], last = focusable[focusable.length - 1];
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
  }
});

async function initialize() {
  const access = window.reproSession.user;
  const model = access.model;
  for(const option of [...$('provider').options]) option.hidden = option.disabled = option.value !== model.provider;
  $('provider').value = model.provider;
  for(const item of document.querySelectorAll('[data-provider]')) item.hidden = item.dataset.provider !== model.provider;
  for(const option of [...$('intent-provider').options]) option.hidden = option.disabled = !['model','offline'].includes(option.value);
  $('intent-provider').value='model';
  try {document.body.classList.toggle('sidebar-collapsed',accountLocal.getItem('reproproof-sidebar-collapsed')==='true');}catch(_){}
  syncSidebar(); updateModel(); syncNetwork(); restoreDraft();
  const results = await Promise.allSettled([loadCatalog(), loadHistory(), loadMCP(), loadTemplates(), libraryFolders.initialize()]);
  for (const result of results) if (result.status === 'rejected') toast(result.reason.message, true);
  chatProjects.initialize();
  await chatProjects.fromUrl(true).catch(e=>toast(e.message,true));
}
let paperFigureJob = null;
async function submitPaperFigure(resume = false) {
  if (state.busy) return toast('请等待当前界面任务结束，或取消当前绘图。', true);
  state.busy = true; resizeComposer();
  try {
    if (!state.chatId) { const c = await createChatForView('论文绘图'); state.chatId = c.id; $('chat-title').textContent = c.title; }
    let payload = { chat_id: state.chatId };
    if (resume) {
      payload.resume = $('pf-resume').value.trim();
      if ($('pf-patch').value.trim()) payload.patch = JSON.parse($('pf-patch').value);
    } else {
      const file = $('pf-file').files[0]; if (!file) throw new Error('请选择真实数据或方法文件。');
      const kind = $('pf-kind').value;
      let spec = $('pf-spec').value.trim() ? JSON.parse($('pf-spec').value) : { kind: kind === 'method' ? 'method' : 'statistical' };
      if (!spec.panels && kind !== 'method' && !$('pf-spec').value.trim()) {
        const panel = { id:'panel1',kind,x:$('pf-x').value.trim(),y:$('pf-y').value.trim(),series:$('pf-series').value.trim(),unit:$('pf-unit').value.trim(),x_unit:$('pf-xunit').value.trim(),number_type:$('pf-number').value,aggregate:$('pf-aggregate').value };
        if (panel.number_type === 'float') { const ts = $('pf-tolerance').value.split(',').map(x=>Number(x.trim())); if (ts.length!==2 || ts.some(x=>!Number.isFinite(x)||x<0) || !$('pf-tolerance').value.trim()) throw new Error('请明确填写 atol, rtol。'); panel.tolerance={atol:ts[0],rtol:ts[1]}; }
        spec.panels=[panel];
      }
      const uploadIds=[];
      for (const f of [file,$('pf-reference').files[0]].filter(Boolean)) {
        if (f.size > 12*1024*1024) throw new Error('单个文件不能超过 12 MiB。');
        const content=await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(String(reader.result).split(',')[1]);reader.onerror=reject;reader.readAsDataURL(f);});
        const uploaded=await api('/api/uploads',{chat_id:state.chatId,name:f.name,content});uploadIds.push(uploaded.id);
      }
      payload={...payload,spec,upload_ids:uploadIds};
    }
    const job=await api('/api/figures/jobs',payload);paperFigureJob=job.id;
    $('pf-status').textContent='已提交：'+job.id;
    // Existing persisted chat messages, polling and download controls are reused.
    state.busy=false;await loadChat(job.chat_id);closeDrawer();
  } catch(error) {state.busy=false;resizeComposer();$('pf-status').textContent=error.message;toast(error.message,true);}
}
$('paper-figure-form').onsubmit=event=>{event.preventDefault();submitPaperFigure();};
$('pf-resume-button').onclick=()=>submitPaperFigure(true);
$('pf-cancel').onclick=async()=>{try {if (!paperFigureJob) throw new Error('当前没有已提交的绘图。'); await api('/api/figures/cancel',{job_id:paperFigureJob});$('pf-status').textContent='已请求取消，其他任务与历史产物保留。';} catch(error){toast(error.message,true);}};
Object.assign(fileLabels,{'plot_data.csv':'逐点绘图数据表','numeric-checks.json':'原始数值与图元核对','data-overview.json':'数据哈希与列概览','figure.drawio':'可编辑 draw.io 架构图','caption-checks.json':'图文口径核对','paper-checks.json':'实际论文模板检查','render.py':'同一输入重跑脚本'});
window.reproSession.ready.then(() => initialize()).catch(error => toast(error.message, true));
