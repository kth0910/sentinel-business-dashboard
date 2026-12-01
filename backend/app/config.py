from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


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
    # 사내 아이디 뒤에 붙일 메일 도메인(예: 아이디 name → name@<도메인>). company 공급자에서는 반드시 설정한다.
    company_email_domain: str | None = None
    # 사내 로그인 서버 응답을 기다리는 최대 시간(초).
    company_login_timeout: float = 5.0
    # company 공급자에서도 로컬 비밀번호로 로그인할 수 있는 테스트 계정(쉼표로 구분).
    local_login_emails: str = "admin@example.com,hong@example.com"

    def local_login_email_set(self) -> frozenset[str]:
        return frozenset(e.strip().lower() for e in self.local_login_emails.split(",") if e.strip())


@lru_cache
def get_settings() -> Settings:
    return Settings()
