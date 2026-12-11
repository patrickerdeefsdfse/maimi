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
BAKED_COMPANY = (324440, 'd8bb4bd7a987c09269c5f03b1c8c36d903d0d189d32e31b24de978786d3ed17f')
PREVIOUS_COMPANY = (324087, '22165b709c965e6ca08b8cec22b5f40baf7a2cdd04a47986b350415913c4cb64')
EARLIER_COMPANY = (323570, 'f44c39f25eb61af91dabe58a5214429dbb4f430470d0de1a8ea9edaa32985c58')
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
        name = next(iter(modules))
        pins = (PUBLIC_ASSETS[name], PREVIOUS_COMPANY, EARLIER_COMPANY) if name == COMPANY_FILE else (PUBLIC_ASSETS[name],)
        if any(len(body) == size for size, _ in pins):
            digest = hashlib.sha256(body).hexdigest()
            if (len(body), digest) in pins:
                return body, 'W/"' + digest + '"'
    return body, None
