import hashlib
import json
from pathlib import Path
from ..authoring_loop import save

VERSION='paper-figures-1'
POLICY={'image_generation':False,'renderers':['matplotlib','svg','drawio'],
        'image_enhancement':False,'credential_based_routing':False}

class FigureFailure(ValueError):
    def __init__(self,status,reason,**details):
        super().__init__(reason);self.status=status;self.details=details

def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def fingerprint(value):return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,allow_nan=False).encode()).hexdigest()

def enforce_policy(request):
    allowed={'kind','data_path','method_path','data_kind','experiment_bundle','units','panels','statistics','df_rule','caption','body_reference','style','reference_image','review','template','timeout_seconds','custom_program','provider','allow_remote','graph','method_patch','image_generation','image_enhancement','renderer','enhance','use_image_generation'}
    if set(request)-allowed:raise FigureFailure('invalid_spec','Unknown plotting request fields.',fields=sorted(set(request)-allowed))
    for key in ('image_generation','image_enhancement','enhance','use_image_generation'):
        if request.get(key) not in (None,False):raise FigureFailure('policy_rejected','Image generation/enhancement is disabled independently of credentials.',field=key)
    if request.get('renderer','matplotlib') not in POLICY['renderers']:raise FigureFailure('policy_rejected','Only deterministic registered renderers are available.')
    return dict(POLICY)

def upstream_options(project,workdir,review=False):
    """Explicit configurations for optional adapters, never ambient-key switches."""
    if project=='PaperVizAgent':return {'task_name':'plot','use_image_generation':False}
    if project in {'AutoIllustrate','AI_Scientist_v3'}:
        return {'arguments':['--skip-enhance','--workdir',str(Path(workdir).resolve()),'--mode','full' if review else 'light','--panel-inspects','3' if review else '0'],
                'collect':['figures/full_figure.drawio','figures/full_figure.png'],'image_generation':False}
    raise FigureFailure('unsupported_adapter','Use the local deterministic implementation; this upstream adapter is not registered.')

def check_placeholders(folder):
    issues=[]
    for path in Path(folder).rglob('placeholders_*.jsonl'):
        for line_no,line in enumerate(path.read_text(encoding='utf-8').splitlines(),1):
            if not line.strip():continue
            try:row=json.loads(line)
            except ValueError:issues.append({'file':str(path),'line':line_no,'reason':'invalid_record'});continue
            if path.stem.endswith('_mpl'):
                asset=row.get('path') or row.get('image_path') or row.get('output_path')
                target=(path.parent/asset).resolve() if isinstance(asset,str) else None
                if not target or not target.is_relative_to(Path(folder).resolve()) or not target.is_file():issues.append({'file':str(path),'line':line_no,'reason':'embedded_matplotlib_asset_missing'})
            elif row.get('status')!='completed' or row.get('renderer') not in POLICY['renderers']:
                issues.append({'file':str(path),'line':line_no,'reason':'ordinary_placeholder_unresolved'})
    return {'status':'failed' if issues else 'passed','issues':issues}

def checked_artifacts(folder,names,run_id):
    folder=Path(folder).resolve();manifest=json.loads((folder/'render-manifest.json').read_text(encoding='utf-8'))
    if manifest.get('run_id')!=run_id or manifest.get('policy')!=POLICY:raise FigureFailure('stale_artifact','Artifact identity or deterministic policy mismatch.')
    result={}
    for name in names:
        path=(folder/name).resolve()
        if not path.is_relative_to(folder) or not path.is_file() or manifest.get('files',{}).get(name)!=digest(path):raise FigureFailure('stale_artifact','Artifact hash mismatch.',file=name)
        if 'enhanced' in name:raise FigureFailure('policy_rejected','Enhanced raster is never a final artifact.')
        result[name]=str(path)
    return result


def inspect_exports(folder):
    """Parse the real files, including nested PDF image objects; a suffix is not proof."""
    from pypdf import PdfReader
    from PIL import Image
    import xml.etree.ElementTree as ET
    folder=Path(folder);reader=PdfReader(folder/'figure.pdf')
    if len(reader.pages)!=1:raise FigureFailure('invalid_export','Standalone figure PDF must contain one page.')
    images=sum(len(page.images) for page in reader.pages)
    with Image.open(folder/'figure.png') as preview:
        dimensions=list(preview.size);preview.verify()
    svg=ET.parse(folder/'figure.svg').getroot();svg_images=sum(e.tag.rsplit('}',1)[-1]=='image' for e in svg.iter())
    if min(dimensions)<100:raise FigureFailure('invalid_export','Preview canvas is empty or too small.')
    manifest=json.loads((folder/'render-manifest.json').read_text(encoding='utf-8'))
    if manifest.get('all_vector') and (images or svg_images):raise FigureFailure('invalid_export','Claimed vector output contains bitmap objects.')
    return {'status':'passed','pdf_pages':len(reader.pages),'pdf_image_objects':images,'svg_image_elements':svg_images,'all_vector':not images and not svg_images,'png_pixels':dimensions,'parsed_actual_files':True}
