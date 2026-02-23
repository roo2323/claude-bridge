#!/bin/bash

# ──────────────────────────────────────────
# Claude Bridge 초기 설정
# ──────────────────────────────────────────
# 팀원이 clone 후 1회 실행하면 됩니다.

set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

echo ""
echo "======================================================"
echo "  Claude Bridge 초기 설정"
echo "======================================================"
echo ""

# 1) Python venv 및 의존성
if [ ! -d ".venv" ]; then
    echo "[..] Python 가상환경 생성 중..."
    python3 -m venv .venv
    echo "[OK] .venv 생성됨"
fi

echo "[..] 의존성 설치 중..."
.venv/bin/pip install -q requests
echo "[OK] requests 설치됨"

# 2) GitHub Token 입력
echo ""
echo "------------------------------------------------------"
echo "  GitHub Personal Access Token이 필요합니다."
echo ""
echo "  생성 방법:"
echo "    1. https://github.com/settings/tokens 접속"
echo "    2. Generate new token (classic) 클릭"
echo "    3. Scopes: 'repo' 체크"
echo "    4. Generate token -> 토큰 복사"
echo "------------------------------------------------------"
echo ""
read -p "  GitHub Token (ghp_...): " GITHUB_TOKEN

if [ -z "$GITHUB_TOKEN" ]; then
    echo "[ERROR] 토큰이 비어있습니다."
    exit 1
fi

# 3) 토큰 검증 및 username 확인
echo "[..] 토큰 검증 중..."
USERNAME=$(curl -s -H "Authorization: Bearer $GITHUB_TOKEN" https://api.github.com/user | python3 -c "import sys,json; print(json.load(sys.stdin).get('login',''))" 2>/dev/null)

if [ -z "$USERNAME" ]; then
    echo "[ERROR] 토큰이 유효하지 않습니다."
    exit 1
fi
echo "[OK] GitHub 계정: @$USERNAME"

# 4) Private repo 생성
REPO_NAME="claude-remote"
FULL_REPO="$USERNAME/$REPO_NAME"

echo "[..] Private 리포 '$FULL_REPO' 생성 중..."
REPO_RESULT=$(curl -s -X POST -H "Authorization: Bearer $GITHUB_TOKEN" \
    -H "Accept: application/vnd.github.v3+json" \
    https://api.github.com/user/repos \
    -d "{\"name\":\"$REPO_NAME\",\"description\":\"Claude Code Remote Control\",\"private\":true,\"auto_init\":true}" 2>/dev/null)

REPO_EXISTS=$(echo "$REPO_RESULT" | python3 -c "import sys,json; d=json.load(sys.stdin); print('exists' if 'already exists' in str(d.get('errors','')) else 'ok')" 2>/dev/null)

if [ "$REPO_EXISTS" = "exists" ]; then
    echo "[OK] 리포 '$FULL_REPO' 이미 존재 (재사용)"
else
    echo "[OK] 리포 생성됨: https://github.com/$FULL_REPO"
fi

# 5) Issue 생성
echo "[..] Issue 생성 중..."
ISSUE_NUM=$(curl -s -X POST -H "Authorization: Bearer $GITHUB_TOKEN" \
    -H "Accept: application/vnd.github.v3+json" \
    "https://api.github.com/repos/$FULL_REPO/issues" \
    -d '{"title":"Claude Code Remote Control","body":"이 Issue의 댓글로 Claude Code에 명령을 전달합니다.\n\n**특수 명령:**\n- `/ping` - 연결 확인\n- `/status` - 브릿지 상태 조회\n- `/new` - 새 Issue로 전환\n- `/stop` - 브릿지 종료"}' \
    | python3 -c "import sys,json; print(json.load(sys.stdin).get('number',''))" 2>/dev/null)

if [ -z "$ISSUE_NUM" ]; then
    ISSUE_NUM=1
    echo "[OK] 기존 Issue 사용: #$ISSUE_NUM"
else
    echo "[OK] Issue #$ISSUE_NUM 생성됨"
fi

# 6) config.json 생성
cat > config.json << CONF
{
  "github_token": "$GITHUB_TOKEN",
  "github_repo": "$FULL_REPO",
  "github_issue_number": $ISSUE_NUM,
  "tmux_session": "claude-work",
  "poll_interval": 5,
  "response_timeout": 300,
  "response_check_interval": 3,
  "capture_lines": 500,
  "max_response_length": 60000,
  "log_file": "~/claude-queue/bridge.log"
}
CONF
echo "[OK] config.json 생성됨"

# 7) 완료
echo ""
echo "======================================================"
echo "  설정 완료!"
echo "======================================================"
echo ""
echo "  사용법:"
echo "    ./start.sh [프로젝트 경로]"
echo ""
echo "  예시:"
echo "    ./start.sh ~/my-project"
echo ""
echo "  채팅 URL:"
echo "    https://github.com/$FULL_REPO/issues/$ISSUE_NUM"
echo ""
echo "  휴대폰 GitHub 앱에서 위 URL의 댓글로 명령을 보내세요."
echo "======================================================"
echo ""
