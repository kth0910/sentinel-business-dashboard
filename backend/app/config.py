from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/ 디렉터리. 상대 경로 설정(UPLOAD_DIR 등)은 이 위치를 기준으로 한다.
BACKEND_DIR = Path(__file__).resolve().parent.parent

# 개발에서 LOCAL_LOGIN_EMAILS를 따로 정하지 않았을 때 로컬 비밀번호로 로그인하는 샘플 계정(관리자, 홍길동)
DEV_LOCAL_LOGIN_EMAILS = "admin@example.com,hong@example.com"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: Literal["development", "production"] = "development"
    libpq_dir: str | None = None
    database_url: str
    test_database_url: str
    cookie_secure: bool = False
    session_days: int = 30
    # "company": 사내 업무관리시스템 로그인(평소 사용). "local": 모든 계정이 로컬 비밀번호로 로그인(개발·테스트용).
    auth_provider: str = "company"
    sample_user_password: str | None = None
    # 사내 업무관리시스템 로그인 주소(폼 전송: loginRedirect, id, password).
    company_login_url: str = "https://work.coolcheck.co.kr/sentimgr/login"
    # 사내 로그인 계정의 이메일 도메인. 계정 이메일은 자동으로 `<아이디 소문자>@<도메인>`이 된다(사용자가 바꾸지 않음).
    company_email_domain: str = "coolcheck.co.kr"
    # 사내 로그인 서버 응답을 기다리는 최대 시간(초, 연결·읽기 각각).
    company_login_timeout: float = 5.0
    # 사내 로그인 요청 한 건 전체(빈 자리 기다리기 포함)에 쓰는 최대 시간(초).
    company_login_total_timeout: float = 8.0
    # 사내 로그인 서버에 동시에 보내는 요청 수 상한.
    company_login_max_concurrent: int = 4
    # company 공급자에서도 로컬 비밀번호로 로그인할 수 있는 테스트 계정(쉼표로 구분).
    # 비워 두면(설정하지 않으면) 개발에서는 관리자·홍길동 두 계정, 운영(APP_ENV=production)에서는 없음.
    local_login_emails: str | None = None
    # 화면 빌드본(frontend/apps/web/dist) 경로. 정하면 API 서버가 화면도 함께 내보낸다(운영). 개발에서는 vite가 내보냄.
    web_dist: str | None = None
    # 새 계정을 자동으로 넣을 기본 워크스페이스의 space ID(이름은 바뀔 수 있어 ID로 정한다). 비워 두면 넣지 않는다.
    default_space_id: str | None = None
    # 업로드 파일을 두는 디렉터리(상대 경로면 backend/ 기준). 운영(systemd VM)은 /opt/sentinel/files(deploy/deploy.sh가 정함).
    upload_dir: str = "data/files"
    # 파일 하나의 최대 크기(바이트). 원본과 같은 50MB.
    upload_max_bytes: int = 50 * 1024 * 1024
    # 사람마다 올린 파일 합계 상한(바이트). 0이면 무제한.
    upload_user_quota_bytes: int = 5 * 1024**3
    # 업로드 디렉터리 디스크에 남겨 둘 최소 공간(바이트). 이보다 적으면 업로드를 거절한다.
    upload_min_free_bytes: int = 1024**3
    # 북마크·링크 멘션·임베드 미리보기에서 서버가 외부 주소를 가져올지. 외부 인터넷에 못 나가는 서버는 끈다.
    link_preview_enabled: bool = True
    # 링크 미리보기가 루프백 주소(127.0.0.1 등)를 가져오게 할지. 개발에서만 효과가 있고 운영에서는 무시한다.
    link_fetch_allow_loopback: bool = False
    # 하이웍스 오피스 API(메일 보내기). 토큰은 관리자 [오피스 관리 > 오피스 API]에서 발급(scope office.mail.send).
    # 비워 두면 버튼의 "이메일 보내기"가 꺼진다. 하이웍스가 IP로 막아 두어 운영 서버에서만 보낼 수 있다.
    hiworks_office_token: str | None = None
    hiworks_api_url: str = "https://api.hiworks.com"
    # 메일 받는 사람 제한(쉼표로 구분한 주소). 비우면 제한 없음. 운영 DB 복사본을 쓰는 dev 서버에서 실제 직원에게 메일이 가지 않게
    mail_allow_only: str | None = None
    # 브라우저가 이 서비스를 여는 주소(예: http://host:8080). 멘션 메일의 "페이지로 바로 가기" 링크에 쓴다. 비우면 링크 없음
    public_url: str | None = None
    # 로그인 쿠키 이름. 같은 주소의 다른 포트(운영 80, dev 8080)는 쿠키를 같이 써서 dev는 이름을 바꾼다
    session_cookie_name: str = "lit_session"
    # 운영 대시보드(/admin)를 열 수 있는 클라이언트 IP(쉼표로 구분). 목록에 없으면 404
    admin_allow_ips: str = "115.144.217.117"

    def local_login_email_set(self) -> frozenset[str]:
        raw = self.local_login_emails
        if raw is None:
            raw = "" if self.app_env == "production" else DEV_LOCAL_LOGIN_EMAILS
        return frozenset(e.strip().lower() for e in raw.split(",") if e.strip())

    def upload_root(self) -> Path:
        """업로드 디렉터리의 절대 경로. 상대 경로 설정은 backend/ 기준으로 푼다."""
        path = Path(self.upload_dir)
        if not path.is_absolute():
            path = BACKEND_DIR / path
        return path.resolve()


@lru_cache
def get_settings() -> Settings:
    return Settings()
