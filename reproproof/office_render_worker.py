"""Convert a generated DOCX using an independent hidden Word instance."""
import argparse
import json
from pathlib import Path


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--input',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    source=args.input.resolve();dest=args.output.resolve()
    if source.suffix.lower()!='.docx' or dest.suffix.lower()!='.pdf' or not source.is_file() or dest.exists():
        raise ValueError('require an existing DOCX and a new PDF destination')
    import pythoncom
    import win32com.client
    pythoncom.CoInitialize();app=None;doc=None
    try:
        app=win32com.client.DispatchEx('Word.Application')
        app.Visible=False;app.DisplayAlerts=0;app.AutomationSecurity=3
        doc=app.Documents.Open(str(source),ReadOnly=True,AddToRecentFiles=False,ConfirmConversions=False)
        doc.ExportAsFixedFormat(str(dest),17,UseISO19005_1=True)
        print(json.dumps({'status':'rendered','backend':'Microsoft Word COM','version':str(app.Version),'pdf':str(dest)}))
    finally:
        if doc is not None:doc.Close(0)
        if app is not None:app.Quit(0)
        pythoncom.CoUninitialize()


if __name__=='__main__':main()
