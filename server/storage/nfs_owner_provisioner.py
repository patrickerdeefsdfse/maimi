"""Production owner workspace PVC binder; never deletes or reads workspace files.

Two trusted manager namespaces may bind the same owner's NAS directory. Each PV
is prebound to one immutable claim UID. Unknown create outcomes are resolved by
GET of that deterministic PV name, never by creating a second resource.
"""
import json,os,re,ssl,stat,time,urllib.error,urllib.parse,urllib.request
from pathlib import Path
PREFIX='maimi.megmeet.com/'
SC='maimi-prod-shared-files-retain'
PROVISIONER='maimi.megmeet.com/production-owner-files'
INSTANCES={'maimi-production':'maimi-prod-chat-v1','maimi-production-execution':'maimi-prod-execution-v1'}
NS_UIDS={ns:os.environ[var] for ns,var in (
 ('maimi-production','MAIMI_CHAT_NAMESPACE_UID'),
 ('maimi-production-execution','MAIMI_EXECUTION_NAMESPACE_UID'))}
SERVER=os.environ['MAIMI_NFS_SERVER']
EXPORT=os.environ['MAIMI_NFS_EXPORT']
ROOT=Path('/owners')
UUID=re.compile('[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}')
HEALTH=Path('/tmp/maimi-nfs-health.json')

def need(value,code):
 if not value:raise ValueError(code)

def descriptor(pvc):
 m=pvc.get('metadata',{});s=pvc.get('spec',{});ns=m.get('namespace');labels=m.get('labels',{})
 owner=labels.get(PREFIX+'owner','');uid=m.get('uid','')
 need(ns in INSTANCES and UUID.fullmatch(uid) and re.fullmatch('[a-f0-9]{32}',owner),'CLAIM_IDENTITY')
 need(m.get('name')=='mmw-'+owner+'-files' and labels.get(PREFIX+'instance')==INSTANCES[ns]
      and not m.get('deletionTimestamp') and not m.get('ownerReferences'),'CLAIM_OWNER')
 need(m.get('annotations',{}).get('nfs.io/storage-path')=='owners/'+owner+'/workspace','CLAIM_PATH')
 need(s.get('storageClassName')==SC and s.get('accessModes')==['ReadWriteMany']
      and s.get('volumeMode','Filesystem')=='Filesystem' and s.get('resources',{}).get('requests',{}).get('storage')=='5Gi'
      and not s.get('dataSource') and not s.get('dataSourceRef') and not s.get('selector'),'CLAIM_SHAPE')
 name='maimi-nfs-'+uid
 need(s.get('volumeName','') in ('',name),'CLAIM_OTHER_VOLUME')
 return {'namespace':ns,'name':m['name'],'uid':uid,'owner':owner,'pv_name':name}

def desired(d):
 return {'apiVersion':'v1','kind':'PersistentVolume','metadata':{'name':d['pv_name'],
  'labels':{PREFIX+'environment':'production',PREFIX+'owner':d['owner'],PREFIX+'storage':'owner-nfs-r96'},
  'annotations':{'pv.kubernetes.io/provisioned-by':PROVISIONER}},
  'spec':{'capacity':{'storage':'5Gi'},'accessModes':['ReadWriteMany'],'volumeMode':'Filesystem',
  'persistentVolumeReclaimPolicy':'Retain','storageClassName':SC,'mountOptions':['vers=3','hard','timeo=600','retrans=2'],
  'claimRef':{'apiVersion':'v1','kind':'PersistentVolumeClaim','namespace':d['namespace'],'name':d['name'],'uid':d['uid']},
  'nfs':{'server':SERVER,'path':EXPORT+'/'+d['owner']+'/workspace','readOnly':False}}}

def verify_pv(value,d):
 want=desired(d);m=value.get('metadata',{});s=value.get('spec',{})
 need(m.get('name')==d['pv_name'] and UUID.fullmatch(m.get('uid','')) and not m.get('deletionTimestamp'),'PV_IDENTITY')
 need(m.get('annotations',{}).get('pv.kubernetes.io/provisioned-by')==PROVISIONER,'PV_PROVISIONER')
 for key,val in want['metadata']['labels'].items():need(m.get('labels',{}).get(key)==val,'PV_LABEL')
 for key,val in want['spec'].items():
  if key=='nfs':need(s.get(key)==val or s.get(key)=={k:v for k,v in val.items() if k!='readOnly'},'PV_NFS_PATH')
  elif key=='claimRef':need(all(s.get(key,{}).get(k)==v for k,v in val.items()),'PV_CLAIM_UID')
  else:need(s.get(key)==val,'PV_POLICY')
 need(set(s)<=set(want['spec']),'PV_EXTRA_SOURCE')
 return m['uid']

