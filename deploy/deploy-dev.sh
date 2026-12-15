#!/usr/bin/env bash
# 운영 VM의 8080번에 dev 서버를 올린다: 지금 작업 트리(커밋 안 한 변경 포함)의 backend·web,
# DB는 운영 DB 복사본(<DB_NAME>_dev), 업로드 파일도 복사본(/opt/sentinel/dev/files).
#   bash deploy/deploy-dev.sh              코드만 올린다(dev DB가 없으면 처음 한 번 복사)
#   bash deploy/deploy-dev.sh --refresh-db 운영 DB·파일을 다시 복사해 dev 데이터를 덮어쓴다
# 메일은 .env.vm의 DEV_MAIL_ALLOW_ONLY 주소에만 간다(운영 DB에 실제 직원 계정이 있다).
# 로그인 쿠키 이름을 운영과 다르게 해서(lit_session_dev) dev에 로그인해도 운영 로그인이 풀리지 않는다.
set -euo pipefail
cd "$(dirname "$0")/.."

ENV_FILE=.env.vm
val() { grep -m1 "^$1=" "$ENV_FILE" | cut -d= -f2- | tr -d '\r'; }
for k in VM_HOST VM_SSH_PORT VM_SSH_USER DB_NAME DB_USER DB_PASSWORD DEV_MAIL_ALLOW_ONLY; do
  [ -n "$(val $k)" ] || { echo "$ENV_FILE에 $k 값이 없습니다." >&2; exit 1; }
done
REFRESH=0
[ "${1:-}" = "--refresh-db" ] && REFRESH=1
DEV_PORT=8080
DEV_DB="$(val DB_NAME)_dev"

SSH=(ssh -p "$(val VM_SSH_PORT)" -o BatchMode=yes)
SCP=(scp -P "$(val VM_SSH_PORT)" -o BatchMode=yes)
if [ -n "$(val VM_SSH_KEY)" ]; then SSH+=(-i "$(val VM_SSH_KEY)"); SCP+=(-i "$(val VM_SSH_KEY)"); fi
TARGET="$(val VM_SSH_USER)@$(val VM_HOST)"
remote() { "${SSH[@]}" "$TARGET" "$@"; }

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
if command -v pnpm >/dev/null; then PNPM=(pnpm); else PNPM=(npx --yes pnpm@10.32.1); fi
"${PNPM[@]}" --dir frontend --filter @nc/web build
# 작업 트리 그대로(운영 deploy.sh는 HEAD 기준). --force-local: Windows 경로의 C:를 원격 호스트로 읽지 않게
tar --force-local --exclude=__pycache__ -czf "$TMP/backend.tgz" -C backend app alembic alembic.ini pyproject.toml uv.lock .python-version
tar --force-local -czf "$TMP/web.tgz" -C frontend/apps/web dist

