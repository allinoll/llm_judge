"""Atomic run artifacts and exclusive ownership of a writable run."""

import asyncio
import fcntl
import json
import os
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()


def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, scratch = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(scratch, path)
        fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        with suppress(FileNotFoundError):
            os.unlink(scratch)


class LocalStore:
    def __init__(self, path):
        self.path = path

    @contextmanager
    def lock(self):
        self.path.mkdir(parents=True, exist_ok=True)
        with (self.path / ".lock").open("a") as file:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise ValueError(f"Прогон уже открыт на запись: {self.path}") from error
            yield

    def read(self, name):
        try:
            return (self.path / name).read_bytes()
        except FileNotFoundError:
            return None

    def write(self, name, data):
        atomic_write(self.path / name, data)


class S3Store:
    lease_seconds = 60
    renew_every = 15

    def __init__(self, uri, client=None):
        target = urlsplit(uri)
        if (target.scheme != "s3" or not target.netloc or not target.path.strip("/")
                or target.query or target.fragment or "@" in target.netloc):
            raise ValueError("Укажите S3-каталог прогона как s3://bucket/prefix/run_id")
        if client is None:
            import boto3
            from botocore.config import Config

            client = boto3.client(
                "s3", endpoint_url=os.environ.get("HARNESS_S3_ENDPOINT_URL"),
                config=Config(connect_timeout=5, read_timeout=8, retries={"total_max_attempts": 1}),
            )
        self.client = client
        self.bucket = target.netloc
        self.prefix = target.path.strip("/")
        self.owner = uuid4().hex
        self.etag = None
        self.expires = 0
        self.etags = {}

    def arguments(self, name):
        return {"Bucket": self.bucket, "Key": f"{self.prefix}/{name}"}

    def get(self, name):
        try:
            response = self.client.get_object(**self.arguments(name))
            with response["Body"] as body:
                return body.read(), response["ETag"]
        except Exception as error:
            if getattr(error, "response", {}).get("Error", {}).get("Code") in {"NoSuchKey", "NotFound", "404"}:
                return None, None
            raise OSError(f"S3 GET {name}: {type(error).__name__}") from error

    def put(self, name, data, **conditions):
        suffix = Path(name).suffix
        content_type = {"json": "application/json", "md": "text/markdown; charset=utf-8",
                        "jsonl": "application/x-ndjson"}.get(suffix.lstrip("."), "application/octet-stream")
        try:
            return self.client.put_object(**self.arguments(name), Body=data, ContentType=content_type, **conditions)
        except Exception as error:
            raise OSError(f"S3 PUT {name}: {type(error).__name__}") from error

    def read(self, name):
        data, etag = self.get(name)
        self.etags[name] = etag
        return data

    def write(self, name, data):
        if name not in self.etags:
            self.read(name)
        if not self.owns_run():
            raise OSError("Истекло владение прогоном в S3")
        etag = self.etags[name]
        conditions = {"IfMatch": etag} if etag is not None else {"IfNoneMatch": "*"}
        self.etags[name] = self.put(name, data, **conditions)["ETag"]

    def set_lease(self, etag, expires):
        conditions = {"IfMatch": etag} if etag is not None else {"IfNoneMatch": "*"}
        lease = json_bytes({"owner": self.owner, "expires": expires})
        self.etag = self.put("lease.json", lease, **conditions)["ETag"]
        self.expires = expires

    def acquire(self):
        raw, etag = self.get("lease.json")
        if raw is not None and json.loads(raw)["expires"] > time.time():
            raise ValueError("Прогон в S3 уже открыт на запись")
        self.set_lease(etag, time.time() + self.lease_seconds)

    def renew(self):
        if not self.owns_run():
            raise OSError("Истекло владение прогоном в S3")
        self.set_lease(self.etag, time.time() + self.lease_seconds)

    def owns_run(self):
        return self.expires > time.time()

    def release(self):
        if self.owns_run():
            self.set_lease(self.etag, 0)


def read_checkpoints(store, ids):
    # Published runs combine the per-case checkpoints into one immutable journal.
    if isinstance(store, LocalStore):
        raw = store.read("attempts.jsonl")
        if raw is not None:
            records = [json.loads(line) for line in raw.splitlines()]
            index = {record["id"]: record for record in records}
            if len(index) != len(records) or set(index) != set(ids):
                raise ValueError("Состав журнала не совпадает с манифестом")
            return index

    def read(case_id):
        raw = store.read(f"attempts/{case_id:03d}.json")
        return json.loads(raw) if raw is not None else {"id": case_id, "attempts": [], "result": None}

    ids = list(ids)
    if isinstance(store, S3Store) and ids:
        with ThreadPoolExecutor(max_workers=10) as pool:
            return dict(zip(ids, pool.map(read, ids)))
    return {case_id: read(case_id) for case_id in ids}


async def keep_lease(store, stop, errors, shutdown):
    while True:
        try:
            await asyncio.wait_for(shutdown.wait(), timeout=store.renew_every)
            return
        except TimeoutError:
            try:
                await asyncio.to_thread(store.renew)
            except OSError as error:
                errors.append(error)
                stop.set()
                return
