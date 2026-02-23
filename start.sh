#!/bin/bash

# ──────────────────────────────────────────
# Claude Code + GitHub Bridge 원클릭 시작
# ──────────────────────────────────────────
# 사용법: ./start.sh [프로젝트 디렉토리]

SESSION="claude-work"
PROJECT_DIR="${1:-.}"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

echo ""
echo "======================================================"
echo "  Claude Code + GitHub Bridge 시작"
echo "======================================================"
echo ""

# 1) 로그 디렉토리
mkdir -p ~/claude-queue
echo "[OK] 로그 디렉토리 준비됨"

# 2) tmux 세션 확인/생성
if tmux has-session -t "$SESSION" 2>/dev/null; then
    echo "[OK] tmux 세션 '$SESSION' 이미 실행 중"
else
    echo "[..] tmux 세션 생성 중..."
    tmux new-session -d -s "$SESSION" -c "$PROJECT_DIR"
    sleep 1
    tmux send-keys -t "$SESSION" "cd $PROJECT_DIR && claude --dangerously-skip-permissions" Enter
    echo "[OK] Claude Code 시작됨 (프로젝트: $PROJECT_DIR)"
    sleep 3
fi

# 3) 브릿지를 별도 tmux 윈도우에서 실행
BRIDGE_WINDOW="bridge"

if tmux list-windows -t "$SESSION" | grep -q "$BRIDGE_WINDOW"; then
    echo "[OK] 브릿지 윈도우 이미 실행 중"
else
    tmux new-window -t "$SESSION" -n "$BRIDGE_WINDOW"
    tmux send-keys -t "$SESSION:$BRIDGE_WINDOW" "cd $SCRIPT_DIR && .venv/bin/python claude_github_bridge.py" Enter
    echo "[OK] 브릿지 시작됨"
fi

echo ""
echo "------------------------------------------------------"
echo "  직접 작업  : tmux attach -t $SESSION"
echo "  브릿지 로그: tmux select-window -t $SESSION:$BRIDGE_WINDOW"
echo "  자리 비움  : Ctrl+B, D (detach)"
echo "  종료       : tmux kill-session -t $SESSION"
echo "------------------------------------------------------"
echo ""
