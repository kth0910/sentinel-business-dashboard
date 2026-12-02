"""ZIP 읽기·쓰기(원본 content/zip.ts). 표준 `zipfile`을 쓰되 머리에 적힌 크기를 믿지 않는다.

읽기: 항목 이름을 정리하고(`\\` → `/`, 빈 조각·`.` 버림) `..`·절대 경로·드라이브 문자가 있는 항목, 숨김 파일
(`.`으로 시작하는 조각)·`__MACOSX`·폴더 항목은 버린다. 항목 수와 실제로 풀어 낸 바이트를 `ZipBudget`으로 세어
넘으면 `ZipError`(ZIP 폭탄: 압축률이 큰 항목, 같은 데이터를 겹쳐 가리키는 항목, 머리 크기를 속인 항목 모두 실제
풀린 양으로 막는다). 중첩 ZIP은 부르는 쪽이 같은 예산으로 한 단계만 푼다.
"""
import io
import zipfile
import zlib
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

CHUNK = 64 * 1024
UTF8_FLAG = 0x800
MAX_NAME = 1024  # 항목 이름 길이(경로 전체)


class ZipError(Exception):
    """ZIP을 풀 수 없다(형식 오류·암호·상한 초과). 메시지는 한국어."""


@dataclass
class ZipBudget:
    bytes: int = 256 * 1024 * 1024
    entries: int = 5000


@dataclass(frozen=True)
class ZipEntry:
    name: str
    data: bytes


def clean_entry_name(raw: str) -> str | None:
    """안전한 상대 경로(`/` 구분) 또는 버릴 항목이면 None. 지나치게 긴 이름도 버린다."""
    if len(raw) > MAX_NAME:
        return None
    name = raw.replace("\\", "/")
    if name.startswith("/") or (len(name) > 1 and name[1] == ":"):
        return None
    parts = [p for p in name.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        return None
    if any(p.startswith(".") or p == "__MACOSX" for p in parts):
        return None
    if any(ord(c) < 32 for p in parts for c in p):
        return None
    return "/".join(parts)


def _decoded_name(info: zipfile.ZipInfo) -> str:
    """UTF-8 표시가 없는 이름은 zipfile이 cp437로 읽는다: UTF-8, 안 되면 cp949(윈도우 한국어 압축)로 다시 읽는다."""
    if info.flag_bits & UTF8_FLAG:
        return info.filename
    try:
        raw = info.filename.encode("cp437")
    except UnicodeEncodeError:
        return info.filename
    for enc in ("utf-8", "cp949"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return info.filename


def declared_entries(data: bytes) -> int | None:
    """끝 레코드(EOCD, Zip64면 Zip64 끝 레코드)에 적힌 전체 항목 수. 찾지 못하면 None(zipfile이 오류를 낸다).

    `zipfile.ZipFile`은 열 때 중앙 디렉터리 전체를 ZipInfo로 읽으므로, 항목이 수백만 개인 작은 ZIP을 열기 전에 막는다."""
    tail_start = max(0, len(data) - (22 + 0xFFFF))
    i = data.rfind(b"PK\x05\x06", tail_start)
    if i < 0 or i + 22 > len(data):
        return None
    total = int.from_bytes(data[i + 10:i + 12], "little")
    loc = i - 20
    if loc >= 0 and data[loc:loc + 4] == b"PK\x06\x07":
        off = int.from_bytes(data[loc + 8:loc + 16], "little")
        if 0 <= off <= len(data) - 56 and data[off:off + 4] == b"PK\x06\x06":
            total = max(total, int.from_bytes(data[off + 32:off + 40], "little"))
        else:
            total = max(total, 0xFFFF)
    return total


def read_zip(data: bytes, budget: ZipBudget) -> list[ZipEntry]:
    """ZIP 바이트의 파일 항목들(정리한 이름, 풀린 바이트). 예산을 함께 줄여 간다."""
    declared = declared_entries(data)
    if declared is not None and declared > budget.entries:
        raise ZipError("ZIP 안에 파일이 너무 많습니다.")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, ValueError, OSError):
        raise ZipError("ZIP 파일을 열 수 없습니다.") from None
    out: list[ZipEntry] = []
    with zf:
        infos = zf.infolist()
        if len(infos) > budget.entries:
            raise ZipError("ZIP 안에 파일이 너무 많습니다.")
        for info in infos:
            if info.is_dir():
                continue
            name = clean_entry_name(_decoded_name(info))
            if name is None:
                continue
            budget.entries -= 1
            if budget.entries < 0:
                raise ZipError("ZIP 안에 파일이 너무 많습니다.")
            if info.flag_bits & 0x1:
                raise ZipError("암호가 걸린 ZIP은 가져올 수 없습니다.")
            buf = bytearray()
            try:
                with zf.open(info) as f:
                    while True:
                        chunk = f.read(CHUNK)
                        if not chunk:
                            break
                        budget.bytes -= len(chunk)
                        if budget.bytes < 0:
                            raise ZipError("ZIP을 풀면 너무 큽니다.")
                        buf += chunk
            except ZipError:
                raise
            except (zipfile.BadZipFile, zlib.error, NotImplementedError, RuntimeError, EOFError, OSError, ValueError):
                raise ZipError("ZIP 파일이 손상되었거나 지원하지 않는 압축 방식입니다.") from None
            out.append(ZipEntry(name, bytes(buf)))
    return out


def safe_entry_name(path: str) -> str:
    """내보내는 ZIP 항목 이름: 푸는 사람 폴더 밖으로 나가지 않게(원본 zipEntryName)."""
    parts = [p for p in path.replace("\\", "/").split("/") if p and p not in (".", "..")]
    return "/".join(parts) or "제목 없음"


def write_zip(target: Path, files: Iterable[tuple[str, bytes | Path]]) -> int:
    """`files`(이름, 바이트 또는 디스크 경로)를 `target`에 ZIP으로 쓰고 항목 수를 돌려준다. 디스크 파일은 조각으로 읽는다."""
    n = 0
    used: set[str] = set()
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for name, data in files:
            arc = safe_entry_name(name)
            if arc in used:
                continue
            used.add(arc)
            if isinstance(data, Path):
                zf.write(data, arc)
            else:
                zf.writestr(arc, data)
            n += 1
    return n
