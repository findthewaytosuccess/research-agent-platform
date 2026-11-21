'use strict';
(() => {
  const nativeFetch = window.fetch.bind(window);
  window.fetch = async (input, options) => {
    const response = await nativeFetch(input, options);
    const url = new URL(typeof input === 'string' ? input : input.url, location.href);
    if (url.origin === location.origin && response.status === 401 && !url.pathname.startsWith('/api/auth/login')) {
      location.replace('/login');
      throw new Error('登录已失效，请重新登录。');
    }
    return response;
  };
  const session = window.reproSession = {user:null};
  function storage(source) {
    const name = key => 'reproproof-user-' + session.user.principalId + ':' + key;
    return {getItem:key=>source.getItem(name(key)), setItem:(key,value)=>source.setItem(name(key),value), removeItem:key=>source.removeItem(name(key))};
  }
  window.accountLocal = storage(localStorage); window.accountSession = storage(sessionStorage);
  session.ready = fetch('/api/auth/me', {credentials:'same-origin'}).then(async result => {
    if (!result.ok) throw new Error('无法获取登录状态。');
    session.user = await result.json();
    const target = document.getElementById('sidebar');
    const legacyLabel = document.querySelector('.workspace-label');
    if (legacyLabel) { legacyLabel.querySelector('strong').textContent = session.user.displayName; legacyLabel.querySelector('small').textContent = '独立工作区 · 数据保存在服务端'; legacyLabel.querySelector('.status-dot').title = '已登录'; }
    const box = document.createElement('div'); box.className = 'account-controls';
    const title = document.createElement('strong'); title.textContent = session.user.displayName;
    const note = document.createElement('span'); note.textContent = session.user.loginType === 'phone' ? '手机号登录 · 平台 Qwen' : 'API Key 登录 · DeepSeek';
    box.append(title,note,document.createElement('br'));
    if (session.user.loginType === 'phone' && document.getElementById('account-password-dialog')) {
      const password = document.createElement('button'); password.type='button'; password.textContent='修改密码';
      password.onclick = () => document.getElementById('account-password-dialog').showModal(); box.append(password);
    }
    const logout = document.createElement('button'); logout.type='button'; logout.textContent = session.user.loginType === 'phone' ? '退出登录' : '退出 / 更换 Key';
    logout.onclick = async () => {
      logout.disabled = true;
      try { const result = await fetch('/api/auth/logout', {method:'POST',credentials:'same-origin'}); if (!result.ok) throw new Error('退出未完成，请重试'); location.replace('/login'); }
      catch (error) {logout.disabled=false;window.alert(error.message);}
    };
    box.append(logout); (target || document.body).append(box);
    const dialog=document.getElementById('account-password-dialog');
    if(dialog){
      document.getElementById('account-password-cancel').onclick=()=>dialog.close();
      document.getElementById('account-password-form').onsubmit=async event=>{
        event.preventDefault();const output=document.getElementById('account-password-status');output.textContent='';
        const fields=new FormData(event.target);const body=Object.fromEntries(fields);
        if(body.newPassword!==body.confirmPassword){output.textContent='两次输入的新密码不一致。';return;}
        const button=document.getElementById('account-password-submit');button.disabled=true;
        try{const result=await fetch('/api/auth/password',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});if(!result.ok){const data=await result.json();throw new Error(data.message||'修改失败');}event.target.reset();location.replace('/login');}
        catch(error){output.textContent=error.message;}finally{button.disabled=false;}
      };
    }
    const profile=document.getElementById('profile');if(profile){for(const option of [...profile.options]) option.hidden=option.disabled=option.value!==session.user.model.provider;profile.value=session.user.model.provider;}
    return session.user;
  });
  session.ready.catch(() => {});
})();
