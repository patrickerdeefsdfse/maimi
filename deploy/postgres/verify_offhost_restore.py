"""Restore a read-back encrypted copy in a separate network namespace, private socket and new PG cluster."""
import ctypes,hashlib,json,os,pwd,re,shutil,subprocess,sys,tarfile,tempfile,time
from pathlib import Path
if not __debug__ or os.geteuid() != 0:
    raise SystemExit("run as the recovery administrator with assertion checks enabled")
config = Path(os.environ.get('MAIMI_BACKUP_CONFIG', '/etc/maimi-offhost-backup/site.json'))
assert config.is_file() and not config.is_symlink() and config.stat().st_uid == 0 and config.stat().st_mode & 0o077 == 0
conf = json.loads(config.read_bytes())
assert sys.argv[1] == '--role' and sys.argv[2] == conf['local_role']
name=sys.argv[3]
assert re.fullmatch(r'\d{4}-\d{2}-\d{2}-[A-Za-z0-9_]{1,24}-[0-9a-f]{32}-[0-9a-f]{64}\.cms',name)
root=Path(conf['backup_root']).resolve(strict=True)
source=root/'offhost-restore-input'/name
assert source.is_file() and not source.is_symlink() and source.stat().st_uid==0
with source.open('rb') as f:assert hashlib.file_digest(f,'sha256').hexdigest()==name[-68:-4]
assert shutil.disk_usage(root).free>3*1024**3
if ctypes.CDLL(None,use_errno=True).unshare(0x40000000)!=0:raise RuntimeError('PROBE_RESTORE_NETWORK_ISOLATION_FAILED')
os.umask(0o077)
dirpath=Path(tempfile.mkdtemp(prefix='offhost-validation-',dir=root))
uid=pwd.getpwnam('postgres');sock=dirpath/'socket'
home=dirpath/'worker';home.mkdir(mode=0o700);os.chown(home,uid.pw_uid,uid.pw_gid)
dirpath.chmod(0o711);sock.mkdir(mode=0o700);os.chown(sock,uid.pw_uid,uid.pw_gid)
pg=home/'cluster';bin=Path('/usr/lib/postgresql/16/bin')
def run(args,worker=False,out=None,timeout=65):
    def drop():
        os.setgroups([]);os.setgid(uid.pw_gid);os.setuid(uid.pw_uid)
    p=subprocess.run(args,cwd=str(home if worker else dirpath),stdin=subprocess.DEVNULL,stdout=out if out else subprocess.PIPE,
                     stderr=subprocess.DEVNULL,text=False,timeout=timeout,preexec_fn=drop if worker else None,
                     env=dict(PATH='/usr/bin:/bin',LC_ALL='C',HOME=str(home)))
    if p.returncode:raise RuntimeError('PROBE_RESTORE_'+Path(args[0]).name.upper()+'_FAILED')
    return p.stdout
started=False;start=time.monotonic();pgport='55439'
try:
    dest=dirpath/'authenticated.tar';custody=Path(conf['custody_dir'])
    run(['openssl','cms','-decrypt','-binary','-inform','DER','-in',str(source),'-recip',str(custody/'recipient.crt'),
         '-inkey',str(custody/'recipient.key'),'-out',str(dest)])
    with tarfile.open(dest,'r:') as tf:
        members=tf.getmembers()
        assert sorted(m.name for m in members)==['maimi.dump','proof.json','roles-without-passwords.sql']
        for m in members:
            assert m.isreg() and 0<m.size<=1024**3
            p=dirpath/m.name
            with tf.extractfile(m) as inp,p.open('xb') as out:shutil.copyfileobj(inp,out)
    proof=json.loads((dirpath/'proof.json').read_bytes());archive=dirpath/'maimi.dump'
    assert proof['role'] in conf['allowed_source_roles'] and proof['restore_status']=='verified' and proof['system_identifier']==conf['source_system_identifier']
    with archive.open('rb') as f:assert hashlib.file_digest(f,'sha256').hexdigest()==proof['archive_sha256']
    # Make a read-only descriptor available to the private PG process.
    archive.chmod(0o400);os.chown(archive,uid.pw_uid,uid.pw_gid)
    run([str(bin/'initdb'),'-D',str(pg),'--auth-local=peer','--auth-host=reject','--no-locale','--encoding=UTF8'],True)
    options=f"-k {sock} -p {pgport} -c listen_addresses='' -c max_connections=10 -c shared_buffers=32MB"
    run([str(bin/'pg_ctl'),'-D',str(pg),'-l',str(home/'postgres.log'),'-w','-t','20','-o',options,'start'],True)
    started=True
    conn=['-h',str(sock),'-p',pgport,'-U','postgres']
    def psql(db,q):
        return run([str(bin/'psql'),'-XqwAt','-v','ON_ERROR_STOP=1',*conn,'-d',db,'-c',q],True)
    # Restoration is to a unique empty database; no existing production endpoint is addressable.
    assert psql('postgres','select system_identifier::text from pg_control_system()').decode().strip()!=proof['system_identifier']
    psql('postgres','create database maimi_recovery')
    run([str(bin/'pg_restore'),'--exit-on-error','--no-owner','--no-acl','--no-tablespaces','-w',*conn,'-d','maimi_recovery',str(archive)],True,timeout=100)
    metadata=json.loads(psql('maimi_recovery',"""select json_build_object(
      'migrations',(select count(*) from platform.schema_migrations),
      'migration_fingerprint',(select md5(string_agg(version::text,'|' order by version::text)) from platform.schema_migrations),
      'tables',(select count(*) from pg_class c join pg_namespace n on n.oid=c.relnamespace where n.nspname in ('platform','execution') and c.relkind in ('r','p')),
      'listen_disabled',current_setting('listen_addresses')='')"""))
    assert metadata['listen_disabled'] and all(metadata[k]==proof['source_metadata'][k] for k in ('migrations','migration_fingerprint','tables'))
finally:
    if started or (pg/'postmaster.pid').exists():
        run([str(bin/'pg_ctl'),'-D',str(pg),'-w','-t','20','-m','fast','stop'],True)
    assert not (pg/'postmaster.pid').exists() and dirpath.resolve().parent==root and not dirpath.is_symlink()
    shutil.rmtree(dirpath)
print(json.dumps(dict(verified=True,metadata=metadata,source_role=proof['role'],ciphertext_copy=conf['archive_role'],restore_role=conf['local_role'],envelope_sha256=name[-68:-4],
                      distinct_cluster=True,private_network=True,private_socket=True,pg_stopped=True,temp_removed=not dirpath.exists(),
                      roles_without_passwords_included=True,original_owners_and_privileges_replayed=False,
                      seconds=round(time.monotonic()-start,2))))
