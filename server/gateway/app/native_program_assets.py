"""Validate the browser asset response without rewriting any worker program."""
import hashlib
import re
import time

from .iam_oauth import IAMFailure

COMPANY_FILE = '@megmeet/dsh-company-ui/client.js'
SETTINGS_FILE = '@deepseek-ai/dsh-client-ui-settings-general/client.js'
MAX_BUNDLE_BYTES = 16 * 1024 * 1024
COMBO = re.compile(r'\?(?P<files>(?:@[a-z0-9_.-]+/)?[a-z0-9_.-]+/client\.js'
                   r'(?:,(?:@[a-z0-9_.-]+/)?[a-z0-9_.-]+/client\.js)*)&rev=[a-f0-9]{12}\Z')
BAKED_COMPANY = (323152, '1d20d0aaae2a99f2913c3cbbb36040631986468a803386296591ac769580f26c')
BAKED_SETTINGS = (102140, '80a81e9d383c4c67f670123deb0c0d90a317e9b0e675958a3e5766a5d51c592a')
PUBLIC_ASSETS = {COMPANY_FILE: BAKED_COMPANY, SETTINGS_FILE: BAKED_SETTINGS}


def native_program_plan(method, path, query, headers):
    if method != 'GET':
        return False
    selected = frozenset()
    if path == '/plugins/' and len(query) <= 4096:
        match = COMBO.fullmatch(query)
        if match:
            files = match.group('files').split(',')
            selected = frozenset(files).intersection((COMPANY_FILE, SETTINGS_FILE))
            if selected and (len(files) > 100 or len(set(files)) != len(files)):
                raise IAMFailure(404, 'personal_cloud_connection_asset_invalid')
    elif path in ('/plugins/' + COMPANY_FILE, '/plugins/' + SETTINGS_FILE):
        if re.fullmatch(r'rev=[a-f0-9]{12}', query):
            selected = frozenset((path.removeprefix('/plugins/'),))
    if selected and headers.get('range'):
        raise IAMFailure(404, 'personal_cloud_connection_asset_invalid')
    return selected


async def read_native_program(response, validate, modules):
    mime = response.headers.get("content-type", "").partition(";")[0].strip().lower()
    if (response.status_code != 200 or mime not in ("text/javascript", "application/javascript")
            or response.headers.get("content-encoding", "identity").lower() != "identity"):
        raise IAMFailure(502, "personal_cloud_connection_asset_invalid")
    data = bytearray()
    checked = time.monotonic()
    async for chunk in response.aiter_raw():
        if len(data) + len(chunk) > MAX_BUNDLE_BYTES:
            raise IAMFailure(502, "personal_cloud_connection_asset_invalid")
        data.extend(chunk)
        if time.monotonic() - checked >= 5:
            await validate()
            checked = time.monotonic()
    await validate()
    body = bytes(data)
    if len(modules) == 1:
        size, digest = PUBLIC_ASSETS[next(iter(modules))]
        if len(body) == size and hashlib.sha256(body).hexdigest() == digest:
            return body, 'W/"' + digest + '"'
    return body, None