class API:
 def __init__(self):
  self.root='https://'+os.environ['KUBERNETES_SERVICE_HOST']+':'+os.environ.get('KUBERNETES_SERVICE_PORT_HTTPS','443')
  self.ca='/var/run/secrets/kubernetes.io/serviceaccount/ca.crt'
  self.token=Path('/var/run/secrets/kubernetes.io/serviceaccount/token')
  self.opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=self.ca)))
 def call(self,method,path,body=None):
  need(method in ('GET','POST'),'API_METHOD')
  if method=='POST':need(path=='/api/v1/persistentvolumes','API_POST_PATH')
  else:
   parsed=urllib.parse.urlsplit(path)
   paths=['/apis/storage.k8s.io/v1/storageclasses/'+SC]+['/api/v1/namespaces/'+n for n in INSTANCES]
   valid=parsed.path in paths or bool(re.fullmatch('/api/v1/persistentvolumes/maimi-nfs-'+UUID.pattern,parsed.path))
   for ns in INSTANCES:
    base='/api/v1/namespaces/'+ns+'/persistentvolumeclaims'
    valid=valid or parsed.path==base or bool(re.fullmatch(re.escape(base)+'/mmw-[a-f0-9]{32}-files',parsed.path))
   need(valid,'API_GET_PATH')
  token=self.token.read_text().strip();need(token and len(token)<32768 and not any(c.isspace() for c in token),'API_TOKEN')
  req=urllib.request.Request(self.root+path,data=None if body is None else json.dumps(body).encode(),method=method,
   headers={'Authorization':'Bearer '+token,'Content-Type':'application/json','Accept':'application/json'})
  try:response=self.opener.open(req,timeout=5)
  except urllib.error.HTTPError as e:response=e
  with response:
   status=response.status;data=response.read(2097153)
  need(len(data)<=2097152,'API_SIZE')
  return status,json.loads(data) if status in (200,201) else None

class Owners:
 def __init__(self,path=ROOT,check_mount=True):
  self.path=Path(path)
  if check_mount:
   lines=Path('/proc/self/mountinfo').read_text().splitlines();seen=False
   for line in lines:
    head,sep,tail=line.partition(' - ')
    if head.split()[4]==str(self.path):
     fields=tail.split();seen=fields[0] in ('nfs','nfs4') and fields[1]==SERVER+':'+EXPORT
   need(seen,'NFS_MOUNT_IDENTITY')
  self.fd=os.open(self.path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
  s=os.fstat(self.fd);need(s.st_uid==s.st_gid==1000 and stat.S_IMODE(s.st_mode)==0o750,'OWNERS_ROOT_PERMISSIONS')
  self.identity=(s.st_dev,s.st_ino)
 def close(self):os.close(self.fd)
 def ensure(self,owner):
  need(re.fullmatch('[a-f0-9]{32}',owner),'DIRECTORY_OWNER')
  current=self.path.lstat();need((current.st_dev,current.st_ino)==self.identity and stat.S_ISDIR(current.st_mode),'ROOT_REPLACED')
  parent=self.fd;opened=[]
  try:
   for name in (owner,'workspace'):
    try:os.mkdir(name,0o700,dir_fd=parent)
    except FileExistsError:pass
    fd=os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent);opened.append(fd)
    s=os.fstat(fd);need(s.st_uid==s.st_gid==1000 and stat.S_IMODE(s.st_mode)==0o700,'OWNER_DIRECTORY_PERMISSIONS')
    parent=fd
   return True
  finally:
   for fd in reversed(opened):os.close(fd)

def get(api,path):
 status,value=api.call('GET',path);need(status==200,'API_READ');return value

