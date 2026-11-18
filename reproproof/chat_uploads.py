"""Chat-owned local input snapshots; browser clients use opaque IDs."""
import base64
from contextlib import closing
import hashlib
from pathlib import Path
import re
import sqlite3
import uuid

MAX_BYTES = 12 * 1024 * 1024
SUFFIXES = {".csv", ".txt", ".md", ".pdf", ".json", ".png", ".jpg", ".jpeg"}


class ChatUploads:
    def __init__(self, root):
        self.root=Path(root)
        self.root.mkdir(parents=True,exist_ok=True)
        self.dbpath=self.root/"uploads.sqlite"
        with closing(sqlite3.connect(self.dbpath)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS uploads(id TEXT PRIMARY KEY, chat TEXT, name TEXT, sha TEXT, size INTEGER)")
            db.execute("CREATE INDEX IF NOT EXISTS by_chat ON uploads(chat)")

    def put(self, chat, name, encoded):
        if not isinstance(name,str) or not 1<=len(name)<=180 or any(c in name for c in ("/","\\",":","\x00")) or any(ord(c)<32 for c in name):
            raise ValueError("附件文件名无效。")
        if Path(name).stem.upper().split(".")[0] in {"CON","PRN","AUX","NUL",*[f"{prefix}{i}" for prefix in ("COM","LPT") for i in range(1,10)]} or name.endswith((" ",".")):
            raise ValueError("附件文件名无效。")
        suffix=Path(name).suffix.lower()
        if suffix not in SUFFIXES or not isinstance(encoded,str) or len(encoded)>4*((MAX_BYTES+2)//3):
            raise ValueError("仅支持最大 12 MiB 的 PDF、CSV、JSON、PNG/JPEG、UTF-8 TXT 或 Markdown。")
        raw=base64.b64decode(encoded,validate=True)
        if not raw or len(raw)>MAX_BYTES:
            raise ValueError("附件为空或超过 12 MiB。")
        if suffix==".pdf":
            if not raw.startswith(b"%PDF-"):
                raise ValueError("附件没有 PDF 文件头。")
        elif suffix in {'.png','.jpg','.jpeg'}:
            import io
            from PIL import Image
            with Image.open(io.BytesIO(raw)) as image:
                if image.format not in {'PNG','JPEG'} or image.width*image.height>24000000:raise ValueError('参考图片格式或尺寸无效。')
                image.verify()
        else:
            if b"\x00" in raw:
                raise ValueError("文本附件含无效字符。")
            raw.decode("utf-8-sig")
        uid=uuid.uuid4().hex
        directory=self.root/uid
        # Bounded storage per conversation; rows and their files are published together.
        with closing(sqlite3.connect(self.dbpath,timeout=20)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            count,total=db.execute("SELECT COUNT(*),COALESCE(SUM(size),0) FROM uploads WHERE chat=?",(chat,)).fetchone()
            if count>=48 or total+len(raw)>128*1024*1024:
                raise ValueError("该会话附件达到上限。")
            directory.mkdir()
            path=directory/name
            try:
                path.write_bytes(raw)
                db.execute("INSERT INTO uploads VALUES(?,?,?,?,?)",(uid,chat,name,hashlib.sha256(raw).hexdigest(),len(raw)))
                db.commit()
            except Exception:
                path.unlink(missing_ok=True)
                directory.rmdir()
                raise
        return {"id":uid,"name":name,"size":len(raw)}

    def list(self, chat):
        with closing(sqlite3.connect(self.dbpath)) as db:
            return [dict(id=i,name=n,size=s) for i,n,s in db.execute("SELECT id,name,size FROM uploads WHERE chat=? ORDER BY rowid",(chat,))]

    def resolve(self, chat, ids):
        if not isinstance(ids,list) or len(ids)>12 or any(not isinstance(i,str) or not re.fullmatch("[a-f0-9]{32}",i) for i in ids):
            raise ValueError("附件选择无效。")
        with closing(sqlite3.connect(self.dbpath)) as db:
            result=[]
            for i in dict.fromkeys(ids):
                row=db.execute("SELECT name,sha FROM uploads WHERE id=? AND chat=?",(i,chat)).fetchone()
                if not row:
                    raise ValueError("附件不属于本会话。")
                path=self.root/i/row[0]
                if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=row[1]:
                    raise ValueError("附件内容已变化，请重新上传。")
                result.append(path)
        return result
