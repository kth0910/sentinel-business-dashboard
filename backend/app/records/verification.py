"""페이지 검증 상태: 원본 packages/shared/src/verification.ts의 verificationProperty·readVerification 상태 부분."""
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
