"""Validate browser assets and serve the current company UI on retained hosts."""
from dataclasses import dataclass
import hashlib
from functools import lru_cache
import json
from pathlib import Path
import re
import time

from .iam_oauth import IAMFailure

COMPANY_FILE = '@megmeet/dsh-company-ui/client.js'
SETTINGS_FILE = '@deepseek-ai/dsh-client-ui-settings-general/client.js'
MAX_BUNDLE_BYTES = 16 * 1024 * 1024
COMBO = re.compile(r'\?(?P<files>(?:@[a-z0-9_.-]+/)?[a-z0-9_.-]+/client\.js'
                   r'(?:,(?:@[a-z0-9_.-]+/)?[a-z0-9_.-]+/client\.js)*)&rev=[a-f0-9]{12}\Z')
BAKED_COMPANY = (331471, '2457968d68f3af4843892355ef0c50bc2aaf551f11d5c33ef3c2e28bf208edc1')
WEB201_COMPANY = (323735, '940b1b2dfaa5a62511dd6e403bee1446fc405172ad8c682b7ed687371922c948')
WEB195_COMPANY = (318524, 'cc5f2361aea7a023dbaf95e787ce52008536eb906a7db948de71a41812755745')
WEB187_COMPANY = (318529, '72faf754d94377ffe60be3a2709dadb292fd68ec5fdd73504b00a9e8b1569f41')
WEB171_COMPANY = (312411, '0593703686fa7e4c8fb99a4bae3397c338f9df604866c644b3df9d9d3e46a88f')
WEB170_COMPANY = (304598, '61b12a9bc821680bb9227bfdc1ca5ae0737c4eadc288b32dc133b2ee5d1614bd')
RC5_COMPANY = (671714, '970f176fbbe58513c0a623e6cf12e5930d2f7aec0265082af627b351807079c3')
RC4_COMPANY = (324440, 'd8bb4bd7a987c09269c5f03b1c8c36d903d0d189d32e31b24de978786d3ed17f')
PREVIOUS_COMPANY = (324087, '22165b709c965e6ca08b8cec22b5f40baf7a2cdd04a47986b350415913c4cb64')
EARLIER_COMPANY = (323570, 'f44c39f25eb61af91dabe58a5214429dbb4f430470d0de1a8ea9edaa32985c58')
BAKED_SETTINGS = (102048, 'f44306fb87d9f01127362ddb57273e6212bc86d8278313156a90e40de9a39f50')
PREVIOUS_SETTINGS = (102080, 'd94ce8a045e78f05cb7f0844c0e9d9b7dbd65d54d7c5276c674538d76753d6f4')
EARLIER_SETTINGS = (102140, '80a81e9d383c4c67f670123deb0c0d90a317e9b0e675958a3e5766a5d51c592a')
PUBLIC_ASSETS = {COMPANY_FILE: BAKED_COMPANY, SETTINGS_FILE: BAKED_SETTINGS}
# The RC4/RC5 single-module loader also uses the combo URL. The segment
# includes its separator, and its revision-specific trailer is checked below.
SINGLE_SEGMENTS = {
    COMPANY_FILE: (
        (331473, '4b6a68c2a352cba67a8a6b7d78a8b8decec4a3335c16ee28d3d6b32a3b34ddf9'),  # Current web client
        (323737, '5b2229451e17a828dbfa48fa64216bb1bd64a03c1aef4005b93e3726c6fcda44'),  # Gateway 201
        (318526, 'ca7c180f6e0e7c384db54b0d9b8cac63d054cf3e931a15bc352a7ba7ca7a2f31'),  # Gateway 195
        (318531, '37fa3df21d7323a03e9a204eb250cdc9d1e012de7d9c90f51b7d844da1394710'),  # Gateway 187
        (312413, '4311df6857acee4df2bc9789116e19053e12ba7226f07ebc98ac157d33fdefb5'),  # Gateway 171
        (304600, '8eb81e8d8467096fa7bd80c39c6c7253226e6e77d339b374a4ce6cac150b3d6c'),  # Gateway 170
        (324442, 'ca74ba94faf998a32dd7d24d870dbcfe8d2a822510f743f1f06a90551bb3a1cf'),
        (671716, '37ba6e047da7ccae2d613fa989166b9b8d9e2e7053266de2ef358c23fdb922ae'),
    ),
    SETTINGS_FILE: (
        (102048, '3b827b9b810bb574ed624d3c529f950b321cebcd45d95be6dd8fecbff65d6d98'),
        (102048, 'e5eafd5b5cfb47e3d570b7c28825453cc74c7f98ad32973b81fd223666a39a38'),
    ),
}


