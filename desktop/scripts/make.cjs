'use strict';
// Squirrel's resource editor cannot open some Unicode output paths. Build in a
// private ASCII temporary directory, then copy the finished artifacts back.
const fs=require('node:fs/promises');const os=require('node:os');const path=require('node:path');
(async()=>{
  const {api}=await import('@electron-forge/core');
  const project=path.resolve(__dirname,'..');
  const tempRoot=await fs.realpath(os.tmpdir());
  if(!/^[\x20-\x7e]+$/.test(tempRoot))throw new Error('Windows 打包需要一个英文路径的临时目录，请设置 TEMP/TMP 后重试。');
  const stage=await fs.mkdtemp(path.join(tempRoot,'reproproof-build-'));
  try{
    await api.make({dir:project,outDir:stage,arch:'x64',platform:'win32',interactive:false});
    await fs.cp(stage,path.join(project,'out'),{recursive:true});
    console.log('Windows installer: '+path.join(project,'out','make','squirrel.windows','x64','ReproProof-Setup.exe'));
  }finally{
    const resolved=await fs.realpath(stage);
    if(path.dirname(resolved)!==tempRoot||!path.basename(resolved).startsWith('reproproof-build-'))throw new Error('Unexpected build directory; refusing cleanup');
    await fs.rm(resolved,{recursive:true,force:true});
  }
})().catch(error=>{console.error(error.message);process.exitCode=1;});
