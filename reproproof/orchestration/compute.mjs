// Numerical sources run inside QuickJS WebAssembly. No guest host functions are installed.
import fs from "node:fs";
import {createRequire} from "node:module";
import {pathToFileURL} from "node:url";
import path from "node:path";

export async function runProject(modules, data, install) {
  const resolve = createRequire(path.join(install, "package.json")).resolve;
  const { QuickJS } = await import(pathToFileURL(resolve("quickjs-wasi")).href);
  const end = performance.now()+5500;
  const vm = await QuickJS.create({wasm:fs.readFileSync(resolve("quickjs-wasi/quickjs.wasm")), memoryLimit:32*1024*1024, interruptHandler:()=>performance.now()>end});
  try {
    const source = `const sources=${JSON.stringify(modules)}; const cache=Object.create(null);
    function require(id) {id=id.replace(/^\\.\\//,"").replace(/\\.js$/,"")+".js";
      if(!Object.hasOwn(sources,id)) throw Error("Unknown scientific module: "+id);
      if(Object.hasOwn(cache,id)) return cache[id].exports;
      const m={exports:{}};cache[id]=m; Function("module","exports","require",sources[id])(m,m.exports,require);return m.exports;}
    const d=${JSON.stringify(data)}; JSON.stringify(require("main").predict(d.train,d.x));`;
    const v=vm.evalCode(source);
    try { const s=v.toString(); if(s.length>1000000)throw Error("Output too large");return JSON.parse(s); } finally {v.dispose();}
  } finally {vm.dispose();}
}
if(process.argv[1] && import.meta.url===pathToFileURL(process.argv[1]).href){
  const r=JSON.parse(fs.readFileSync(0,"utf8"));
  process.stdout.write(JSON.stringify(await runProject(r.modules,r.data,process.argv[2])));
}