DB_PW_URL=$(python -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$(val DB_PASSWORD)")
DB_URL="postgresql+psycopg://$(val DB_USER):$DB_PW_URL@127.0.0.1:5432/$DEV_DB"
{
  echo "APP_ENV=$(val APP_ENV)"
  echo "DATABASE_URL=$DB_URL"
  echo "TEST_DATABASE_URL=$DB_URL"  # 설정에서 필수라 넣음(VM에서는 테스트를 돌리지 않음)
  echo "COOKIE_SECURE=$(val COOKIE_SECURE)"
  echo "AUTH_PROVIDER=$(val AUTH_PROVIDER)"
  echo "COMPANY_LOGIN_URL=$(val COMPANY_LOGIN_URL)"
  echo "WEB_DIST=/opt/sentinel/dev/web/dist"
  echo "UPLOAD_DIR=/opt/sentinel/dev/files"
  echo "PUBLIC_URL=http://$(val VM_HOST):$DEV_PORT"  # 멘션 메일의 페이지 링크 주소
  echo "SESSION_COOKIE_NAME=lit_session_dev"
  echo "MAIL_ALLOW_ONLY=$(val DEV_MAIL_ALLOW_ONLY)"
  if grep -q '^LOCAL_LOGIN_EMAILS=' "$ENV_FILE"; then echo "LOCAL_LOGIN_EMAILS=$(val LOCAL_LOGIN_EMAILS)"; fi
  if [ -n "$(val DEFAULT_SPACE_ID)" ]; then echo "DEFAULT_SPACE_ID=$(val DEFAULT_SPACE_ID)"; fi
  if [ -n "$(val HIWORKS_OFFICE_TOKEN)" ]; then echo "HIWORKS_OFFICE_TOKEN=$(val HIWORKS_OFFICE_TOKEN)"; fi
} > "$TMP/backend.env"

"${SCP[@]}" "$TMP/backend.tgz" "$TMP/web.tgz" "$TMP/backend.env" "$TARGET:/tmp/"
remote "DEV_PORT=$DEV_PORT DEV_DB='$DEV_DB' PROD_DB='$(val DB_NAME)' DB_USER='$(val DB_USER)' REFRESH=$REFRESH bash -s" <<'INSTALL'
set -euo pipefail
D=/opt/sentinel/dev
mkdir -p $D
exists=$(runuser -u postgres -- psql -tAc "SELECT 1 FROM pg_database WHERE datname = '$DEV_DB'")
if [ "$REFRESH" = 1 ] || [ "$exists" != 1 ]; then
  # 운영 DB·파일을 복사(운영은 읽기만: pg_dump는 운영 서버를 멈추지 않는다)
  systemctl stop sentinel-dev 2>/dev/null || true
  runuser -u postgres -- dropdb --if-exists "$DEV_DB"
  runuser -u postgres -- createdb -O "$DB_USER" "$DEV_DB"
  # --no-owner --role: 모든 객체를 앱 사용자 소유로(pg_trgm은 trusted 확장이라 DB 소유자가 만들 수 있다)
  runuser -u postgres -- pg_dump -Fc "$PROD_DB" | runuser -u postgres -- pg_restore --no-owner --role="$DB_USER" -d "$DEV_DB"
  rm -rf $D/files && cp -a /opt/sentinel/files $D/files
  echo "운영 DB와 업로드 파일을 $DEV_DB, $D/files 로 복사했습니다."
fi
cd $D
rm -rf backend/app backend/alembic web
mkdir -p backend web
tar -xzf /tmp/backend.tgz -C backend
tar -xzf /tmp/web.tgz -C web
install -m 600 /tmp/backend.env backend/.env
rm -f /tmp/backend.tgz /tmp/web.tgz /tmp/backend.env
chown -R sentinel:sentinel $D
cd backend
export UV_PYTHON_PREFERENCE=only-managed UV_PYTHON_INSTALL_DIR=/opt/sentinel/python UV_CACHE_DIR=/opt/sentinel/.cache/uv
runuser -u sentinel -- env UV_PYTHON_PREFERENCE=$UV_PYTHON_PREFERENCE UV_PYTHON_INSTALL_DIR=$UV_PYTHON_INSTALL_DIR UV_CACHE_DIR=$UV_CACHE_DIR \
  /usr/local/bin/uv sync --frozen --no-dev -q
runuser -u sentinel -- .venv/bin/alembic upgrade head

cat > /etc/systemd/system/sentinel-dev.service <<UNIT
[Unit]
Description=Sentinel 업무관리 대시보드 (dev, 운영 DB 복사본)
After=network-online.target postgresql-17.service
Requires=postgresql-17.service

[Service]
User=sentinel
WorkingDirectory=$D/backend
ExecStart=$D/backend/.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port $DEV_PORT
Restart=on-failure

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable -q sentinel-dev
systemctl restart sentinel-dev
firewall-cmd -q --permanent --add-port=$DEV_PORT/tcp && firewall-cmd -q --reload
for i in $(seq 1 20); do
  curl -fsS "http://127.0.0.1:$DEV_PORT/api/health" && echo && exit 0
  sleep 1
done
journalctl -u sentinel-dev -n 40 --no-pager
exit 1
INSTALL
echo "dev 배포 완료: http://$(val VM_HOST):$DEV_PORT"
