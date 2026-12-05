"""Object storage adapters.

* ``R2Storage`` — private Cloudflare R2 bucket through the S3 API (boto3). Browsers upload and preview
  with short-lived presigned URLs; bytes never pass through the API or the Next.js server.
* ``LocalStorage`` — demo only. A private directory plus HMAC-signed, expiring blob URLs served by the
  API's demo blob endpoint. Same contract, so the rest of the system cannot tell the difference.
* ``DatabaseStorage`` — demo only, for serverless hosting (no shared disk between function instances): the
  same signed blob URLs, with the bytes kept in PostgreSQL in 4 MB parts, uploaded and served in pieces that fit
  the platform's request and response limits.
"""

from __future__ import annotations

import base64
import io
import json
import os
import re
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Protocol
from urllib.parse import quote

from sqlalchemy import text

from ..security import constant_eq, hmac_hex

KEY_RE = re.compile(r"^(?:staging/)?users/[0-9a-f-]{36}/projects/[0-9a-f-]{36}/[0-9a-f-]{36}/[A-Za-z0-9._-]{1,80}$")


class StorageError(RuntimeError):
    """Storage is unreachable or refused the operation (safe message only)."""


@dataclass(frozen=True)
class ObjectInfo:
    size: int
    content_type: str | None
    etag: str | None


@dataclass(frozen=True)
class SignedRequest:
    url: str
    method: str
    headers: dict[str, str]
    expires_at: float
    # Set when the target accepts the body in parts of this many bytes (one PUT per part with Content-Range).
    part_size: int | None = None


def check_key(key: str) -> str:
    if not KEY_RE.match(key) or ".." in key:
        raise ValueError("unsafe storage key")
    return key


class ObjectStorage(Protocol):
    kind: str

    def presign_put(self, key: str, content_type: str, size: int, expires: int) -> SignedRequest: ...
    def presign_get(self, key: str, expires: int, content_type: str | None = None) -> SignedRequest: ...
    def head(self, key: str) -> ObjectInfo | None: ...
    def download_to(self, key: str, out: BinaryIO, max_bytes: int) -> int: ...
    def read_range(self, key: str, start: int, end_inclusive: int) -> bytes: ...
    def copy(self, src: str, dst: str) -> None: ...
    def delete(self, key: str) -> None: ...
    def put_bytes(self, key: str, data: bytes, content_type: str) -> None: ...


# ------------------------------------------------------------------ signed blob URLs (demo stores)
class SignedBlobs:
    """HMAC-signed, expiring blob URLs served by the API's demo blob endpoint (a stand-in for presigned URLs)."""

    def __init__(self, secret: str, base_url: str, clock=time.time):
        self._secret = secret
        self._base_url = base_url.rstrip("/")
        self._clock = clock

    # Signed blob tokens: base64url(json).hmac — a bearer capability like an R2 presigned URL.
    def _sign(self, claims: dict) -> str:
        body = base64.urlsafe_b64encode(json.dumps(claims, separators=(",", ":")).encode()).decode().rstrip("=")
        return f"{body}.{hmac_hex(self._secret, 'blob:' + body)}"

    def verify_token(self, token: str, method: str) -> dict:
        try:
            body, sig = token.rsplit(".", 1)
        except ValueError as exc:
            raise PermissionError("malformed") from exc
        if not constant_eq(sig, hmac_hex(self._secret, "blob:" + body)):
            raise PermissionError("bad signature")
        claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        if claims.get("m") != method:
            raise PermissionError("wrong method")
        if float(claims.get("e", 0)) < self._clock():
            raise PermissionError("expired")
        check_key(claims["k"])
        return claims

    def presign_put(self, key: str, content_type: str, size: int, expires: int) -> SignedRequest:
        check_key(key)
        exp = self._clock() + expires
        token = self._sign({"k": key, "m": "PUT", "e": exp, "ct": content_type, "n": size})
        return SignedRequest(
            f"{self._base_url}/api/publishing/v1/media/blob/{token}", "PUT", {"Content-Type": content_type}, exp
        )

    def presign_get(self, key: str, expires: int, content_type: str | None = None) -> SignedRequest:
        check_key(key)
        exp = self._clock() + expires
        token = self._sign({"k": key, "m": "GET", "e": exp, "ct": content_type or ""})
        return SignedRequest(f"{self._base_url}/api/publishing/v1/media/blob/{quote(token)}", "GET", {}, exp)


