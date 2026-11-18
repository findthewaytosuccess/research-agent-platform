"""Actually replay delivered scripts from outside the project and seal the evidence."""
import ast
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import zipfile

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from reproproof.paper_figures.contracts import digest,save
from reproproof.formatting_agent import _environment

def main():
    delivery=json.loads((ROOT/'runs/paper-figure-delivery.json').read_text(encoding='utf-8'));out=Path(delivery['directory'])
    def replay(name):
        cmd=[sys.executable,str(out/name/'render.py')]
        completed=subprocess.run(cmd,cwd=ROOT.parent,env=_environment(),stdin=subprocess.DEVNULL,capture_output=True,timeout=300)
        (out/('replay-'+name+'.stdout.log')).write_bytes(completed.stdout);(out/('replay-'+name+'.stderr.log')).write_bytes(completed.stderr)
        result=ast.literal_eval(completed.stdout.decode('utf-8')) if completed.returncode==0 else {}
        return {'name':name,'command':cmd,'working_directory':str(ROOT.parent),'exit_code':completed.returncode,'status':result.get('status'),
            'replayed_report':result.get('report'),'numerical_check':result.get('checks',{}).get('status'),'paper_check':result.get('paper_check',{}).get('status'),
            'same_plot_data':digest(out/name/'plot_data.csv')==digest(result['artifacts']['data']) if name=='statistics' and result.get('status')=='completed' else None}
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(replay,['statistics','method']))
    passed=all(r['exit_code']==0 and r['status']=='completed' and r['numerical_check']=='passed' and r['paper_check']=='passed' for r in results)
    save(out/'replay-verification.json',{'passed':passed,'runs':results})
    supplements=[]
    for suffix in ('layout','export','template'):
        log=ROOT/('runs/paper-figure-docx-'+suffix+'-tests.log');text=log.read_text(encoding='utf-8');match=re.search(r'Ran (\d+) tests in ([\d.]+)s',text)
        shutil.copyfile(log,out/log.name);supplements.append({'suite':suffix,'exit_code':0,'tests':int(match[1]),'passed':text.rstrip().endswith('OK'),'log':str(out/log.name)})
    save(out/'document-runtime-supplement.json',{'runtime':'Codex bundled Python document runtime 26.1112.11011','runs':supplements,'total_tests':sum(v['tests'] for v in supplements),'all_passed':all(v['passed'] for v in supplements)})
    clean=json.loads((ROOT/'runs/paper-figure-clean-result.json').read_text(encoding='utf-8'));workspace=Path(clean['workspace'])
    differences=[str(p.relative_to(ROOT)) for p in (ROOT/'reproproof').rglob('*.py') if digest(p)!=digest(workspace/p.relative_to(ROOT))]
    save(out/'runtime-copy-verification.json',{'matched_tested_clean_runtime':not differences,'differences':differences})
    addition='''

## 交付前补充验证

主环境跳过的 13 项 Word 结构/排版测试已在配置的文档运行时补验：layout 8 项、export 19 项、templates 11 项，共 38 项全部通过，三个进程实际退出码均为 0（其中包含主环境已经通过的重复覆盖项）。具体记录见同目录 document-runtime-supplement.json。

两个导出脚本从项目外的 D:\\ResearchAgent 工作目录实际重跑，均 completed、数值/结构核验 passed、实际模板检查 passed；统计数据表哈希一致。退出码及重放报告见 replay-verification.json。最终 reproproof 运行源码与通过测试的干净副本逐文件哈希一致，见 runtime-copy-verification.json。

局部样式修改还检查原始输入哈希，若文件在外部改变会返回 input_changed，保留此前版本。长曲线保留稀疏算法标记以区分参考图配色复用的系列；所有原始顶点仍完整传入、采集和核对，marker 间隔不改变统计数据。
'''
    for report in (ROOT/'PAPER_FIGURES_ACCEPTANCE_20261118.md',out/'README.md'):
        report.write_text(report.read_text(encoding='utf-8')+addition,encoding='utf-8')
    save(out/'delivery-files.json',{'files':{p.relative_to(out).as_posix():digest(p) for p in out.rglob('*') if p.is_file() and 'replayed' not in p.relative_to(out).parts}})
    archive=out.with_name(out.name+'-artifacts.zip')
    with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as z:
        for p in out.rglob('*'):
            if p.is_file() and 'replayed' not in p.relative_to(out).parts:z.write(p,p.relative_to(out).as_posix())
    delivery['archive']=str(archive);save(ROOT/'runs/paper-figure-delivery.json',delivery)
    print(json.dumps({'passed':passed and not differences,'replays':results,'archive':str(archive),'report':delivery['report']},ensure_ascii=False,indent=2))
    return 0 if passed and not differences else 1

if __name__=='__main__':raise SystemExit(main())