# DSH derives revisions from file metadata. Validate the complete ordered
# program and reconstruct the map reference for the requesting worker.
def _batch_pins(path):
    batches = {}
    try:
        for release in json.loads(path.read_bytes()).values():
            for key, (size, digest) in release.items():
                if (not re.fullmatch(r"[a-f0-9]{64}", key) or type(size) is not int
                        or not 0 < size < MAX_BUNDLE_BYTES or not re.fullmatch(r"[a-f0-9]{64}", digest)):
                    return {}
                batches.setdefault(key, set()).add((size, digest))
    except (OSError, ValueError, AttributeError, TypeError, RecursionError):
        return {}
    return batches


BATCHES = _batch_pins(Path(__file__).with_name("native-batches.json"))

# The 0.4 loader has a different order. Check the full batch both before
# and after patching the company segment at its version-specific offset.
_RC4_FIRST = (3872961, 'c3a87854e327bf9b59a1af2077f5f457ae37f911e4b2fc51e8279992d00f6fdc')
_RC5_FIRST = (4220235, 'bdd78a0d51fd6eae26a4c66f6ee1a69097a8cb14c1507b19af74da3fee44a4ea')
_WEB170_FIRST = (3853119, 'cc75bec1942c0217863f5f9d060a66ac7dcff0294f949ada3d777b114306591e')
_WEB171_FIRST = (3860932, 'ff5eaf9cef05f5b987afbff09963113dc95f71e7e9d865b1905de369ccf4e20e')
_WEB187_FIRST = (3867050, '22a1e397b6466152ac31e1f2f187153ca9eb02cca7dd2bec7da9d25db8eaea95')
_WEB195_FIRST = (3867045, 'a97d9cabf2280dda69e29655722d49defd344035e98bffd59f4cfc93843c79b3')
_WEB201_FIRST = (3872256, '2bcabbc5abebddff199ff52dff67e9dffaace29b25a54c8ae5376ce0e92219d7')
_WEB_FIRST = (3879992, '5b4b1dfbf3d55a695f8f8efbf70b399f048644049dfc3c5df24e7015b3f0b692')
_RC402_FIRST = (4081337, '0f12bc693b5e39c3672d6e7f870527cb321c5b7f32d8f70d113b789a0a373ed1')
_RC402_WEB195_FIRST = (4081332, '1cb87be8beb21139caef84268f118212b24aa089ab12b4e5160c0d7d0e7ced31')
_RC402_WEB201_FIRST = (4086543, '45d3ce290634c9d8d1da10d613d1dea6e7c1e9193957a21e867517b726254174')
_RC402_WEB_FIRST = (4094279, 'aa88dc224be762f027025dc2a9c9a6ba56a719b5c86dba3ab4e12bcb04b1dcf5')
_COMPANY_ROLLOVER = {
    _RC402_WEB201_FIRST: (959267, _RC402_WEB_FIRST, WEB201_COMPANY),
    _WEB201_FIRST: (850240, _WEB_FIRST, WEB201_COMPANY),
    _RC402_WEB195_FIRST: (959267, _RC402_WEB_FIRST, WEB195_COMPANY),
    _WEB195_FIRST: (850240, _WEB_FIRST, WEB195_COMPANY),
    _RC402_FIRST: (959267, _RC402_WEB_FIRST, WEB187_COMPANY),
    _WEB187_FIRST: (850240, _WEB_FIRST, WEB187_COMPANY),
    _WEB170_FIRST: (850240, _WEB_FIRST, WEB170_COMPANY),
    _WEB171_FIRST: (850240, _WEB_FIRST, WEB171_COMPANY),
    _RC4_FIRST: (850240, _WEB_FIRST, RC4_COMPANY),
    _RC5_FIRST: (850240, _WEB_FIRST, RC5_COMPANY),
    SINGLE_SEGMENTS[COMPANY_FILE][1]: (0, SINGLE_SEGMENTS[COMPANY_FILE][0], WEB201_COMPANY),
    SINGLE_SEGMENTS[COMPANY_FILE][2]: (0, SINGLE_SEGMENTS[COMPANY_FILE][0], WEB195_COMPANY),
    SINGLE_SEGMENTS[COMPANY_FILE][3]: (0, SINGLE_SEGMENTS[COMPANY_FILE][0], WEB187_COMPANY),
    SINGLE_SEGMENTS[COMPANY_FILE][4]: (0, SINGLE_SEGMENTS[COMPANY_FILE][0], WEB171_COMPANY),
    SINGLE_SEGMENTS[COMPANY_FILE][5]: (0, SINGLE_SEGMENTS[COMPANY_FILE][0], WEB170_COMPANY),
    SINGLE_SEGMENTS[COMPANY_FILE][6]: (0, SINGLE_SEGMENTS[COMPANY_FILE][0], RC4_COMPANY),
    SINGLE_SEGMENTS[COMPANY_FILE][7]: (0, SINGLE_SEGMENTS[COMPANY_FILE][0], RC5_COMPANY),
}