# ---------------------------------------------------------------------------------- local (demo)
class LocalStorage(SignedBlobs):
    kind = "local"

    def __init__(self, root: Path, secret: str, base_url: str, clock=time.time):
        super().__init__(secret, base_url, clock)
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        check_key(key)
        path = (self.root / key).resolve()
        if self.root.resolve() not in path.parents:
            raise ValueError("unsafe storage key")
        return path

    def write_stream(self, key: str, chunks, max_bytes: int) -> int:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".part")
        written = 0
        try:
            with tmp.open("wb") as fh:
                for chunk in chunks:
                    written += len(chunk)
                    if written > max_bytes:
                        raise OverflowError("object larger than signed size")
                    fh.write(chunk)
            os.replace(tmp, path)
        finally:
            if tmp.exists():
                tmp.unlink(missing_ok=True)
        return written

    def head(self, key: str) -> ObjectInfo | None:
        path = self._path(key)
        if not path.is_file():
            return None
        return ObjectInfo(path.stat().st_size, None, None)

    def open_file(self, key: str) -> Path:
        return self._path(key)

    def download_to(self, key: str, out: BinaryIO, max_bytes: int) -> int:
        path = self._path(key)
        if not path.is_file():
            raise StorageError("object not found")
        total = 0
        with path.open("rb") as fh:
            while block := fh.read(1024 * 1024):
                total += len(block)
                if total > max_bytes:
                    raise OverflowError("object exceeds limit")
                out.write(block)
        return total

    def read_range(self, key: str, start: int, end_inclusive: int) -> bytes:
        path = self._path(key)
        with path.open("rb") as fh:
            fh.seek(start)
            return fh.read(end_inclusive - start + 1)

    def copy(self, src: str, dst: str) -> None:
        source, target = self._path(src), self._path(dst)
        if not source.is_file():
            raise StorageError("object not found")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def put_bytes(self, key: str, data: bytes, content_type: str) -> None:
        self.write_stream(key, [data], len(data))


# ------------------------------------------------------------------------- PostgreSQL (demo, serverless)
# Bytes per stored part, and the most one blob request or response carries. Serverless platforms cap request and
# response bodies (Vercel: 4.5 MB), so browsers upload larger files in parts of this size and previews are served
# as byte ranges of at most this size. Fixed: stored objects are laid out in parts of exactly this size.
DB_PART_BYTES = 4_000_000


