"""페이지 검증: 원본 packages/shared/src/verification.ts와 apps/server/src/verificationGuard.ts."""
import json
from datetime import datetime

from app.records.richtext import annotations_of
from app.records.store import now_ms


def verification_property(schema: dict | None) -> str | None:
    """원본 verificationProperty: 데이터베이스의 검증 속성 ID."""
    for pid, p in schema.items() if isinstance(schema, dict) else ():
        if isinstance(p, dict) and p.get("type") == "verification":
            return pid
    return None


def _read_atom(rt) -> dict | None:
    for d in rt if isinstance(rt, list) else ():
        anns = annotations_of(d) if isinstance(d, list) and d else []
        for a in anns if isinstance(anns, list) else ():
            if isinstance(a, list) and len(a) > 1 and a[0] == "vr" and isinstance(a[1], dict):
                return a[1]
    return None


def _status_of(v: dict | None, now: int) -> str:
    if not isinstance(v, dict) or v.get("state") != "verified":
        return "none"
    exp = v.get("expiry_time")
    return "expired" if isinstance(exp, (int, float)) and exp <= now else "verified"


def verification_status(block: dict | None, collection: dict | None = None, now: int | None = None) -> str:
    """원본 readVerification(...).status: "verified"·"expired"·"none".

    행이고 스키마에 검증 속성이 있으면 그 값의 `vr` 주석, 아니면 페이지 서식 `page_verification`."""
    if not block:
        return "none"
    now = now_ms() if now is None else now
    prop = verification_property((collection or {}).get("schema")) if block.get("parent_table") == "collection" else None
    if prop:
        props = block.get("properties") if isinstance(block.get("properties"), dict) else {}
        return _status_of(_read_atom(props.get(prop)), now)
    fmt = block.get("format") if isinstance(block.get("format"), dict) else {}
    return _status_of(fmt.get("page_verification"), now)


# ---------- 검증 값 만들기·읽기(원본 verification.ts의 나머지) ----------

def verification_prop_info(schema: dict | None) -> tuple[str, str | None] | None:
    """원본 verificationProperty 전체: (검증 속성 ID, 소유자 사람 속성 ID 또는 None)."""
    pid = verification_property(schema)
    if pid is None:
        return None
    owner = schema[pid].get("verifier_property")
    ok = isinstance(owner, str) and isinstance(schema.get(owner), dict) and schema[owner].get("type") == "person"
    return pid, owner if ok else None


def person_ids(rt) -> list[str]:
    """사람 속성 값의 사용자 ID들(순서 유지, 중복 없이)."""
    out: list[str] = []
    for d in rt if isinstance(rt, list) else ():
        anns = annotations_of(d) if isinstance(d, list) and d else []
        for a in anns if isinstance(anns, list) else ():
            if isinstance(a, list) and len(a) > 1 and a[0] == "u" and isinstance(a[1], str) and a[1] not in out:
                out.append(a[1])
    return out


def encode_people(ids: list[str]) -> list | None:
    if not ids:
        return None
    out: list = []
    for i, uid in enumerate(ids):
        if i:
            out.append([","])
        out.append(["‣", [["u", uid]]])
    return out


def encode_verification_value(v: dict | None) -> list | None:
    return [["‣", [["vr", v]]]] if isinstance(v, dict) and v.get("state") == "verified" else None


def _ymd(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000).strftime("%Y-%m-%d")


def make_verification(user: str, now: int, expiry: int | None, owners: list[str] | None = None) -> dict:
    """원본 makeVerification: `user`가 `now`에 검증, `expiry`(ms)까지 또는 무기한(None)."""
    d = ({"type": "daterange", "start_date": _ymd(now), "end_date": _ymd(expiry)} if expiry
         else {"type": "date", "start_date": _ymd(now)})
    out = {"state": "verified", "user": user, "date": d, "verified_time": now, "expiry_time": expiry}
    if owners is not None:
        out["owners"] = owners
    return out