@lru_cache(maxsize=1)
def _company_ui():
    # Use the reviewed portal build shared by both chat images. Keep the
    # original verified representation on deployments without this artifact.
    try:
        program = Path(__file__).with_name('company-ui-rc5.js').read_bytes()
    except OSError:
        return None
    return program if (len(program), hashlib.sha256(program).hexdigest()) == BAKED_COMPANY else None


@dataclass(frozen=True)
class ProgramBatch:
    pins: frozenset
    trailer: bytes

    def etag(self, body):
        size = len(body) - len(self.trailer)
        if size <= 0 or not body.endswith(self.trailer):
            return None
        state = hashlib.sha256(memoryview(body)[:size])
        if (size, state.hexdigest()) not in self.pins:
            return None
        state.update(self.trailer)
        return 'W/"' + state.hexdigest() + '"'

    def representation(self, body):
        """Select the verified forward-compatible batch after lease validation."""
        size = len(body) - len(self.trailer)
        if size > 0 and body.endswith(self.trailer):
            for old, (offset, new, source) in _COMPANY_ROLLOVER.items():
                if size != old[0] or old not in self.pins or new not in self.pins:
                    continue
                view = memoryview(body)
                if hashlib.sha256(view[:size]).hexdigest() != old[1]:
                    return body, None
                end = offset + source[0]
                if hashlib.sha256(view[offset:end]).hexdigest() != source[1]:
                    break
                ui = _company_ui()
                if ui is None:
                    break
                current = b''.join((view[:offset], ui, view[end:]))
                if len(current) - len(self.trailer) != new[0]:
                    break
                # Recheck the complete ordered output including every other
                # module. Keep the requesting host's revision in its trailer.
                tag = self.etag(current)
                if tag is not None:
                    return current, tag
        return body, self.etag(body)


def native_program_plan(method, path, query, headers):
    if method != 'GET':
        return False
    selected = frozenset()
    if path == '/plugins/' and len(query) <= 4096:
        match = COMBO.fullmatch(query)
        if match:
            files = match.group('files').split(',')
            selected = frozenset(files).intersection((COMPANY_FILE, SETTINGS_FILE))
            pins = BATCHES.get(hashlib.sha256(match.group('files').encode('ascii')).hexdigest())
            if not pins and len(files) == 1:
                pins = SINGLE_SEGMENTS.get(files[0])
            if pins:
                maps = ','.join(f + '.map' for f in files)
                trailer = '//# sourceMappingURL=??' + maps + '&rev=' + query[-12:] + '\n'
                selected = ProgramBatch(frozenset(pins), trailer.encode('ascii'))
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
    if isinstance(modules, ProgramBatch):
        return modules.representation(body)
    if len(modules) == 1:
        name = next(iter(modules))
        pins = ((PUBLIC_ASSETS[name], WEB201_COMPANY, WEB195_COMPANY, WEB187_COMPANY, WEB171_COMPANY, WEB170_COMPANY, RC5_COMPANY, RC4_COMPANY, PREVIOUS_COMPANY, EARLIER_COMPANY) if name == COMPANY_FILE
                else (PUBLIC_ASSETS[name], PREVIOUS_SETTINGS, EARLIER_SETTINGS))
        if any(len(body) == size for size, _ in pins):
            digest = hashlib.sha256(body).hexdigest()
            if (len(body), digest) in pins:
                if name == COMPANY_FILE and (len(body), digest) in (WEB201_COMPANY, WEB195_COMPANY, WEB187_COMPANY, WEB171_COMPANY, WEB170_COMPANY, RC4_COMPANY, RC5_COMPANY):
                    ui = _company_ui()
                    if ui is not None:
                        return ui, 'W/"' + BAKED_COMPANY[1] + '"'
                return body, 'W/"' + digest + '"'
    return body, None