class DatabaseStorage(SignedBlobs):
    """Demo media in PostgreSQL (``blob_objects`` + ``blob_parts``), for hosts whose function instances share no
    disk. Objects are stored in parts of ``DB_PART_BYTES`` addressed by offset. Each call uses its own short
    transaction, like a request to an object store would."""

    kind = "database"
    part_bytes = DB_PART_BYTES

    def __init__(self, engine, secret: str, base_url: str, clock=time.time):
        super().__init__(secret, base_url, clock)
        self._engine = engine

    def presign_put(self, key: str, content_type: str, size: int, expires: int) -> SignedRequest:
        signed = super().presign_put(key, content_type, size, expires)
        return SignedRequest(signed.url, signed.method, signed.headers, signed.expires_at, part_size=self.part_bytes)

    # ---------------------------------------------------------------------------------------- writes
    def _upsert_object(self, conn, key: str, content_type: str) -> None:
        conn.execute(text(
            "INSERT INTO blob_objects (key, content_type) VALUES (:k, :ct) "
            "ON CONFLICT (key) DO UPDATE SET content_type = EXCLUDED.content_type"),
            {"k": key, "ct": content_type or ""})

    def put_bytes(self, key: str, data: bytes, content_type: str) -> None:
        """Replace the whole object."""
        check_key(key)
        with self._engine.begin() as conn:
            self._upsert_object(conn, key, content_type)
            conn.execute(text("DELETE FROM blob_parts WHERE key = :k"), {"k": key})
            for offset in range(0, len(data), self.part_bytes):
                piece = data[offset:offset + self.part_bytes]
                conn.execute(text("INSERT INTO blob_parts (key, offset_bytes, size_bytes, data) "
                                  "VALUES (:k, :o, :n, :d)"), {"k": key, "o": offset, "n": len(piece), "d": piece})

    def put_part(self, key: str, offset: int, data: bytes, content_type: str) -> None:
        """Write one part of a multi-request upload (idempotent: a retried part replaces itself)."""
        check_key(key)
        if offset < 0 or offset % self.part_bytes or len(data) > self.part_bytes:
            raise ValueError("misaligned part")
        with self._engine.begin() as conn:
            self._upsert_object(conn, key, content_type)
            conn.execute(text(
                "INSERT INTO blob_parts (key, offset_bytes, size_bytes, data) VALUES (:k, :o, :n, :d) "
                "ON CONFLICT (key, offset_bytes) DO UPDATE SET size_bytes = EXCLUDED.size_bytes, data = EXCLUDED.data"),
                {"k": key, "o": offset, "n": len(data), "d": data})

    def write_stream(self, key: str, chunks, max_bytes: int, content_type: str = "") -> int:
        buf = bytearray()
        for chunk in chunks:
            buf += chunk
            if len(buf) > max_bytes:
                raise OverflowError("object larger than signed size")
        self.put_bytes(key, bytes(buf), content_type)
        return len(buf)

    # ----------------------------------------------------------------------------------------- reads
    def head(self, key: str) -> ObjectInfo | None:
        """Size is the sum of the stored parts, so an unfinished multi-part upload reports what has arrived."""
        check_key(key)
        with self._engine.connect() as conn:
            row = conn.execute(text(
                "SELECT o.content_type, COALESCE((SELECT sum(size_bytes) FROM blob_parts p WHERE p.key = o.key), 0) "
                "FROM blob_objects o WHERE o.key = :k"), {"k": key}).first()
        return ObjectInfo(int(row[1]), row[0] or None, None) if row else None

    def _parts(self, conn, key: str, start: int, end_inclusive: int):
        """(offset, bytes) of the stored parts overlapping [start, end], trimmed to the range in SQL."""
        return conn.execute(text(
            "SELECT offset_bytes, substring(data FROM (GREATEST(:s - offset_bytes, 0) + 1)::int "
            "FOR (LEAST(:e, offset_bytes + size_bytes - 1) - GREATEST(:s, offset_bytes) + 1)::int) "
            "FROM blob_parts WHERE key = :k AND offset_bytes <= :e AND offset_bytes + size_bytes > :s "
            "ORDER BY offset_bytes"), {"k": key, "s": start, "e": end_inclusive}).all()

    def read_range(self, key: str, start: int, end_inclusive: int) -> bytes:
        check_key(key)
        if start < 0 or end_inclusive < start:
            raise ValueError("invalid range")
        with self._engine.connect() as conn:
            exists = conn.execute(text("SELECT 1 FROM blob_objects WHERE key = :k"), {"k": key}).first()
            if exists is None:
                raise StorageError("object not found")
            return b"".join(bytes(row[1]) for row in self._parts(conn, key, start, end_inclusive))

    def download_to(self, key: str, out: BinaryIO, max_bytes: int) -> int:
        """Stream the object part by part (bounded memory)."""
        info = self.head(key)
        if info is None:
            raise StorageError("object not found")
        if info.size > max_bytes:
            raise OverflowError("object exceeds limit")
        written = 0
        while written < info.size:
            piece = self.read_range(key, written, min(info.size, written + self.part_bytes) - 1)
            if not piece:
                raise StorageError("object is incomplete")
            out.write(piece)
            written += len(piece)
        return written

    def read_all(self, key: str, max_bytes: int) -> bytes:
        buf = io.BytesIO()
        self.download_to(key, buf, max_bytes)
        return buf.getvalue()

    # ------------------------------------------------------------------------------------ copy/delete
    def copy(self, src: str, dst: str) -> None:
        """Server-side copy: the bytes never leave the database."""
        check_key(src)
        check_key(dst)
        with self._engine.begin() as conn:
            done = conn.execute(text(
                "INSERT INTO blob_objects (key, content_type) SELECT :dst, content_type FROM blob_objects "
                "WHERE key = :src ON CONFLICT (key) DO UPDATE SET content_type = EXCLUDED.content_type"),
                {"src": src, "dst": dst}).rowcount
            if not done:
                raise StorageError("object not found")
            conn.execute(text("DELETE FROM blob_parts WHERE key = :dst"), {"dst": dst})
            conn.execute(text(
                "INSERT INTO blob_parts (key, offset_bytes, size_bytes, data) "
                "SELECT :dst, offset_bytes, size_bytes, data FROM blob_parts WHERE key = :src"),
                {"src": src, "dst": dst})

    def delete(self, key: str) -> None:
        check_key(key)
        with self._engine.begin() as conn:
            conn.execute(text("DELETE FROM blob_objects WHERE key = :k"), {"k": key})  # parts cascade


