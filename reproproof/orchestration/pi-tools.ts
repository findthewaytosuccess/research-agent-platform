import fs from "node:fs";
import path from "node:path";
import {execFileSync} from "node:child_process";
import {Type} from "@earendil-works/pi-ai";

export default function(pi:any){
  const dir=process.env.REPRO_SCI_WORK!;
  const names=()=>fs.readdirSync(dir).filter(n=>/^[a-z][a-z0-9_]{0,50}\.js$/.test(n));
  const file=(n:string)=>{if(!/^[a-z][a-z0-9_]{0,50}\.js$/.test(n))throw Error("Expected flat scientific module filename");return path.join(dir,n);};
  const response=(v:any)=>({content:[{type:"text",text:JSON.stringify(v)}],details:{}});
  pi.registerTool({name:"inspect_project",label:"Read numerical modules",description:"List project modules and read their current source.",parameters:Type.Object({}),async execute(){
    return response(Object.fromEntries(names().map(n=>[n,fs.readFileSync(file(n),"utf8")])));
  }});
  pi.registerTool({name:"write_module",label:"Edit scientific source",description:"Create or replace one CommonJS numerical module in the current project.",parameters:Type.Object({name:Type.String(),source:Type.String()}),async execute(_id:string,p:any){
    if(p.source.length>32000 || (!names().includes(p.name)&&names().length>=12))throw Error("Numerical project size exceeded");
    fs.writeFileSync(file(p.name),p.source);return response({written:p.name});
  }});
  pi.registerTool({name:"test_project",label:"Run development sample",description:"Run the current main.predict on the frozen development sample in QuickJS, return predictions or a real diagnostic.",parameters:Type.Object({}),async execute(){
    const data=JSON.parse(fs.readFileSync(path.join(dir,"development.json"),"utf8"));
    const modules=Object.fromEntries(names().map(n=>[n,fs.readFileSync(file(n),"utf8")]));
    try {
      const output=execFileSync(process.execPath,[process.env.REPRO_SCI_RUNNER!,process.env.REPRO_PI_INSTALL!],{input:JSON.stringify({modules,data}),encoding:"utf8",timeout:12000,maxBuffer:1000000,windowsHide:true});
      const r=JSON.parse(output);const ok=Object.keys(r).length>0&&Object.values(r).every((v:any)=>Array.isArray(v)&&v.length===data.x.length&&v.every(Number.isFinite));
      return response({success:ok,predictions:r,development:data});
    }catch(e:any){return response({success:false,diagnostic:String(e.stderr||e.message).slice(-1700)});}
  }});
}
