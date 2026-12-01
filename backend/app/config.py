from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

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

    def local_login_email_set(self) -> frozenset[str]:
        raw = self.local_login_emails
        if raw is None:
            raw = "" if self.app_env == "production" else DEV_LOCAL_LOGIN_EMAILS
        return frozenset(e.strip().lower() for e in raw.split(",") if e.strip())


@lru_cache
def get_settings() -> Settings:
    return Settings()
