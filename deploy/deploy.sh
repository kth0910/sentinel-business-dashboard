#!/usr/bin/env bash
# 운영 VM(Rocky Linux 8)에 배포한다. 이 PC의 Git Bash에서 저장소 루트 기준으로 실행: bash deploy/deploy.sh
# 설정은 루트의 .env.vm(커밋 안 됨)에서 읽는다. 여러 번 실행해도 된다(처음이면 VM 준비까지 함).
# 배포하는 코드는 커밋된 HEAD의 backend와, 이 PC에서 새로 빌드한 화면(frontend/apps/web/dist).
#
# 앞단 프록시(nginx 등으로 HTTPS를 붙일 때) 주의: 파일 업로드(app/files/routes.py)와 실시간 WebSocket
# (app/realtime/endpoint.py)은 브라우저가 보낸 Origin의 호스트가 요청의 Host 헤더와 같을 때만 받는다.
# 프록시가 Host를 브라우저가 쓴 주소 그대로 넘기지 않으면(예: 127.0.0.1:<APP_PORT>로 바꾸면) 업로드는 403,
# 실시간 연결은 거절된다. nginx 예:
#   proxy_set_header Host $http_host;        # 브라우저 주소의 호스트(와 포트) 그대로
#   proxy_set_header Upgrade $http_upgrade;  # /ws WebSocket
#   proxy_set_header Connection "upgrade";
set -euo pipefail
cd "$(dirname "$0")/.."

ENV_FILE=.env.vm
val() { grep -m1 "^$1=" "$ENV_FILE" | cut -d= -f2- | tr -d '\r'; }
for k in VM_HOST VM_SSH_PORT VM_SSH_USER DB_NAME DB_USER DB_PASSWORD APP_PORT; do
  [ -n "$(val $k)" ] || { echo "$ENV_FILE에 $k 값이 없습니다." >&2; exit 1; }
done

SSH=(ssh -p "$(val VM_SSH_PORT)" -o BatchMode=yes)
SCP=(scp -P "$(val VM_SSH_PORT)" -o BatchMode=yes)
if [ -n "$(val VM_SSH_KEY)" ]; then SSH+=(-i "$(val VM_SSH_KEY)"); SCP+=(-i "$(val VM_SSH_KEY)"); fi
TARGET="$(val VM_SSH_USER)@$(val VM_HOST)"
remote() { "${SSH[@]}" "$TARGET" "$@"; }

[ -z "$(git status --porcelain backend)" ] || echo "주의: backend에 커밋하지 않은 변경이 있습니다. 배포는 HEAD 기준입니다." >&2

# ── 1. 이 PC에서 묶기 ──
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
if command -v pnpm >/dev/null; then PNPM=(pnpm); else PNPM=(npx --yes pnpm@10.32.1); fi
"${PNPM[@]}" --dir frontend --filter @nc/web build
git archive --format=tar.gz -o "$TMP/backend.tgz" HEAD backend
tar -czf "$TMP/web.tgz" -C frontend/apps/web dist

