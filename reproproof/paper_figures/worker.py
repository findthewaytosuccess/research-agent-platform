import argparse
import json
from pathlib import Path
from .contracts import enforce_policy

def main():
    import faulthandler
    faulthandler.enable();faulthandler.dump_traceback_later(15,repeat=True)
    p=argparse.ArgumentParser();p.add_argument('--candidate',type=Path,required=True);a=p.parse_args();folder=a.candidate.resolve()
    spec=json.loads((folder/'request.json').read_text(encoding='utf-8'));enforce_policy(spec)
    prepared=json.loads((folder/'prepared.json').read_text(encoding='utf-8'))
    if prepared.get('kind')=='method':
        from .methods import render_method
        render_method(prepared,folder,prepared['run_id'])
    else:
        from .render import render
        render(prepared,folder,prepared['run_id'],custom_program=spec.get('custom_program'))
    faulthandler.cancel_dump_traceback_later()

if __name__=='__main__':main()
