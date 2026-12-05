"""Content verification on a bounded local temp file: signature sniffing, image decode limits and a
minimal ISO-BMFF (MP4) box walker. Never loads a whole video into memory.
"""

from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

from PIL import Image, UnidentifiedImageError

Image.MAX_IMAGE_PIXELS = 40_000_000  # decompression-bomb guard (~40 MP)

IMAGE_MIMES = {"image/jpeg", "image/png", "image/webp"}
THUMBNAIL_MIMES = {"image/jpeg", "image/png"}
VIDEO_MIMES = {"video/mp4"}
EXTENSIONS = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "video/mp4": "mp4"}
MP4_BRANDS = {
    b"isom", b"iso2", b"iso3", b"iso4", b"iso5", b"iso6", b"mp41", b"mp42", b"avc1", b"M4V ",
    b"dash", b"mmp4", b"MSNV", b"XAVC", b"3gp4", b"3gp5", b"3g2a",
}


class VerificationError(ValueError):
    """The file is not what it claims to be, or breaks a limit. Message is user-safe."""


@dataclass
class MediaFacts:
    mime: str
    size: int
    sha256: str
    width: int | None = None
    height: int | None = None
    duration_ms: int | None = None
    video_codec: str | None = None
    audio_codec: str | None = None
    notes: list[str] = field(default_factory=list)


def sniff_mime(head: bytes) -> str | None:
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if len(head) >= 12 and head[4:8] == b"ftyp":
        return "video/mp4" if head[8:12] in MP4_BRANDS else "video/unsupported-container"
    return None


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while block := fh.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def verify_file(path: Path, *, kind: str, declared_mime: str, max_bytes: int) -> MediaFacts:
    size = path.stat().st_size
    if size == 0:
        raise VerificationError("The file is empty.")
    if size > max_bytes:
        raise VerificationError(f"The file is larger than the {max_bytes // (1024 * 1024)} MiB limit.")
    with path.open("rb") as fh:
        head = fh.read(64)
    actual = sniff_mime(head)
    if actual is None:
        raise VerificationError("The file contents do not match a supported image or MP4 video.")
    if actual == "video/unsupported-container":
        raise VerificationError("Only MP4 (H.264/AAC preferred) videos are supported; this container is not.")
    if actual != declared_mime:
        raise VerificationError(f"The file contents are {actual}, but it was declared as {declared_mime}.")
    allowed = {"image": IMAGE_MIMES, "thumbnail": THUMBNAIL_MIMES, "video": VIDEO_MIMES}[kind]
    if actual not in allowed:
        raise VerificationError(f"{actual} is not accepted for a {kind}.")
    facts = MediaFacts(mime=actual, size=size, sha256=sha256_file(path))
    if kind in {"image", "thumbnail"}:
        _verify_image(path, actual, facts, thumbnail=kind == "thumbnail")
    else:
        _verify_mp4(path, facts)
    return facts


def _verify_image(path: Path, mime: str, facts: MediaFacts, *, thumbnail: bool) -> None:
    expected_format = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP"}[mime]
    try:
        with Image.open(path) as img:
            if img.format != expected_format:
                raise VerificationError("The image format does not match its contents.")
            img.verify()
        with Image.open(path) as img:  # verify() invalidates the object; reopen to decode fully
            img.load()
            facts.width, facts.height = img.size
    except Image.DecompressionBombError:
        raise VerificationError("The image has too many pixels.") from None
    except (UnidentifiedImageError, OSError, SyntaxError):
        raise VerificationError("The image is corrupt or truncated.") from None
    if thumbnail:
        if (facts.width or 0) < 640 or (facts.height or 0) < 360:
            raise VerificationError("Thumbnails must be at least 640×360 pixels (1280×720 recommended).")
        ratio = (facts.width or 1) / (facts.height or 1)
        if abs(ratio - 16 / 9) > 0.05:
            facts.notes.append("Thumbnail is not 16:9; YouTube may letterbox it.")


# ------------------------------------------------------------------------------- MP4 box walker
_CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"edts", b"udta"}