# 비밀번호는 주소 안에 들어가므로 인코딩, SQL에는 작은따옴표를 두 번
DB_PW=$(val DB_PASSWORD)
DB_PW_SQL=${DB_PW//"'"/"''"}
DB_PW_URL=$(python -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$DB_PW")
DB_URL="postgresql+psycopg://$(val DB_USER):$DB_PW_URL@127.0.0.1:5432/$(val DB_NAME)"
{
  echo "APP_ENV=$(val APP_ENV)"
  echo "DATABASE_URL=$DB_URL"
  echo "TEST_DATABASE_URL=$DB_URL"  # 설정에서 필수라 넣음(운영에서는 테스트를 돌리지 않음)
  echo "COOKIE_SECURE=$(val COOKIE_SECURE)"
  echo "AUTH_PROVIDER=$(val AUTH_PROVIDER)"
  echo "COMPANY_LOGIN_URL=$(val COMPANY_LOGIN_URL)"
  echo "WEB_DIST=/opt/sentinel/app/web/dist"
  # 업로드 파일은 코드 디렉터리(배포 때 지우고 다시 푸는 곳) 밖에 둔다
  echo "UPLOAD_DIR=/opt/sentinel/files"
  # 멘션 메일의 페이지 링크 주소(배포 완료 때 알려 주는 주소와 같게, 80번이면 포트 생략)
  echo "PUBLIC_URL=http://$(val VM_HOST)$([ "$(val APP_PORT)" = 80 ] || echo ":$(val APP_PORT)")"
  if grep -q '^LOCAL_LOGIN_EMAILS=' "$ENV_FILE"; then echo "LOCAL_LOGIN_EMAILS=$(val LOCAL_LOGIN_EMAILS)"; fi
  if [ -n "$(val DEFAULT_SPACE_ID)" ]; then echo "DEFAULT_SPACE_ID=$(val DEFAULT_SPACE_ID)"; fi
  if [ -n "$(val HIWORKS_OFFICE_TOKEN)" ]; then echo "HIWORKS_OFFICE_TOKEN=$(val HIWORKS_OFFICE_TOKEN)"; fi
} > "$TMP/backend.env"
cat > "$TMP/db.sql" <<SQL
SELECT 'CREATE ROLE "$(val DB_USER)" LOGIN' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '$(val DB_USER)') \gexec
ALTER ROLE "$(val DB_USER)" PASSWORD '${DB_PW//\'/\'\'}';
SELECT 'CREATE DATABASE "$(val DB_NAME)" OWNER "$(val DB_USER)"' WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = '$(val DB_NAME)') \gexec
\c "$(val DB_NAME)"
CREATE EXTENSION IF NOT EXISTS pg_trgm;
SQL

# ── 2. VM 준비(처음 한 번, 이미 돼 있으면 건너뜀) ──
remote 'bash -s' <<'SETUP'
set -euo pipefail
if ! rpm -q postgresql17-server >/dev/null 2>&1; then
  dnf install -y -q https://download.postgresql.org/pub/repos/yum/reporpms/EL-8-x86_64/pgdg-redhat-repo-latest.noarch.rpm
  dnf -qy module disable postgresql
  dnf install -y -q postgresql17-server postgresql17-contrib tar
fi
if [ ! -f /var/lib/pgsql/17/data/PG_VERSION ]; then
  /usr/pgsql-17/bin/postgresql-17-setup initdb
fi
# 127.0.0.1 접속은 비밀번호(scram)로
sed -i -E 's/^(host\s+all\s+all\s+(127\.0\.0\.1\/32|::1\/128)\s+)\S+$/\1scram-sha-256/' /var/lib/pgsql/17/data/pg_hba.conf
systemctl enable -q postgresql-17
systemctl restart postgresql-17
[ -x /usr/local/bin/uv ] || curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin UV_NO_MODIFY_PATH=1 sh
id sentinel >/dev/null 2>&1 || useradd --system --home-dir /opt/sentinel --create-home --shell /sbin/nologin sentinel
mkdir -p /opt/sentinel/app
install -d -o sentinel -g sentinel -m 750 /opt/sentinel/files
# 백업: 매일 한국 시간 02:30 DB(pg_dump, postgres로)와 업로드 파일(tar, root로), 14일 지난 것은 지움
# (VM 시간대는 바꾸지 않고 cron만 한국 시간)
rpm -q cronie >/dev/null || dnf install -y -q cronie
systemctl enable -q --now crond
install -d -o postgres -g postgres -m 700 /var/backups/sentinel
cat > /etc/cron.d/sentinel-backup <<'CRON'
CRON_TZ=Asia/Seoul
30 2 * * * postgres /usr/pgsql-17/bin/pg_dump -Fc -d sentinel -f /var/backups/sentinel/sentinel-$(TZ=Asia/Seoul date +\%F).dump && find /var/backups/sentinel -name 'sentinel-*.dump' -mtime +14 -delete
30 2 * * * root tar -czf /var/backups/sentinel/files-$(TZ=Asia/Seoul date +\%F).tgz -C /opt/sentinel files && find /var/backups/sentinel -name 'files-*.tgz' -mtime +14 -delete
CRON
chmod 644 /etc/cron.d/sentinel-backup
SETUP

