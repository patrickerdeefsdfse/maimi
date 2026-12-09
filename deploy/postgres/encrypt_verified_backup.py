"""Stage a CMS AES-256-GCM envelope of a locally restored and verified primary backup."""
import datetime as dt
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def trusted_file(path):
    return (path.is_file() and not path.is_symlink() and path.stat().st_uid == 0
            and path.stat().st_mode & 0o077 == 0)


def main(role, config_file):
    require(os.geteuid() == 0 and trusted_file(config_file), "invalid configuration")
    conf = json.loads(config_file.read_bytes())
    require(role == conf["local_role"] and re.fullmatch(r"[A-Za-z0-9_]{1,24}", role), "unexpected host role")
    root = Path(conf["backup_root"]).resolve(strict=True)
    cert = Path(conf["recipient_certificate"])
    status = Path(conf["source_status"])
    require(trusted_file(cert) and trusted_file(status), "untrusted input")
    os.umask(0o077)
    with (root / "backup.lock").open("rb") as lock, (root / ".encryption.lock").open("a+b") as encryption_lock:
        fcntl.flock(lock, fcntl.LOCK_SH)
        fcntl.flock(encryption_lock, fcntl.LOCK_EX)
        proof = json.loads(status.read_bytes())
        require(proof["role"] == role and proof["last_attempt_status"] == "success"
                and proof["restore_status"] == "verified", "backup has no successful restore proof")
        if proof["source_recovery"]:
            return "standby source skipped"
        tx = proof["transaction_id"]
        require(proof["system_identifier"] == conf["source_system_identifier"] and re.fullmatch("[0-9a-f]{32}", tx),
                "source identity mismatch")
        source = root / "data" / ("backup-" + tx)
        require(not source.is_symlink() and source.resolve().parent == root / "data", "invalid backup directory")
        names = ("maimi.dump", "roles-without-passwords.sql", "proof.json")
        require(all(trusted_file(source / n) for n in names), "unsafe backup member")
        when = dt.datetime.fromtimestamp(proof["last_success_at"], dt.timezone.utc)
        require(dt.timedelta() <= dt.datetime.now(dt.timezone.utc) - when < dt.timedelta(hours=48), "stale backup")
        require(json.loads((source / "proof.json").read_bytes())["archive_sha256"] == proof["archive_sha256"], "wrong proof")
        outbox = root / "encrypted-outbox"
        outbox.mkdir(mode=0o700, exist_ok=True)
        require(outbox.is_dir() and not outbox.is_symlink() and outbox.stat().st_uid == 0
                and outbox.stat().st_mode & 0o077 == 0, "unsafe outbox")
        prefix = f"{when.date().isoformat()}-{role}-{tx}-"
        existing = list(outbox.glob(prefix + "*.cms"))
        if existing:
            require(len(existing) == 1 and trusted_file(existing[0]), "duplicate or unsafe envelope")
            with existing[0].open("rb") as stream:
                require(hashlib.file_digest(stream, "sha256").hexdigest() == existing[0].name[-68:-4], "corrupt envelope")
            return existing[0].name
        with (source / "maimi.dump").open("rb") as stream:
            require(hashlib.file_digest(stream, "sha256").hexdigest() == proof["archive_sha256"], "corrupt backup")
        with tempfile.TemporaryDirectory(prefix=".encrypt-", dir=outbox) as temp:
            cipher = Path(temp) / "envelope.cms"
            with subprocess.Popen(["tar", "-C", str(source), "-cf", "-", "--", *names], stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL) as archive:
                try:
                    subprocess.run(["openssl", "cms", "-encrypt", "-binary", "-stream", "-outform", "DER",
                                    "-aes-256-gcm", "-out", str(cipher), str(cert)], stdin=archive.stdout,
                                   stderr=subprocess.DEVNULL, timeout=250, check=True)
                finally:
                    archive.stdout.close()
                require(archive.wait(timeout=15) == 0, "archive creation failed")
            with cipher.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
                os.fsync(stream.fileno())
            dest = outbox / (prefix + digest + ".cms")
            os.replace(cipher, dest)
        # Retain three local staging copies. Independent off-host retention is separate.
        pattern = r"\d{4}-\d{2}-\d{2}-[A-Za-z0-9_]{1,24}-[a-f0-9]{32}-[a-f0-9]{64}\.cms"
        files = sorted((p for p in outbox.iterdir() if re.fullmatch(pattern, p.name) and trusted_file(p)),
                       key=lambda p: p.stat().st_mtime_ns, reverse=True)
        for older in files[3:]:
            if older != dest:
                older.unlink()
        return dest.name


if __name__ == "__main__":
    print(main(sys.argv[1], Path(os.environ.get("MAIMI_BACKUP_CONFIG", "/etc/maimi-offhost-backup/site.json"))))