def _boxes(fh: BinaryIO, start: int, end: int):
    pos = start
    while pos + 8 <= end:
        fh.seek(pos)
        header = fh.read(8)
        if len(header) < 8:
            return
        size, box_type = struct.unpack(">I4s", header)
        header_len = 8
        if size == 1:
            large = fh.read(8)
            if len(large) < 8:
                return
            size = struct.unpack(">Q", large)[0]
            header_len = 16
        elif size == 0:
            size = end - pos
        if size < header_len or pos + size > end:
            raise VerificationError("The MP4 file structure is corrupt or truncated.")
        yield box_type, pos + header_len, pos + size
        pos += size


def _verify_mp4(path: Path, facts: MediaFacts) -> None:
    end = path.stat().st_size
    tracks: list[dict] = []
    duration_ms = None
    found_moov = found_mdat = False
    with path.open("rb") as fh:
        for box_type, body, box_end in _boxes(fh, 0, end):
            if box_type == b"mdat":
                found_mdat = True
            if box_type != b"moov":
                continue
            found_moov = True
            for child, cbody, cend in _boxes(fh, body, box_end):
                if child == b"mvhd":
                    fh.seek(cbody)
                    version = fh.read(1)[0]
                    fh.read(3)
                    if version == 1:
                        fh.read(16)
                        timescale, duration = struct.unpack(">IQ", fh.read(12))
                    else:
                        fh.read(8)
                        timescale, duration = struct.unpack(">II", fh.read(8))
                    if timescale:
                        duration_ms = int(duration * 1000 / timescale)
                elif child == b"trak":
                    tracks.append(_read_trak(fh, cbody, cend))
    if not found_moov:
        raise VerificationError("The MP4 has no movie header (moov); it may be incomplete.")
    if not found_mdat:
        raise VerificationError("The MP4 contains no media data.")
    video = next((t for t in tracks if t.get("handler") == "vide"), None)
    if not video:
        raise VerificationError("The MP4 has no video track.")
    if not duration_ms or duration_ms <= 0:
        raise VerificationError("The MP4 reports no duration.")
    audio = next((t for t in tracks if t.get("handler") == "soun"), None)
    facts.duration_ms = duration_ms
    facts.width, facts.height = video.get("width"), video.get("height")
    facts.video_codec = video.get("codec")
    facts.audio_codec = audio.get("codec") if audio else None
    if facts.video_codec not in {"avc1", "avc3"}:
        facts.notes.append("H.264 (avc1) is recommended; YouTube will transcode other codecs.")
    if audio is None:
        facts.notes.append("The video has no audio track.")


def _read_trak(fh: BinaryIO, start: int, end: int) -> dict:
    info: dict = {}
    for box_type, body, box_end in _boxes(fh, start, end):
        if box_type == b"tkhd":
            fh.seek(body)
            version = fh.read(1)[0]
            skip = 3 + (32 if version == 1 else 20) + 8 + 2 + 2 + 2 + 2 + 36
            fh.seek(body + 1 + skip)
            raw = fh.read(8)
            if len(raw) == 8:
                w, h = struct.unpack(">II", raw)
                info["width"], info["height"] = w >> 16, h >> 16
        elif box_type == b"mdia":
            for mbox, mbody, mend in _boxes(fh, body, box_end):
                if mbox == b"hdlr":
                    fh.seek(mbody + 8)
                    info["handler"] = fh.read(4).decode("latin1")
                elif mbox == b"minf":
                    codec = _find_codec(fh, mbody, mend)
                    if codec:
                        info["codec"] = codec
    return info


def _find_codec(fh: BinaryIO, start: int, end: int) -> str | None:
    for box_type, body, box_end in _boxes(fh, start, end):
        if box_type == b"stbl":
            for sbox, sbody, _send in _boxes(fh, body, box_end):
                if sbox == b"stsd":
                    fh.seek(sbody + 8 + 4)  # version/flags + entry_count, then first entry size
                    fourcc = fh.read(4)
                    return fourcc.decode("latin1", "replace").strip() or None
    return None