# ── 3. 올리기 ──
"${SCP[@]}" "$TMP/backend.tgz" "$TMP/web.tgz" "$TMP/backend.env" "$TMP/db.sql" "$TARGET:/tmp/"
remote "APP_PORT='$(val APP_PORT)' bash -s" <<'INSTALL'
set -euo pipefail
runuser -u postgres -- psql -q -v ON_ERROR_STOP=1 -f /tmp/db.sql
cd /opt/sentinel/app
rm -rf backend/app backend/alembic web
tar -xzf /tmp/backend.tgz
mkdir -p web && tar -xzf /tmp/web.tgz -C web
install -m 600 /tmp/backend.env backend/.env
rm -f /tmp/backend.tgz /tmp/web.tgz /tmp/backend.env /tmp/db.sql
# 예전 기본 업로드 디렉터리(backend/data/files)에 파일이 있고 새 디렉터리가 비었으면 한 번만 옮긴다(옮기는 동안 서버는 멈춤)
OLD_FILES=/opt/sentinel/app/backend/data/files
if [ -d "$OLD_FILES" ] && [ -n "$(ls -A "$OLD_FILES")" ] && [ -z "$(ls -A /opt/sentinel/files)" ]; then
  systemctl stop sentinel 2>/dev/null || true
  find "$OLD_FILES" -mindepth 1 -maxdepth 1 -exec mv -t /opt/sentinel/files {} +
  rmdir "$OLD_FILES"
  echo "업로드 파일을 $OLD_FILES 에서 /opt/sentinel/files 로 옮겼습니다."
fi
chown -R sentinel:sentinel /opt/sentinel
cd backend
# pyproject는 시스템 Python만 쓰게 돼 있지만, VM에는 Python 3.15가 없어 uv가 받은 것을 쓴다
export UV_PYTHON_PREFERENCE=only-managed UV_PYTHON_INSTALL_DIR=/opt/sentinel/python UV_CACHE_DIR=/opt/sentinel/.cache/uv
runuser -u sentinel -- env UV_PYTHON_PREFERENCE=$UV_PYTHON_PREFERENCE UV_PYTHON_INSTALL_DIR=$UV_PYTHON_INSTALL_DIR UV_CACHE_DIR=$UV_CACHE_DIR \
  /usr/local/bin/uv sync --frozen --no-dev -q
runuser -u sentinel -- .venv/bin/alembic upgrade head

cat > /etc/systemd/system/sentinel.service <<UNIT
[Unit]
Description=Sentinel 업무관리 대시보드
After=network-online.target postgresql-17.service
Requires=postgresql-17.service

[Service]
User=sentinel
WorkingDirectory=/opt/sentinel/app/backend
# 워커 하나로 운영(로그인 시도 제한·실시간 방송이 프로세스 메모리 기준)
ExecStart=/opt/sentinel/app/backend/.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port $APP_PORT
# 80번처럼 1024 아래 포트(APP_PORT=80)를 root 없이 쓰게 한다
AmbientCapabilities=CAP_NET_BIND_SERVICE
Restart=on-failure

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable -q sentinel
systemctl restart sentinel
firewall-cmd -q --permanent --add-port=$APP_PORT/tcp && firewall-cmd -q --reload
for i in $(seq 1 20); do
  curl -fsS "http://127.0.0.1:$APP_PORT/api/health" && echo && exit 0
  sleep 1
done
journalctl -u sentinel -n 40 --no-pager
exit 1
INSTALL
echo "배포 완료: http://$(val VM_HOST):$(val APP_PORT)"
