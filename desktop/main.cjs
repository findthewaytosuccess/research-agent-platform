'use strict';
const {app,BrowserWindow,shell,dialog} = require('electron');
const fs = require('node:fs');
const path = require('node:path');
const {spawn} = require('node:child_process');
const {serverUrl} = require('./server-url.cjs');

// Squirrel starts the app during installation/update. Avoid creating extra windows.
const squirrel = process.platform === 'win32' ? process.argv.find(v => /^--squirrel-(install|updated|uninstall|obsolete)$/.test(v)) : null;
if (squirrel) {
  if (squirrel !== '--squirrel-obsolete') {
    const update = path.resolve(path.dirname(process.execPath), '..', 'Update.exe');
    const action = squirrel === '--squirrel-uninstall' ? '--removeShortcut' : '--createShortcut';
    const helper=spawn(update,[action,path.basename(process.execPath)],{detached:true,stdio:'ignore',windowsHide:true});
    helper.on('error',()=>{});helper.unref();
  }
  setTimeout(()=>app.quit(),1000);
}
const primary = !squirrel && app.requestSingleInstanceLock();
if (!primary && !squirrel) app.quit();
let window;
function origin() {
  const file=path.join(__dirname,'runtime-server.json');
  const config=fs.existsSync(file) ? JSON.parse(fs.readFileSync(file,'utf8')) : {};
  return serverUrl(process.env.REPROPROOF_SERVER_URL || config.origin || 'http://127.0.0.1:8765');
}
async function createWindow() {
  const site=origin();
  window=new BrowserWindow({width:1320,height:900,minWidth:820,minHeight:600,title:'ReproProof',backgroundColor:'#ffffff',autoHideMenuBar:true,show:false,
    webPreferences:{nodeIntegration:false,contextIsolation:true,sandbox:true,webviewTag:false,devTools:!app.isPackaged,partition:'persist:reproproof'}});
  window.webContents.session.setPermissionRequestHandler((_content,_permission,callback)=>callback(false));
  window.webContents.on('will-attach-webview',event=>event.preventDefault());
  window.webContents.on('will-navigate',(event,url)=>{
    if(new URL(url).origin!==site){event.preventDefault();if(/^https?:/.test(url))shell.openExternal(url);}
  });
  window.webContents.setWindowOpenHandler(({url})=>{
    const target=new URL(url);
    if(target.origin===site)window.loadURL(url);
    else if(['https:','http:'].includes(target.protocol))shell.openExternal(url);
    return {action:'deny'};
  });
  window.once('ready-to-show',()=>window.show());
  window.on('closed',()=>{window=null;});
  try {await window.loadURL(site);}
  catch {await window.loadFile(path.join(__dirname,'offline.html'),{query:{server:site}});window.show();}
}
app.on('second-instance',()=>{if(window){if(window.isMinimized())window.restore();window.focus();}});
app.whenReady().then(async()=>{
  app.setAppUserModelId('org.reproproof.desktop');
  if(primary)try{await createWindow();}catch(error){dialog.showErrorBox('无法启动 ReproProof',error.message);app.quit();}
});
app.on('window-all-closed',()=>app.quit());