def qualify(api):
 sc=get(api,'/apis/storage.k8s.io/v1/storageclasses/'+SC)
 need(sc.get('provisioner')==PROVISIONER and sc.get('reclaimPolicy')=='Retain'
      and sc.get('volumeBindingMode')=='Immediate' and not sc['metadata'].get('deletionTimestamp'),'STORAGE_CLASS')
 for ns,uid in NS_UIDS.items():
  value=get(api,'/api/v1/namespaces/'+ns);need(value['metadata']['uid']==uid and not value['metadata'].get('deletionTimestamp'),'NAMESPACE_IDENTITY')

def reconcile(api,owners,value):
 d=descriptor(value);path='/api/v1/namespaces/'+d['namespace']+'/persistentvolumeclaims/'+d['name']
 need(descriptor(get(api,path))==d,'CLAIM_CHANGED')
 owners.ensure(d['owner'])
 status,pv=api.call('GET','/api/v1/persistentvolumes/'+d['pv_name'])
 if status==404:
  status,pv=api.call('POST','/api/v1/persistentvolumes',desired(d))
  # Conflict or an uncertain POST can only be adopted through exact UID/path validation.
  if status==409:status,pv=api.call('GET','/api/v1/persistentvolumes/'+d['pv_name'])
 need(status in (200,201),'PV_CREATE_UNCONFIRMED');verify_pv(pv,d)
 need(descriptor(get(api,path))==d,'CLAIM_CHANGED_AFTER_BIND')

PROGRESS=Path('/tmp/maimi-nfs-progress')
last_progress=None

def note_progress():
 global last_progress
 now=time.monotonic()
 if last_progress is not None and now-last_progress<8:
  return
 temp=PROGRESS.with_suffix('.tmp')
 temp.write_text(str(now))
 os.replace(temp,PROGRESS)
 last_progress=now

def alive():
 try:
  age=time.monotonic()-float(PROGRESS.read_text())
  return 0<=age<90
 except (OSError,ValueError):return False

def cycle(api,owners):
 note_progress()
 qualify(api);processed=0;failures=0
 for ns,instance in INSTANCES.items():
  cursor='';total=0
  while True:
   query={'limit':'200','labelSelector':PREFIX+'instance='+instance}
   if cursor:query['continue']=cursor
   values=get(api,'/api/v1/namespaces/'+ns+'/persistentvolumeclaims?'+urllib.parse.urlencode(query))
   total+=len(values['items']);need(total<=10000,'CLAIM_LIST_LIMIT')
   for value in values['items']:
    note_progress()
    if value.get('spec',{}).get('storageClassName')!=SC or value['metadata'].get('deletionTimestamp'):continue
    if value.get('status',{}).get('phase')=='Bound':continue
    try:reconcile(api,owners,value);processed+=1
    except Exception:failures+=1
   cursor=values.get('metadata',{}).get('continue','')
   if not cursor:break
 return processed,failures

def write_health(ready,processed=0,failures=0):
 value={'ready':ready,'timestamp':time.time(),'processed':processed,'failures':failures}
 tmp=HEALTH.with_suffix('.tmp');tmp.write_text(json.dumps(value));os.replace(tmp,HEALTH)

def health():
 try:
  value=json.loads(HEALTH.read_text());return value['ready'] is True and 0<=time.time()-value['timestamp']<30
 except Exception:return False

def main():
 need(len(set(NS_UIDS.values()))==2 and all(UUID.fullmatch(uid) for uid in NS_UIDS.values()),'PROVISIONER_NAMESPACE_PINS')
 need(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]*',SERVER) and len(SERVER)<=253,'PROVISIONER_NFS_SERVER')
 need(EXPORT.startswith('/') and all(re.fullmatch(r'[A-Za-z0-9_.-]+',part) and part not in ('.','..')
      for part in EXPORT[1:].split('/')),'PROVISIONER_NFS_EXPORT')
 need(os.geteuid()==1000,'PROVISIONER_UID');os.umask(0o077)
 api=API();owners=Owners()
 while True:
  try:
   count,failed=cycle(api,owners);write_health(failed==0,count,failed)
  except Exception:write_health(False,0,1)
  time.sleep(2)

if __name__=='__main__':
 import sys
 if sys.argv[1:]==['--live']:sys.exit(0 if alive() else 1)
 if sys.argv[1:]==['--health']:sys.exit(0 if health() else 1)
 main()
