"""Content-free outcome telemetry for the attachment path and workspace entry."""
import json
import logging
import secrets
import time

NATIVE = '/api/session/uploadFileBinary'
ROUTES = {NATIVE: 'upload', '/v1/personal-cloud/native'+NATIVE: 'upload',
          '/v1/personal-cloud/open': 'open', '/internal/storage/native/files': 'put',
          '/internal/storage/native/resolve': 'resolve'}
CODES = frozenset(('personal_cloud_task_busy','personal_cloud_owner_busy','personal_cloud_worker_unavailable',
                   'personal_cloud_unavailable','personal_cloud_native_unavailable','personal_cloud_upload_still_encrypted',
                   'personal_cloud_catalog_invalid','storage_reference_unmanaged_or_expired','storage_authentication_required',
                   'storage_owner_quota_exceeded','storage_root_unavailable','storage_nfs_mount_required',
                   'storage_temporarily_unavailable','gateway/internal','session/not-found','session/attachment-invalid',
                   'personal_cloud_identity_changed','personal_cloud_open_required','authentication required'))
LOG = logging.getLogger('megmeet.path-check')

def outcome(raw, status, group):
    result = None
    try:
        result=json.loads(raw)
    except (ValueError, UnicodeError, RecursionError):
        pass
    if not isinstance(result,dict):
        return 'unclassified'
    error=result.get('error')
    if status<400 and (group!='upload' or result.get('ok') is True):
        return 'accepted'
    detail=result.get('detail') if not isinstance(error,dict) else error.get('code')
    code=detail if isinstance(detail,str) and detail in CODES else 'unclassified'
    message=error.get('message') if isinstance(error,dict) else None
    if isinstance(message,str):
        for needle,label in [('云端文件不可用','storage-bridge'),('attachment cache','attachment-cache'),
                             ('not attached','session-not-attached'),('ENOENT','missing-path'),
                             ('EACCES','permission'),('read-only','readonly'),('not found','not-found')]:
            if needle.lower() in message.lower():
                return code+'.'+label
    return code

class PathCheck:
    def __init__(self,app):
        self.app=app
        self.period=0
        self.events=0

    async def __call__(self,scope,receive,send):
        group=ROUTES.get(scope.get('path')) if scope['type']=='http' and scope.get('method')=='POST' else None
        if group is None:
            return await self.app(scope,receive,send)
        check=secrets.token_hex(6)
        started=time.monotonic()
        status=0
        bounded=bytearray()
        oversized=False
        completed=False
        async def observe(event):
            nonlocal status,oversized,completed
            if event['type']=='http.response.start':
                status=event['status']
                event={**event,'headers':[*event.get('headers',[]),(b'x-maimi-check',check.encode())]}
            elif event['type']=='http.response.body':
                part=event.get('body',b'')
                if not oversized and (status>=400 or group=='upload'):
                    if len(bounded)+len(part)<=8192:bounded.extend(part)
                    else:
                        oversized=True
                        bounded.clear()
                completed=not event.get('more_body',False)
            await send(event)
        try:
            await self.app(scope,receive,observe)
        finally:
            now=time.monotonic()
            if now-self.period>=60:
                self.period=now
                self.events=0
            if self.events<100:
                self.events+=1
                why=('large' if oversized else outcome(bounded,status,group)) if status>=400 or group=='upload' else 'accepted'
                LOG.warning('MAIMI_PATH_CHECK route=%s check=%s status=%d ms=%d complete=%d result=%s',
                            group,check,status,round(1000*(now-started)),int(completed),why)