# ---------------------------------------------------------------------------------- Cloudflare R2
class R2Storage:
    kind = "r2"

    def __init__(self, *, endpoint_url: str, access_key: str, secret_key: str, bucket: str, region: str = "auto"):
        import boto3
        from botocore.config import Config

        self.bucket = bucket
        self._client = boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name=region,
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                retries={"max_attempts": 3, "mode": "standard"},
                connect_timeout=10,
                read_timeout=60,
            ),
        )

    def _call(self, fn, **kwargs):
        from botocore.exceptions import BotoCoreError, ClientError

        try:
            return fn(Bucket=self.bucket, **kwargs)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code in {"404", "NoSuchKey", "NotFound"}:
                raise FileNotFoundError(code) from None
            raise StorageError(f"storage refused the request ({code or 'error'})") from None
        except BotoCoreError:
            raise StorageError("storage is unreachable") from None

    def presign_put(self, key: str, content_type: str, size: int, expires: int) -> SignedRequest:
        check_key(key)
        url = self._client.generate_presigned_url(
            "put_object",
            Params={"Bucket": self.bucket, "Key": key, "ContentType": content_type},
            ExpiresIn=expires,
            HttpMethod="PUT",
        )
        return SignedRequest(url, "PUT", {"Content-Type": content_type}, time.time() + expires)

    def presign_get(self, key: str, expires: int, content_type: str | None = None) -> SignedRequest:
        check_key(key)
        params = {"Bucket": self.bucket, "Key": key, "ResponseCacheControl": "private, no-store"}
        if content_type:
            params["ResponseContentType"] = content_type
        url = self._client.generate_presigned_url("get_object", Params=params, ExpiresIn=expires)
        return SignedRequest(url, "GET", {}, time.time() + expires)

    def head(self, key: str) -> ObjectInfo | None:
        try:
            res = self._call(self._client.head_object, Key=check_key(key))
        except FileNotFoundError:
            return None
        return ObjectInfo(int(res["ContentLength"]), res.get("ContentType"), (res.get("ETag") or "").strip('"'))

    def download_to(self, key: str, out: BinaryIO, max_bytes: int) -> int:
        try:
            res = self._call(self._client.get_object, Key=check_key(key))
        except FileNotFoundError:
            raise StorageError("object not found") from None
        total = 0
        for block in res["Body"].iter_chunks(1024 * 1024):
            total += len(block)
            if total > max_bytes:
                res["Body"].close()
                raise OverflowError("object exceeds limit")
            out.write(block)
        return total

    def read_range(self, key: str, start: int, end_inclusive: int) -> bytes:
        res = self._call(self._client.get_object, Key=check_key(key), Range=f"bytes={start}-{end_inclusive}")
        return res["Body"].read()

    def copy(self, src: str, dst: str) -> None:
        self._call(
            self._client.copy_object,
            Key=check_key(dst),
            CopySource={"Bucket": self.bucket, "Key": check_key(src)},
            MetadataDirective="COPY",
        )

    def delete(self, key: str) -> None:
        try:
            self._call(self._client.delete_object, Key=check_key(key))
        except FileNotFoundError:
            pass

    def put_bytes(self, key: str, data: bytes, content_type: str) -> None:
        self._call(self._client.put_object, Key=check_key(key), Body=data, ContentType=content_type)
