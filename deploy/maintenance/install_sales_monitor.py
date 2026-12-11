"""Refresh sales-order classification in the existing cluster collector. Run on each monitor host."""
import hashlib
import os
from pathlib import Path
import shutil
import tempfile


def install(root):
    p=root/"code/r96_pod_monitor.py"
    source=p.read_bytes()
    expected=b"'maimi-production':{'gateway':2,'chat-manager':2},"
    expanded=b"'maimi-production':{'gateway':2,'chat-manager':2,'sales-orders':2},"
    anchor=b" if env=='production':\n  if ns=='maimi-production' and c=='gateway':return 'gateway'"
    match=(b" if ns=='maimi-production' and c=='sales-orders' and "
           b"re.fullmatch(r'sales-orders-[a-z0-9]{7,12}-[a-z0-9]{5}',row.get('name') or ''):return 'sales-orders'\n")
    if source.count(expanded)==1 and source.count(match)==1:
        return
    if source.count(expected)!=1 or source.count(anchor)!=1:
        raise RuntimeError("collector version unrecognized")
    updated=source.replace(expected,expanded).replace(anchor,match+anchor)
    compile(updated,str(p),"exec")
    rollback=root/"rollback-component-monitor"
    rollback.mkdir(mode=0o700,exist_ok=True)
    old=rollback/("r96_pod_monitor-"+hashlib.sha256(source).hexdigest()[:16]+".py")
    if not old.exists():
        shutil.copy2(p,old)
    if old.read_bytes()!=source:
        raise RuntimeError("collector backup mismatch")
    with tempfile.NamedTemporaryFile(dir=p.parent,delete=False) as f:
        path=Path(f.name)
        try:
            f.write(updated);f.flush();os.fsync(f.fileno())
            os.fchmod(f.fileno(),p.stat().st_mode&0o777)
            os.fchown(f.fileno(),p.stat().st_uid,p.stat().st_gid)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
    os.replace(path,p)


if __name__=="__main__":
    install(Path("/data/maimi-production/monitoring"))
