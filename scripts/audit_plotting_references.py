"""Record provided upstream pins/licences without importing upstream code."""
import argparse
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]

def main():
    p=argparse.ArgumentParser();p.add_argument('--resources',type=Path,default=ROOT.parent/'research_plotting_resources_20261118');a=p.parse_args()
    manifest=a.resources/'metadata/RESOURCE_MANIFEST.json';data=json.loads(manifest.read_text(encoding='utf-8'))
    handling={
        'CoDA':'Real __init__.plot and Workflow entry mismatch inspected. Local statistics + independent Artist checker replace semantic demo placeholders.',
        'FigMirror':'Original deterministic style extraction only. Missing/placeholder data returns a state; never datagen. Critic receives spec, source overview and independent raw-data check.',
        'PaperVizAgent':'No upstream diagram/image route registered. Optional adapter options explicitly task_name=plot; strict review JSON, same-Figure PDF/PNG/SVG.',
        'AutoIllustrate':'Not executed. Optional flags explicitly --skip-enhance, independent workdir and review mode/panel-inspects. Collector requires this run ID and hashes, no enhanced raster. Ordinary versus completed Matplotlib placeholders checked separately.',
        'FigTree':'No unlicensed code copied. Original sourced graph + local canvases/root arrows. Parse errors, retry exhaustion and critical issues retained; complete source blocks, no prefix truncation.',
        'AI-Scientist-v3':'Not executed. No ambient-key image enhancement. Independent image_generation=false policy in planning, worker, resume, cache and final artifact collection.',
        'AI-Scientist-v2':'Not executed. Versioned directories instead of clearing output; bounded owned subprocesses; actual PDF/SVG/PNG parsing rather than counting files.',
        'VisCodeBench':'Read raw call/Artist arrays before any normalization/downsampling. No Hungarian matching/interpolation/DDS pass criterion. Cache includes input/spec/code/font/template hashes.',
        'DEEPCHART':'Not executed; no dataset redistributed. Lossless restoration remains resource-package-local restore_duplicate_data.py.',
    }
    records=[]
    for source in data['sources']:
        item={k:source.get(k) for k in ('id','repository','commit','source_path','archive_sha256','source_license','root_license_files')}
        lookup=next((v for k,v in handling.items() if k.lower().replace('-','').replace('_','')==source['id'].lower().replace('-','').replace('_','')),None)
        if not lookup:
            for k,v in handling.items():
                if k.lower().replace('-','').replace('_','') in source['id'].lower().replace('-','').replace('_',''):lookup=v;break
        item.update(integration='reference only; upstream runtime/code not vendored',local_handling=lookup or 'Recorded reference; not imported or executed.',copied_implementation=False)
        records.append(item)
    result={'resource_manifest_sha256':hashlib.sha256(manifest.read_bytes()).hexdigest(),'source':'user-provided fixed snapshot','sources':records,
        'licenses':'Original licences/notices retained unchanged in resource package. Unspecified-licence implementations were not copied. No upstream code is represented as locally audited executable code.',
        'reference_asset':{'path':'sources/CoDA/assets/line-18.png','usage':'local palette/aspect/layout measurement; source image is not redistributed in project fixtures','sha256':hashlib.sha256((a.resources/'sources/CoDA/assets/line-18.png').read_bytes()).hexdigest()},
        'local_implementation_files':['reproproof/paper_figures/contracts.py','reproproof/paper_figures/data.py','reproproof/paper_figures/render.py','reproproof/paper_figures/review.py','reproproof/paper_figures/methods.py','reproproof/paper_figures/paper.py','reproproof/paper_figures/runner.py']}
    target=ROOT/'docs/PAPER_FIGURES_UPSTREAM.json';target.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');print(target)

if __name__=='__main__':main()