def read_verification(block: dict | None, collection: dict | None = None, now: int | None = None) -> dict:
    """원본 readVerification: {status, verifiedBy, verifiedTime, expiryTime, owners, source, propertyId, ownerPropertyId}."""
    empty = {"status": "none", "verifiedBy": None, "verifiedTime": None, "expiryTime": None, "owners": [], "source": "page"}
    if not block:
        return empty
    now = now_ms() if now is None else now
    info = verification_prop_info((collection or {}).get("schema")) if block.get("parent_table") == "collection" else None
    if info:
        pid, owner = info
        props = block.get("properties") if isinstance(block.get("properties"), dict) else {}
        v = _read_atom(props.get(pid))
        return {"status": _status_of(v, now), "verifiedBy": (v or {}).get("user"), "verifiedTime": (v or {}).get("verified_time"),
                "expiryTime": (v or {}).get("expiry_time"), "owners": person_ids(props.get(owner)) if owner else [],
                "source": "property", "propertyId": pid, "ownerPropertyId": owner}
    fmt = block.get("format") if isinstance(block.get("format"), dict) else {}
    v = fmt.get("page_verification")
    if not isinstance(v, dict):
        return empty
    owners = [x for x in v["owners"] if isinstance(x, str)] if isinstance(v.get("owners"), list) else []
    return {"status": _status_of(v, now), "verifiedBy": v.get("user"), "verifiedTime": v.get("verified_time"),
            "expiryTime": v.get("expiry_time"), "owners": owners, "source": "page"}


# ---------- 클라이언트 쓰기 막기(원본 verificationGuard.ts) ----------
# 검증은 서버(app/wiki/verify.py)만 쓴다. applyChanges로 온 연산은 page_verification이나 검증 속성 값을 바꿀 수 없고,
# 어떤 속성에도 검증 값(`vr` 아톰)을 넣을 수 없다(나중에 검증 속성이 될 수 있다). 클라이언트가 만든 새 블록(붙여 넣기·
# 복제)은 실어 온 검증을 잃는다.

VERIFICATION_EDIT_MESSAGE = "Verify or remove verification from the page's Verification menu"


def has_verification_atom(rt) -> bool:
    """`vr` 아톰이 든 값(내용 모양과 상관없이)."""
    for d in rt if isinstance(rt, list) else ():
        anns = d[1] if isinstance(d, list) and len(d) > 1 else None
        if isinstance(anns, list) and any(isinstance(a, list) and a and a[0] == "vr" for a in anns):
            return True
    return False


def _stable(v) -> str:
    return json.dumps(v, sort_keys=True, ensure_ascii=False, default=str)


async def verification_edit_problem(get_collection, before: dict, after: dict, keys: set[str]) -> str | None:
    """클라이언트가 기존 블록의 검증 데이터를 바꾸면 사유. `get_collection(id)`은 호출 안의 데이터 소스를 돌려준다."""
    if "format" in keys:
        bf = before.get("format") if isinstance(before.get("format"), dict) else {}
        af = after.get("format") if isinstance(after.get("format"), dict) else {}
        if _stable(bf.get("page_verification")) != _stable(af.get("page_verification")):
            return VERIFICATION_EDIT_MESSAGE
    if "properties" not in keys:
        return None

    async def prop_of(b: dict) -> str | None:
        if b.get("parent_table") != "collection":
            return None
        return verification_property(((await get_collection(b.get("parent_id"))) or {}).get("schema"))

    vid = await prop_of(after) or await prop_of(before)
    bp = before.get("properties") if isinstance(before.get("properties"), dict) else {}
    ap = after.get("properties") if isinstance(after.get("properties"), dict) else {}
    for k in {*bp, *ap}:
        if _stable(bp.get(k)) == _stable(ap.get(k)):
            continue
        if k == vid or has_verification_atom(ap.get(k)):
            return VERIFICATION_EDIT_MESSAGE
    return None


def strip_verification(r: dict) -> None:
    """클라이언트가 새로 만든 블록에서 검증을 뺀다(제자리)."""
    fmt = r.get("format")
    if isinstance(fmt, dict) and "page_verification" in fmt:
        r["format"] = {k: v for k, v in fmt.items() if k != "page_verification"}
    props = r.get("properties")
    if isinstance(props, dict):
        for k in [k for k, v in props.items() if has_verification_atom(v)]:
            del props[k]
