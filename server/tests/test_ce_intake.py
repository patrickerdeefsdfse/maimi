"""CE correction intake. Only synthetic identities, files and local ASGI."""
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch
from zipfile import ZipFile

import httpx
from fastapi import FastAPI

from app import ce_board, ce_intake, ce_store, materials, materials_identity as identity, materials_store as store


PERSON, MANAGER, ADMIN, SECOND, PEER = (f"M{n:08}" for n in range(1, 6))
PREFIX = "/maimi/ai/ce/api/"
PDF = b"%PDF-1.7\nsynthetic\n%%EOF\n"
PROTECTED = b"%TSD-Header-###%synthetic"


def write(path, obj):
    if path.exists():
        path.chmod(0o600)
    path.write_text(json.dumps(obj), encoding="utf8")
    path.chmod(0o400)


def descriptor(name, data):
    blocks = (data[n:n+store.CHUNK] for n in range(0, len(data), store.CHUNK))
    signature = sha256("".join(sha256(block).hexdigest() for block in blocks).encode("ascii")).hexdigest()
    return dict(name=name, size=len(data), kind=name.rsplit(".", 1)[-1].lower(), signature=signature)


def archive(entries):
    buffer = BytesIO()
    with ZipFile(buffer, "w") as zipped:
        for key, data in entries.items():
            zipped.writestr(key, data)
    return buffer.getvalue()


class CeIntakeTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        base = Path(self.enterContext(TemporaryDirectory())).resolve()
        library, access, board = base / "library", base / "iam", base / "board"
        for directory in (library, library / "objects", access, board):
            directory.mkdir(mode=0o700)
        self.enterContext(patch.dict(os.environ, AUTH_MODE="iam_direct", IAM_IDENTITY_MODE="sso_tokenkey"))
        self.enterContext(patch.object(identity, "ROSTER", access / "members.json"))
        self.enterContext(patch.object(ce_store, "ROOT", board))
        self.enterContext(patch.object(ce_store, "_index", None))
        self.enterContext(patch.object(store, "ROOT", library))
        self.enterContext(patch.object(store.shutil, "disk_usage", return_value=SimpleNamespace(free=64*1024**3)))
        lock = Lock()
        self.enterContext(patch.object(store, "locked", lambda: lock))
        write(access / "ce.json", {"manager": MANAGER})
        write(board / "admins.json", {"admins": [ADMIN, SECOND]})
        write(board / "access.json", {"version": 1, "revision": 1, "users": {
            PEER: dict(role="read", attachments=True, disabled=False)}})
        row = dict(id=8, revision=1, created="", due="", reminder="", values=["", "示例编码"] + [""] * 142)
        write(board / "board.json", dict(version=1, revision=1, settingsRevision=1, headers=[""] * 144,
                                         rows=[row], announcement=""))
        write(board / "attachments.json", {"version": 1, "files": []})
        self.live = {p: p.read_bytes() for p in board.glob("*.json")}
        self.legacy = dict(kind="board", id=store.uid(), object=store.uid(), owner=ADMIN, size=4,
                           name="旧版.zip", updated=store.now(), sha256="1"*64)
        write(library / "state.json", dict(folders=[], uploads=[], files=[self.legacy]))
        app = FastAPI()
        for api in (materials, ce_board, ce_intake):
            app.include_router(api.router)

        @app.middleware("http")
        async def fixture(request, call_next):
            user = request.headers.get("test-user")
            if user:
                request.state.user = dict(user_no=user, account_no=user, auth_provider="iam_direct")
            return await call_next(request)

        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="https://ce.invalid" + PREFIX))

    async def request(self, action="catalog", user=ADMIN, status=200, **kwargs):
        headers = {"test-user": user} if user else {}
        method = "GET" if action == "catalog" or action.startswith("download/") else "POST"
        if method == "POST":
            headers["X-Maimi-Materials"] = "1"
        response = await self.client.request(method, "intake/" + action, headers=headers, **kwargs)
        self.assertEqual(response.status_code, status, response.content[:150])
        if status == 200:
            self.assertIn("no-store", response.headers["cache-control"])
            if action.startswith("download/"):
                self.assertIn("attachment", response.headers["content-disposition"])
                self.assertEqual(int(response.headers["content-length"]), len(response.content))
                return response.content
        return response.json()

    async def submit(self, name, data, user=ADMIN):
        ticket = await self.request("upload", user, json=descriptor(name, data))
        key = ticket["upload"]
        self.assertEqual(ticket["chunk"], 524288)
        for start in range(ticket["offset"], len(data), store.CHUNK):
            block = data[start:start+store.CHUNK]
            step = await self.request(f"chunk/{key}/{start // store.CHUNK}", user, content=block)
            self.assertEqual(step["offset"], start+len(block))
        result = await self.request("finish/" + key, user)
        self.assertEqual(result["sha256"], sha256(data).hexdigest())
        return result["id"]

    async def test_only_three_intake_identities_and_no_old_routes(self):
        await self.request(user=None, status=401)
        for user in (PERSON, PEER):
            await self.request(user=user, status=403)
            await self.request("upload", user, 403, json=descriptor("更正.pdf", PDF))
        for user in (MANAGER, ADMIN, SECOND):
            self.assertEqual(await self.request(user=user), dict(files=[], pending=[]))
            await self.request("download/" + self.legacy["id"], user, 404)
        self.assertEqual((await self.client.post("upload")).status_code, 404)
        self.assertEqual((await self.client.get("catalog")).status_code, 404)

    async def test_submissions_private_and_no_published_artifact_changes(self):
        key = await self.submit("更正 文件.PDF", PDF)
        second = await self.submit("更正 文件.PDF", PROTECTED)
        self.assertNotEqual(key, second)
        self.assertEqual(await self.request("download/" + key), PDF)
        self.assertEqual(await self.request("download/" + second, MANAGER), PROTECTED)
        self.assertEqual((await self.request(user=SECOND))["files"], [])
        for method in ("check", "download"):
            await self.request(f"{method}/{key}", SECOND, 404)
        self.assertFalse((await self.request(user=MANAGER))["files"][0]["mine"])
        self.assertTrue((await self.request())["files"][0]["mine"])
        self.assertEqual(store.catalog(store.load(), materials.Actor(ADMIN))["files"], [])
        self.assertEqual(store.load()["files"][0], self.legacy)
        for path, before in self.live.items():
            self.assertEqual(path.read_bytes(), before)

    async def test_changed_original_is_not_returned_with_wrong_digest(self):
        key = await self.submit("更正.pdf", PDF)
        row = store.find(store.load()["files"], key)
        path = store.object_path(row["object"])
        path.chmod(0o600)
        path.write_bytes(b"X" * len(PDF))
        path.chmod(0o400)
        await self.request("download/" + key, status=503)

    async def test_resume_replay_retry_and_complete_once(self):
        data = PDF + b"z" * store.CHUNK
        meta = descriptor("大文件.pdf", data)
        ticket = await self.request("upload", json=meta)
        key = ticket["upload"]
        await self.request(f"chunk/{key}/1", status=409, content=data[store.CHUNK:])
        for _ in range(2):
            await self.request(f"chunk/{key}/0", content=data[:store.CHUNK])
        await self.request("finish/" + key, status=409)
        resumed = await self.request("upload", json=meta)
        self.assertEqual((resumed["upload"], resumed["offset"]), (key, store.CHUNK))
        ident = await self.submit(meta["name"], data)
        self.assertEqual((await self.request("finish/" + key))["id"], ident)
        self.assertEqual(await self.submit(meta["name"], data), ident)
        self.assertEqual(len((await self.request())["files"]), 1)
        self.assertEqual(await self.request("download/" + ident, MANAGER), data)

    async def test_mismatch_can_be_cancelled_only_by_submitter(self):
        ticket = await self.request("upload", json=descriptor("更正.pdf", PDF))
        key = ticket["upload"]
        await self.request(f"chunk/{key}/0", content=b"0"*len(PDF))
        await self.request("finish/" + key, status=409)
        self.assertFalse((await self.request())["files"])
        self.assertFalse((await self.request(user=MANAGER))["pending"])
        await self.request("cancel/" + key, MANAGER, 404)
        await self.request("cancel/" + key)
        self.assertFalse((await self.request())["pending"])
        self.assertFalse(store.object_path(key).exists())

    async def test_actual_check_is_private_aggregate_only_and_preserves_original(self):
        data = archive({"示例.pdf": PDF, "合成.pdf": PROTECTED, "空白.pdf": b""})
        ident = await self.submit("补交包.zip", data)
        self.assertIsNone((await self.request())["files"][0]["check"])
        result = await self.request("check/" + ident, MANAGER)
        self.assertEqual((result["status"], result["total"], result["pdf"], result["protected"],
                          result["incomplete"]), ("mixed", 3, 1, 1, 1))
        self.assertNotIn("示例.pdf", json.dumps(result, ensure_ascii=False))
        self.assertEqual((await self.request())["files"][0]["check"], result)
        self.assertEqual(await self.request("download/" + ident), data)

    async def test_single_pdf_protected_incomplete_and_excel_structure(self):
        xlsx = archive({"[Content_Types].xml": b"x", "xl/workbook.xml": b"x", "xl/worksheets/sheet1.xml": b"x"})
        for name, data, status in (("文档.pdf", PDF, "recognized"), ("更正.pdf", PROTECTED, "protected"),
                                   ("半份.pdf", b"%PDF-1.7", "incomplete"), ("清单.xlsx", xlsx, "recognized")):
            ident = await self.submit(name, data, SECOND)
            self.assertEqual((await self.request("check/" + ident, SECOND))["status"], status)
        self.assertEqual(len((await self.request(user=MANAGER))["files"]), 4)
        self.assertEqual((await self.request())["files"], [])

    async def test_admission_boundaries_without_allocating_a_large_file(self):
        for ext, cap in (("zip", 4096), ("pdf", 512), ("xlsx", 512)):
            meta = descriptor("补交." + ext, b"x")
            for n in (0, cap*store.MIB+1):
                await self.request("upload", status=413, json=dict(meta, size=n))
            ticket = await self.request("upload", json=dict(meta, size=cap*store.MIB))
            self.assertEqual(ticket["offset"], 0)
            await self.request("cancel/" + ticket["upload"])
        await self.request("upload", status=400, json=descriptor("文件.docx", PDF))

    async def test_disabled_admin_and_changed_grant_during_inspection(self):
        ident = await self.submit("更正.pdf", PDF)
        inspect = ce_intake.inspect
        def disable(path, kind):
            result = inspect(path, kind)
            write(ce_store.ROOT / "access.json", dict(version=1, revision=2, users={
                ADMIN: dict(role="edit", attachments=False, disabled=True)}))
            return result
        with patch.object(ce_intake, "inspect", side_effect=disable):
            await self.request("check/" + ident, status=403)
        await self.request(user=ADMIN, status=403)
        self.assertIsNone((await self.request(user=MANAGER))["files"][0]["check"])
