"""Make only a known-restored copy eligible for rotation. Never prune unverified archives."""
import base64,datetime as dt,fcntl,hashlib,json,os,re,sys,tempfile
from pathlib import Path
if not __debug__ or os.geteuid() != 0:
    raise SystemExit("run as the archive administrator with assertion checks enabled")
config=Path(os.environ.get('MAIMI_BACKUP_CONFIG','/etc/maimi-offhost-backup/site.json'))
assert config.is_file() and not config.is_symlink() and config.stat().st_uid == 0 and config.stat().st_mode & 0o077 == 0
conf=json.loads(config.read_bytes())
assert sys.argv[1]=='--role' and sys.argv[2]==conf['local_role']
p=json.loads(base64.b64decode(sys.argv[3],validate=True))
name=p['envelope'];e=p['restore']
pattern=r'\d{4}-\d{2}-\d{2}-[A-Za-z0-9_]{1,24}-[a-f0-9]{32}-[a-f0-9]{64}\.cms'
assert re.fullmatch(pattern,name) and e['envelope_sha256']==name[-68:-4] and all(e[k] is True for k in ('verified','distinct_cluster','private_network','private_socket','pg_stopped','temp_removed'))
root=Path(conf['archive_dir'])
assert root.is_dir() and not root.is_symlink() and root.stat().st_uid==0 and root.stat().st_mode&0o077==0
os.umask(0o077)
proof=dict(at=dt.datetime.now(dt.timezone.utc).isoformat(),sha256=e['envelope_sha256'],source=e['source_role'],restored_on=e['restore_role'],
           tables=e['metadata']['tables'],migrations=e['metadata']['migrations'],isolated_restore_verified=True)
with (root/'.retention.lock').open('a+b') as lock:
    fcntl.flock(lock,fcntl.LOCK_EX)
    src=root/name
    assert src.is_file() and not src.is_symlink() and src.stat().st_uid==0
    with src.open('rb') as f:assert hashlib.file_digest(f,'sha256').hexdigest()==proof['sha256']
    sidecar=root/(name+'.verified.json')
    if not sidecar.exists():
        fd,t=tempfile.mkstemp(dir=root)
        with os.fdopen(fd,'w') as f:json.dump(proof,f);f.flush();os.fsync(f.fileno())
        os.replace(t,sidecar)
    checked=[]
    for meta in root.glob('*.cms.verified.json'):
        older=meta.name[:-14]
        if not re.fullmatch(pattern,older) or meta.is_symlink() or meta.stat().st_uid!=0:continue
        m=json.loads(meta.read_bytes());obj=root/older
        if m.get('isolated_restore_verified') and m['sha256']==older[-68:-4] and obj.is_file() and not obj.is_symlink() and obj.stat().st_uid==0:
            checked.append((older[:10],obj.stat().st_mtime_ns,obj,meta))
    assert any(t[2]==src for t in checked)
    pruned=0
    for day,mt,data,metadata in sorted(checked,reverse=True)[7:]:
        if data!=src:
            data.unlink();metadata.unlink();pruned+=1
print(json.dumps(dict(verified_remaining=len(checked)-pruned,retention=7,pruned=pruned,archive_mode=oct(root.stat().st_mode&0o777))))
