# Claude Bridge

휴대폰 GitHub 앱에서 Claude Code를 원격 제어합니다.

```
📱 폰 GitHub 앱 → Issue 댓글 작성
                     ↓
💻 로컬 브릿지가 폴링으로 감지 (5초)
                     ↓
📺 tmux send-keys → Claude Code 세션에 입력
                     ↓
📋 tmux capture-pane → 응답 캡처
                     ↓
📱 Issue에 응답 댓글 → 폰 Push 알림
```

## 빠른 시작

```bash
# 1. 클론
git clone https://github.com/roo2323/claude-bridge.git
cd claude-bridge

# 2. 초기 설정 (1회)
./setup.sh

# 3. 실행
./start.sh ~/my-project
```

`setup.sh`가 자동으로 처리하는 것:
- Python 가상환경 + 의존성 설치
- GitHub Token 검증
- Private repo (`claude-remote`) 생성
- Issue 생성
- `config.json` 생성

## 사용법

### 실행

```bash
./start.sh ~/projects/pdp-api
```

### 휴대폰에서 원격 제어

1. GitHub 앱에서 `claude-remote` 리포의 Issue 열기
2. 댓글로 명령 작성 (예: "API 에러 처리 추가해줘")
3. 잠시 후 응답 댓글 도착 + Push 알림

### 특수 명령

| 명령 | 설명 |
|------|------|
| `/ping` | 연결 확인 |
| `/status` | 브릿지 상태 조회 |
| `/new` | 새 Issue로 전환 (채팅 초기화) |
| `/stop` | 브릿지 종료 |

## 일상 워크플로우

```bash
# 출근 → 시작
./start.sh ~/projects/pdp-api
tmux attach -t claude-work    # 직접 작업

# 자리 비움 → Ctrl+B, D (detach)

# 외출 중 → 폰 GitHub 앱에서 Issue 댓글로 명령
#   "아까 그 API 에러 처리 추가해줘"
#   → 잠시 후 응답 댓글 + Push 알림

# 복귀
tmux attach -t claude-work    # 이어서 작업
```

## 대화 예시

```
┌─ Issue #1: "Claude Code Remote Control" ──────────────┐
│                                                        │
│ 🤖 Claude Code Bridge 시작됨                          │
│                                                        │
│ 🧑 PDP 컴포넌트에서 null 체크 추가해줘                │
│ 👀                                                     │
│                                                        │
│ 🤖 ✅ Claude Code 응답 (23초)                         │
│    ProductDetailPage.java에 null 체크를 추가했습니다   │
│    ...                                                 │
│                                                        │
│ 🧑 ㅇㅋ 그럼 테스트도 작성해                          │
│                                                        │
│ 🤖 ✅ Claude Code 응답 (45초)                         │
│    ...                                                 │
└────────────────────────────────────────────────────────┘
```

## tmux 세션 관리

```bash
# 직접 접속
tmux attach -t claude-work

# 자리 비움 (detach)
Ctrl+B, D

# 브릿지 로그 확인
tmux select-window -t claude-work:bridge

# 종료
tmux kill-session -t claude-work
```

## 보안

- **반드시 Private 레포** 사용 (대화 내용 보호)
- 토큰은 `config.json`에 저장되며 `.gitignore`로 제외됨
- Fine-grained token 사용 시 해당 레포만 권한 부여 가능

## 트러블슈팅

| 증상 | 원인 | 해결 |
|------|------|------|
| 댓글 감지 안 됨 | GitHub API 차단 | `curl https://api.github.com` 확인 |
| 응답이 안 옴 | tmux 세션 종료됨 | `tmux ls`로 확인 후 재시작 |
| 타임아웃 | Claude 작업이 오래 걸림 | config.json의 `response_timeout` 늘리기 |

## 요구사항

- macOS / Linux
- Python 3.8+
- tmux
- Claude Code CLI (`claude`)
- GitHub Personal Access Token (`repo` scope)

## 파일 구조

```
claude-bridge/
├── claude_github_bridge.py   # 메인 브릿지
├── setup.sh                  # 초기 설정 (1회)
├── start.sh                  # 원클릭 시작
├── config.json               # 설정 (setup.sh가 생성, git 제외)
└── README.md
```
