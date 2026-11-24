'use strict';
(() => {
  const $ = id => document.getElementById(id);
  let registering = false;
  let submitting = false;
  function status(text, success = false) { $('login-status').textContent = text; $('login-status').dataset.success = String(success); }
  function tab(key) {
    if (submitting) return;
    for (const name of ['phone', 'key']) {
      const selected = name === key;
      $(name + '-tab').setAttribute('aria-selected', String(selected));
      $(name + '-tab').tabIndex = selected ? 0 : -1;
      $(name + '-panel').hidden = !selected;
    }
    status('');
    (key === 'phone' ? $('phone') : $('api-key')).focus();
  }
  async function request(path, body) {
    const result = await fetch(path, {method:'POST', credentials:'same-origin', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});
    const value = await result.json();
    if (!result.ok) throw new Error(value.message || value.error || '登录未完成，请稍后重试。');
    return value;
  }
  async function submit(action) {
    if (submitting) return;
    submitting = true; status('正在验证…', true);
    $('phone-submit').disabled = $('key-submit').disabled = true;
    try { await action(); $('password').value = $('confirm-password').value = $('api-key').value = ''; location.replace('/'); }
    catch (error) { status(error.message || '无法连接服务，请稍后重试。'); }
    finally { submitting = false; $('phone-submit').disabled = $('key-submit').disabled = false; }
  }
  if (document.body.dataset.defaultLogin === 'key') {
    $('phone-model-note').textContent = '本次服务已停用本地模型。手机号账号可使用离线工作台。';
    tab('key');
  }
  $('phone-tab').onclick = () => tab('phone'); $('key-tab').onclick = () => tab('key');
  for (const name of ['phone', 'key']) $(name + '-tab').onkeydown = event => { if (['ArrowLeft','ArrowRight'].includes(event.key)) { event.preventDefault(); const other = name === 'phone' ? 'key' : 'phone'; tab(other); $(other + '-tab').focus(); } };
  $('register-switch').onclick = () => {
    if (submitting) return;
    registering = !registering;
    $('confirmation-field').hidden = !registering; $('confirm-password').required = registering;
    $('password').autocomplete = registering ? 'new-password' : 'current-password';
    $('phone-submit').textContent = registering ? '注册并进入工作台 →' : '登录工作台 →';
    $('login-title').textContent = registering ? '创建账号' : '欢迎回来';
    $('register-prompt').textContent = registering ? '已有账号？' : '还没有账号？';
    $('register-switch').textContent = registering ? '返回登录' : '注册账号'; status('');
  };
  $('phone-panel').onsubmit = event => {
    event.preventDefault();
    if (registering && $('password').value !== $('confirm-password').value) return status('两次输入的密码不一致。');
    submit(async () => {
      const body = {phone:$('phone').value, password:$('password').value};
      if (registering) await request('/api/auth/register', {...body, confirmPassword:$('confirm-password').value});
      await request('/api/auth/login', body);
    });
  };
  $('key-panel').onsubmit = event => { event.preventDefault(); submit(() => request('/api/auth/api-key/login', {provider:'deepseek', apiKey:$('api-key').value})); };
  $('reveal-key').onclick = () => { const show = $('api-key').type === 'password'; $('api-key').type = show ? 'text' : 'password'; $('reveal-key').textContent = show ? '隐藏' : '显示'; $('reveal-key').setAttribute('aria-pressed', String(show)); $('reveal-key').setAttribute('aria-label', show ? '隐藏 API Key' : '显示 API Key'); };
  fetch('/api/auth/me', {credentials:'same-origin'}).then(result => { if (result.ok) location.replace('/'); }).catch(() => {});
})();
