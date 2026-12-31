"""Offline materials and CE API checks. No real member, account, storage or lock."""
import contextlib
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch
from zipfile import ZipFile

import httpx
from fastapi import FastAPI

from app import materials, materials_identity as identity, materials_store as store


OWNER, MANAGER, PEER, OTHER = tuple("M" + str(90_000_000 + i) for i in range(1, 5))
LIBRARY = "/maimi/ai/materials/api/"
CE = "/maimi/ai/ce/api/"
BLOCK = 524288


def write_doc(path, obj):
    if path.exists():
        path.chmod(0o600)
    path.write_text(json.dumps(obj), encoding="utf-8")
    path.chmod(0o400)


def archive(size=100):
    payload = io.BytesIO()
    with ZipFile(payload, "w") as z:
        z.writestr("sample.txt", b"z" * size)
    return payload.getvalue()


def ce_payload(data, kind="board"):
    blocks = (data[p:p+BLOCK] for p in range(0, len(data), BLOCK))
    signature = sha256("".join(sha256(buf).hexdigest() for buf in blocks).encode("ascii")).hexdigest()
    return dict(kind=kind, signature=signature, name="样例.zip", size=len(data))


class MaterialsAPI(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        base = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        roster = base / "access" / "members.json"
        root = base / "library"
        for folder in (roster.parent, root, root / "objects"):
            folder.mkdir(mode=0o700)
        stack.enter_context(patch.dict(os.environ, AUTH_MODE="iam_direct", IAM_IDENTITY_MODE="sso_tokenkey"))
        stack.enter_context(patch.object(identity, "ROSTER", roster))
        stack.enter_context(patch.object(store, "ROOT", root))
        stack.enter_context(patch.object(store, "locked", contextlib.nullcontext))
        # Keep the preallocation guard deterministic even on a small test volume.
        self.disk = SimpleNamespace(free=32 * 1024**3)
        stack.enter_context(patch.object(store.shutil, "disk_usage", return_value=self.disk))
        self.roster = dict(version=1, department="材料部品部", members=[OWNER, MANAGER, PEER],
                           expires_at=int(time.time()) + 3600)
        write_doc(roster, self.roster)
        write_doc(roster.parent / "ce.json", {"manager": MANAGER})
        write_doc(root / "state.json", {"files": [], "folders": [], "uploads": []})
        app = FastAPI()
        app.include_router(materials.router)

        @app.middleware("http")
        async def fixture_actor(request, call_next):
            user = request.headers.get("x-test-user")
            if user:
                request.state.user = dict(user_no=user, account_no=user, auth_provider="iam_direct")
            return await call_next(request)

        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://unit.invalid")
        self.addAsyncCleanup(self.client.aclose)

    async def request(self, action="catalog", *, space=LIBRARY, user=OWNER, expect=200, **kwargs):
        headers = {"x-test-user": user} if user else {}
        method = "GET" if action == "catalog" or action.startswith("download/") else "POST"
        if method == "POST":
            headers["X-Maimi-Materials"] = "1"
        if "content" in kwargs:
            headers["Content-Type"] = "application/octet-stream"
        response = await self.client.request(method, space + action, headers=headers, **kwargs)
        self.assertEqual(response.status_code, expect, (space, action, response.content[:180]))
        if expect == 200:
            self.assertIn("no-store", response.headers.get("cache-control", ""))
        if action.startswith("download/"):
            if expect == 200:
                self.assertIn("attachment", response.headers["content-disposition"])
                self.assertEqual(response.headers["content-type"], "application/octet-stream")
                self.assertEqual(int(response.headers["content-length"]), len(response.content))
            return response.content
        return response.json()

    async def folder(self, module="selection"):
        return (await self.request("folder", json=dict(module=module, name="示例 A")))["id"]

    async def upload(self, body, data, *, space=LIBRARY, user=OWNER, expect=200):
        opts = dict(space=space, user=user)
        ticket = await self.request("upload", json=body, **opts)
        key = ticket["upload"]
        self.assertEqual(ticket["chunk"], BLOCK)
        for no, pos in enumerate(range(0, len(data), BLOCK)):
            chunk = data[pos:pos+BLOCK]
            receipt = await self.request(f"chunk/{key}/{no}", content=chunk, **opts)
            self.assertEqual(receipt["offset"], pos+len(chunk))
        return await self.request("finish/" + key, expect=expect, **opts)

    async def create(self, private=False):
        meta = dict(folder=await self.folder(), note="样例", private=private,
                    readers=[MANAGER] if private else [])
        saved = await self.upload(dict(meta, name="资料.txt", size=3), b"one")
        return dict(meta, **saved)

    async def test_directory_access_and_roster_expiry(self):
        await self.request(user=None, space=LIBRARY, expect=401)
        await self.request(user=OTHER, expect=403)
        self.assertEqual((await self.request())["me"], OWNER)
        write_doc(identity.ROSTER, dict(self.roster, expires_at=1))
        await self.request(expect=503)
        await self.request("folder", json=dict(name="示例", module="review"), expect=503)

    async def test_folder_modules_rename_duplicates_and_revision(self):
        for module in ("selection", "review", "pool", "roadmap"):
            await self.folder(module)
        rows = (await self.request(user=PEER))["folders"]
        self.assertEqual(len(rows), 4)
        await self.request("folder", json=dict(module="selection", name=" 示例 a "), expect=409)
        await self.request("folder", json=dict(module="other", name="示例"), expect=400)
        revised = dict(rows[0], name="新名称")
        await self.request("folder", user=PEER, json=revised)
        await self.request("folder", json=revised, expect=409)
        row = next(f for f in (await self.request())["folders"] if f["id"] == revised["id"])
        self.assertEqual(row["revision"], 2)
        self.assertEqual(row["name"], revised["name"])

    async def test_same_size_corruption_does_not_return_wrong_attachment(self):
        meta = await self.create()
        path = store.object_path(store.load()["files"][0]["object"])
        path.chmod(0o600)
        path.write_bytes(b"bad")
        path.chmod(0o400)
        await self.request("download/" + meta["id"], expect=503)

    async def test_download_rechecks_revision_and_readers_after_hash_without_lock(self):
        meta = await self.create(private=True)
        link = "download/" + meta["id"]
        opened = []
        verify = store.open_verified
        locked = False

        @contextlib.contextmanager
        def lock():
            nonlocal locked
            locked = True
            try:
                yield
            finally:
                locked = False

        def update(path, entry):
            self.assertFalse(locked)
            opened.append(verify(path, entry))
            state = store.load()
            row = state["files"][0]
            row["revision"] += 1
            if len(opened) == 2:
                row["readers"] = []
            store.save(state)
            return opened[-1]

        with patch.object(store, "locked", lock), patch.object(store, "open_verified", update):
            await self.request(link, user=MANAGER, expect=409)
            await self.request(link, user=MANAGER, expect=404)
        self.assertEqual(len(opened), 2)
        self.assertTrue(all(fp.closed for fp in opened))
        self.assertEqual(await self.request(link), b"one")

    async def test_private_attachment_and_revocation(self):
        meta = await self.create(private=True)
        link = "download/" + meta["id"]
        own = (await self.request())["files"][0]
        self.assertTrue(own["owner"] and own["manage"])
        self.assertEqual(own["readers"], [MANAGER])
        shared = (await self.request(user=MANAGER))["files"][0]
        self.assertFalse(shared["owner"] or shared["manage"])
        self.assertNotIn("readers", shared)
        self.assertEqual(await self.request(link, user=MANAGER), b"one")
        self.assertEqual((await self.request(user=PEER))["files"], [])
        await self.request(link, user=PEER, expect=404)
        await self.request("file", user=MANAGER, json=meta, expect=404)
        await self.request("file", json=dict(meta, readers=[OTHER]), expect=400)
        await self.request("file", json=dict(meta, readers=[]))
        await self.request(link, user=MANAGER, expect=404)
        self.assertEqual(await self.request(link), b"one")

    async def test_shared_file_move_replace_and_change_permissions(self):
        old = await self.create()
        row = (await self.request(user=PEER))["files"][0]
        self.assertTrue(row["manage"])
        self.assertFalse(row["owner"])
        await self.request("file", user=PEER, json=dict(old, private=True), expect=403)
        moved = dict(old, folder=await self.folder("pool"), note="updated")
        saved = await self.request("file", user=PEER, json=moved)
        await self.request("file", json=old, expect=409)
        moved.update(saved)
        replacement = dict(moved, name="第二版.txt", size=3)
        changed = await self.upload(replacement, b"two", user=PEER)
        self.assertEqual(changed["id"], old["id"])
        link = "download/" + old["id"]
        self.assertEqual(await self.request(link), b"two")
        own = (await self.request())["files"][0]
        self.assertEqual(own["revision"], 3)
        self.assertEqual(own["folder"], moved["folder"])
        self.assertTrue(own["owner"])
        await self.request("file", json={**moved, **changed, "private": True})
        await self.request(link, user=PEER, expect=404)
        write_doc(identity.ROSTER, dict(self.roster, members=[PEER]))
        await self.request(link, expect=403)

    async def test_duplicate_name_and_interleaved_updates(self):
        meta = await self.create()
        payload = dict(folder=meta["folder"], note="", private=False, readers=[], name="资料.TXT", size=3)
        await self.upload(payload, b"two", expect=409)
        key = (await self.request("upload", json={**payload, **meta}))["upload"]
        await self.request(f"chunk/{key}/0", content=b"two")
        await self.request("file", user=PEER, json=dict(meta, note="newer"))
        await self.request("finish/" + key, expect=409)
        self.assertEqual(await self.request("download/" + meta["id"]), b"one")
        self.assertEqual((await self.request())["files"][0]["note"], "newer")

    async def test_upload_constraints_and_storage_reserve(self):
        body = dict(folder=await self.folder(), note="", private=True, readers=[], name="sample.txt", size=1)
        for change, code in ((dict(name="file.unknown"), 400), (dict(size=0), 413),
                             (dict(size=512*1024**2 + 1), 413), (dict(note="n"*501), 400),
                             (dict(readers=[PEER]*51), 400)):
            with self.subTest(fields=list(change)):
                await self.request("upload", json={**body, **change}, expect=code)
        self.disk.free = 1
        await self.request("upload", json=body, expect=507)
        self.assertEqual((await self.request())["files"], [])

    async def test_ce_old_catalog_retired(self):
        await self.request(space=CE, expect=404)

    async def test_ce_old_intake_retired(self):
        await self.request("upload", space=CE, json={}, expect=404)

    async def test_ce_old_transfer_retired(self):
        await self.request("chunk/example/0", space=CE, content=b"sample", expect=404)
        await self.request("finish/example", space=CE, expect=404)
        await self.request("cancel/example", space=CE, expect=404)

    async def test_ce_old_original_download_retired(self):
        await self.request("download/example", space=CE, expect=404)
