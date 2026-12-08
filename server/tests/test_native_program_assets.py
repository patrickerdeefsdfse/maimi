import hashlib
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from app import native_program_assets as assets
from app import personal_cloud as cloud
from app.iam_oauth import IAMFailure


class ScriptResponse:
    status_code = 200
    headers = {"content-type": "application/javascript"}

    def __init__(self, data):
        self.data = data

    async def aiter_raw(self):
        yield self.data


class NativeAssetTests(IsolatedAsyncioTestCase):
    async def test_unknown_company_bundle_passes_through_without_caching(self):
        source = b'window.__ModuleLoader__.load({\n  id: "@megmeet/dsh-company-ui",\n// new worker'
        query = "?" + assets.COMPANY_FILE + ",@employee/custom/client.js&rev=123456789abc"
        plan = assets.native_program_plan("GET", "/plugins/", query, {})
        validate = AsyncMock()
        result = await cloud.native_program_response(ScriptResponse(source), validate, plan,
                                                     dict(cloud.HEADERS), {"if-none-match": "*"})
        self.assertEqual(result.body, source)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.headers["cache-control"], "no-store")
        self.assertNotIn("etag", result.headers)
        validate.assert_awaited_once()

    async def test_conditional_download_revalidates_the_employee(self):
        source = b"known build"
        digest = hashlib.sha256(source).hexdigest()
        plan = {assets.COMPANY_FILE}
        with patch.dict(assets.PUBLIC_ASSETS, {assets.COMPANY_FILE: (len(source), digest)}):
            req = {"if-none-match": 'W/"'+digest+'"'}
            validate = AsyncMock()
            result = await cloud.native_program_response(ScriptResponse(source), validate, plan, dict(cloud.HEADERS), req)
            self.assertEqual(result.status_code, 304)
            validate.assert_awaited_once()
            expired = AsyncMock(side_effect=IAMFailure(401, "authentication_required"))
            with self.assertRaises(IAMFailure):
                await cloud.native_program_response(ScriptResponse(source), expired, plan, dict(cloud.HEADERS), req)
