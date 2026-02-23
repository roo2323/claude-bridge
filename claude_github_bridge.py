#!/usr/bin/env python3
"""
Claude Code <-> GitHub Issue Bridge

휴대폰 GitHub 앱에서 Issue 댓글로 명령을 보내면,
tmux에서 실행 중인 Claude Code 세션에 전달하고,
응답을 Issue 댓글로 돌려줍니다.

아키텍처:
  Phone GitHub App -> Issue comment
  -> Bridge polls GitHub API (5s)
  -> tmux send-keys -> existing Claude Code session
  -> tmux capture-pane -> capture response
  -> GitHub Issue comment with response
  -> Phone push notification

사용법:
1. config.json 설정 (github_token, github_repo, github_issue_number 등)
2. tmux에서 Claude Code 실행:
   $ tmux new-session -d -s claude-work
   $ tmux send-keys -t claude-work 'claude' Enter
3. 브릿지 실행:
   $ python claude_github_bridge.py
4. GitHub Issue에 댓글로 명령 전송
"""

import subprocess
import time
import json
import re
import os
import logging
import sys
from pathlib import Path
from datetime import datetime, timezone
from typing import Optional

try:
    import requests
except ImportError:
    print("ERROR: 'requests' 패키지가 필요합니다. pip install requests 로 설치하세요.")
    sys.exit(1)

# ─────────────────────────────────────────────
# 기본 설정 (config.json으로 오버라이드)
# ─────────────────────────────────────────────

DEFAULT_CONFIG = {
    # GitHub 인증 토큰 (repo 권한 필요)
    "github_token": "",
    # GitHub 레포 (예: "username/repo-name")
    "github_repo": "",
    # 명령 채널로 사용할 Issue 번호
    "github_issue_number": 1,
    # tmux 세션 이름 (Claude Code가 실행 중인 세션)
    "tmux_session": "claude-work",
    # GitHub API 폴링 간격 (초)
    "poll_interval": 5,
    # Claude Code 응답 대기 최대 시간 (초)
    "response_timeout": 300,
    # 응답 체크 간격 (초)
    "response_check_interval": 3,
    # tmux capture-pane 라인 수
    "capture_lines": 500,
    # GitHub Issue 댓글 최대 길이
    "max_response_length": 60000,
    # 로그 파일
    "log_file": "~/claude-queue/bridge.log",
}


# ─────────────────────────────────────────────
# 설정 로드
# ─────────────────────────────────────────────

def load_config() -> dict:
    """config.json이 있으면 로드하여 기본값에 오버라이드"""
    config = dict(DEFAULT_CONFIG)
    config_path = Path(__file__).parent / "config.json"

    if config_path.exists():
        with open(config_path, 'r', encoding='utf-8') as f:
            user_config = json.load(f)
        config.update(user_config)
        print(f"  config.json 로드됨: {config_path}")
    else:
        print(f"  config.json 없음, 기본값 사용 ({config_path})")

    # ~ 경로 확장
    if isinstance(config.get('log_file'), str):
        config['log_file'] = os.path.expanduser(config['log_file'])

    return config


def validate_config(config: dict):
    """필수 설정값 검증"""
    errors = []
    if not config.get('github_token'):
        errors.append("github_token 이 비어 있습니다.")
    if not config.get('github_repo'):
        errors.append("github_repo 가 비어 있습니다. (예: 'username/repo')")
    if not config.get('github_issue_number'):
        errors.append("github_issue_number 가 설정되지 않았습니다.")
    if not config.get('tmux_session'):
        errors.append("tmux_session 이 비어 있습니다.")
    if errors:
        print("\n[ERROR] config.json 설정 오류:")
        for e in errors:
            print(f"  - {e}")
        sys.exit(1)


# ─────────────────────────────────────────────
# 로깅 설정
# ─────────────────────────────────────────────

def setup_logging(log_file: str) -> logging.Logger:
    log_dir = os.path.dirname(log_file)
    if log_dir:
        os.makedirs(log_dir, exist_ok=True)

    logger = logging.getLogger("github-bridge")
    logger.setLevel(logging.DEBUG)

    # 파일 핸들러
    fh = logging.FileHandler(log_file, encoding='utf-8')
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(logging.Formatter(
        '%(asctime)s [%(levelname)s] %(message)s', datefmt='%Y-%m-%d %H:%M:%S'
    ))

    # 콘솔 핸들러
    ch = logging.StreamHandler()
    ch.setLevel(logging.INFO)
    ch.setFormatter(logging.Formatter('%(asctime)s %(message)s', datefmt='%H:%M:%S'))

    logger.addHandler(fh)
    logger.addHandler(ch)
    return logger


# ─────────────────────────────────────────────
# TmuxController
# claude_bridge.py에서 검증된 코드 그대로 복사 (lines 122-396)
# is_claude_ready, detect_new_response, send_and_capture, _clean_response
# 포함된 battle-tested 버전
# ─────────────────────────────────────────────

class TmuxController:
    """tmux 세션과 상호작용하는 컨트롤러"""

    def __init__(self, session_name: str, capture_lines: int = 500, window: int = 0):
        self.session = session_name
        self.target = f"{session_name}:{window}"  # 명시적으로 윈도우 지정
        self.capture_lines = capture_lines
        self.logger = logging.getLogger("github-bridge")

    def is_alive(self) -> bool:
        """tmux 세션이 존재하는지 확인"""
        result = subprocess.run(
            ["tmux", "has-session", "-t", self.session],
            capture_output=True
        )
        return result.returncode == 0

    def capture_pane(self, lines: Optional[int] = None) -> str:
        """현재 tmux pane 내용을 캡처"""
        n = lines or self.capture_lines
        result = subprocess.run(
            ["tmux", "capture-pane", "-t", self.target, "-p", "-S", f"-{n}"],
            capture_output=True, text=True
        )
        return result.stdout

    def send_keys(self, text: str):
        """tmux 세션에 키 입력 전송"""
        # 특수문자 이스케이프 처리
        # tmux send-keys는 문자열을 그대로 전달
        subprocess.run(
            ["tmux", "send-keys", "-t", self.target, "-l", text],
            check=True
        )
        # Enter 키 전송
        subprocess.run(
            ["tmux", "send-keys", "-t", self.target, "Enter"],
            check=True
        )

    def is_claude_ready(self, pane_content: str) -> bool:
        """
        Claude Code가 입력 대기 상태인지 판별.
        ❯ 프롬프트가 단독으로 (텍스트 없이) 마지막 부근에 나타나면 ready.
        [OMC]와 ⏵ permissions는 항상 하단에 표시되므로 제외.
        """
        ansi_pattern = re.compile(r'\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])')
        clean = ansi_pattern.sub('', pane_content)

        lines = clean.rstrip().split('\n')
        if not lines:
            return False

        # 프롬프트 패턴 (❯ 로 시작하면 입력 대기 상태)
        # 상태 바 바로 위에서 ❯ 가 나타나면 ready
        prompt_patterns = [
            r'^❯',                   # Claude Code 프롬프트 (텍스트 유무 무관)
            r'^›',                   # Claude Code 대체 프롬프트
            r'^.*[\$#]\s*$',         # 셸 프롬프트 (Claude Code 밖)
        ]

        # 하단 상태 바(OMC, permissions)는 항상 표시되므로 건너뜀
        skip_patterns = [
            r'\[OMC\]',
            r'⏵.*permissions',
            r'^[─\-]{10,}$',         # 구분선
            r'ctx:\d+%',             # OMC 줄바꿈된 두 번째 줄
            r'Cache:.*\d+%',         # OMC Cache 표시
            r'session:\d+',          # OMC session 표시
            r'~\$\d+',              # OMC 비용 표시
        ]

        # 아래에서 위로 스캔 (상태 바 건너뛰고 프롬프트 찾기)
        for line in reversed(lines[-10:]):
            stripped = line.strip()
            if not stripped:
                continue
            # 상태 바 라인은 건너뜀
            is_status = False
            for pattern in skip_patterns:
                if re.search(pattern, stripped):
                    is_status = True
                    break
            if is_status:
                continue
            # 프롬프트 패턴 확인
            for pattern in prompt_patterns:
                if re.search(pattern, stripped):
                    return True
            # 프롬프트도 상태 바도 아닌 일반 텍스트 → 아직 처리 중
            return False

        return False

    def detect_new_response(self, before: str, after: str, sent_message: str = "") -> str:
        """
        전송 전/후 pane 내용을 비교하여 새 응답만 추출.
        sent_message를 after에서 찾아 그 이후 내용만 반환.
        """
        # ANSI 코드 제거 후 비교
        ansi_pattern = re.compile(r'\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])')
        clean_after = ansi_pattern.sub('', after)
        after_lines = clean_after.rstrip().split('\n')

        # Strategy 1: 전송한 메시지를 찾아서 그 이후 내용 추출
        if sent_message:
            msg_prefix = sent_message[:40]
            # 아래에서부터 검색 (최신 것을 먼저 찾기)
            for i in range(len(after_lines) - 1, -1, -1):
                if msg_prefix in after_lines[i]:
                    return '\n'.join(after_lines[i + 1:])

        # Strategy 2: 줄 수 비교 (fallback)
        clean_before = ansi_pattern.sub('', before)
        before_lines = clean_before.rstrip().split('\n')
        if len(after_lines) > len(before_lines):
            return '\n'.join(after_lines[len(before_lines):])

        # Strategy 3: 전체 after 반환 (worst case)
        return clean_after

    def send_and_capture(
        self,
        message: str,
        timeout: int = 300,
        check_interval: int = 3
    ) -> dict:
        """
        Claude Code 세션에 메시지를 보내고 응답을 캡처

        Returns:
            {
                "success": bool,
                "response": str,
                "elapsed": int (초),
                "timed_out": bool
            }
        """
        self.logger.info(f"전송: {message[:80]}...")

        # 1) 전송 전 스냅샷
        before_snapshot = self.capture_pane()

        # 2) 현재 Claude가 입력 대기 상태인지 확인
        if not self.is_claude_ready(before_snapshot):
            self.logger.warning("Claude Code가 아직 이전 작업 처리 중입니다")
            # 이전 작업이 끝날 때까지 대기
            wait_elapsed = 0
            while wait_elapsed < timeout:
                time.sleep(check_interval)
                wait_elapsed += check_interval
                current = self.capture_pane()
                if self.is_claude_ready(current):
                    before_snapshot = current
                    break
            else:
                return {
                    "success": False,
                    "response": "Claude Code가 이전 작업을 처리 중이라 새 요청을 보낼 수 없습니다.",
                    "elapsed": wait_elapsed,
                    "timed_out": True
                }

        # 3) 메시지 전송
        self.send_keys(message)
        self.logger.debug("키 전송 완료, 응답 대기 중...")

        # 4) 최소 대기 (Claude가 메시지를 받고 처리 시작할 시간)
        time.sleep(5)

        # 5) 응답 완료 대기 (content stability + prompt detection)
        elapsed = 5
        last_content = None
        stable_count = 0
        while elapsed < timeout:
            time.sleep(check_interval)
            elapsed += check_interval

            current = self.capture_pane()

            # 화면 내용이 변하고 있으면 아직 처리 중
            if current == last_content:
                stable_count += 1
            else:
                stable_count = 0
            last_content = current

            # 화면이 안정적(2회 이상 동일) + 프롬프트 감지 → 진짜 완료
            if stable_count >= 2 and self.is_claude_ready(current):
                response = self.detect_new_response(before_snapshot, current, message)
                response = self._clean_response(response)
                self.logger.info(f"응답 수신 ({elapsed}초, {len(response)}자)")
                return {
                    "success": True,
                    "response": response,
                    "elapsed": elapsed,
                    "timed_out": False
                }

        # 타임아웃 - 그래도 현재까지의 내용은 반환
        current = self.capture_pane()
        partial = self.detect_new_response(before_snapshot, current, message)
        partial = self._clean_response(partial)

        self.logger.warning(f"타임아웃 ({timeout}초). 부분 응답 반환.")
        return {
            "success": True,
            "response": partial + "\n\n[타임아웃: 응답이 아직 진행 중일 수 있습니다]",
            "elapsed": timeout,
            "timed_out": True
        }

    def _clean_response(self, text: str) -> str:
        """ANSI 코드 제거 및 텍스트 정리"""
        # ANSI 이스케이프 시퀀스 제거
        ansi_pattern = re.compile(r'\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])')
        text = ansi_pattern.sub('', text)

        # \r 제거
        text = text.replace('\r', '')

        # 연속 빈 줄 정리
        text = re.sub(r'\n{3,}', '\n\n', text)

        lines = text.split('\n')

        # Strip trailing prompt and status lines (아래에서 위로)
        while lines:
            last = lines[-1].strip()
            if not last:
                lines.pop()
                continue
            # Shell prompt ($ 또는 # 으로 끝남)
            if re.match(r'^.*[\$#]\s*$', last):
                lines.pop()
                continue
            # Claude Code prompt line (❯ 로 시작하면 무조건 제거)
            if last.startswith('❯') or last.startswith('›'):
                lines.pop()
                continue
            # OMC status line
            if '[OMC]' in last:
                lines.pop()
                continue
            # Permission mode indicator
            if '⏵' in last and 'permissions' in last:
                lines.pop()
                continue
            # Horizontal separator line (─ 반복)
            if re.match(r'^[─\-]{10,}$', last):
                lines.pop()
                continue
            # Stop hook 라인 제거
            if 'stop hook' in last.lower() or 'Stop hook' in last:
                lines.pop()
                continue
            if '⎿' in last and 'hook' in last.lower():
                lines.pop()
                continue
            break

        # Claude Code 출력 마커 (⏺) 정리
        cleaned = []
        for line in lines:
            stripped = line.strip()
            # ⏺ Ran N stop hooks / stop hook prevented 제거
            if re.match(r'^⏺\s+Ran\s+\d+\s+stop\s+hook', stripped):
                continue
            if '⎿' in stripped and 'hook' in stripped.lower():
                continue
            # ⏺ 접두사 제거 (응답 내용만 남김)
            if stripped.startswith('⏺ '):
                cleaned.append(stripped[2:])
            elif stripped == '⏺':
                continue
            else:
                cleaned.append(line)

        text = '\n'.join(cleaned)
        return text.strip()


# ─────────────────────────────────────────────
# GitHub API 클라이언트
# ─────────────────────────────────────────────

class GitHubChat:
    """GitHub Issue를 채팅 채널로 사용하는 클라이언트"""

    def __init__(self, token: str, repo: str, issue_number: int, max_response_length: int = 60000):
        self.token = token
        self.repo = repo  # "owner/repo" 형식
        self.issue_number = issue_number
        self.max_response_length = max_response_length
        self.logger = logging.getLogger("github-bridge")

        self.base_url = "https://api.github.com"
        self.headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github.v3+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

        # 봇 username (로깅/표시용으로만 사용, 필터링에는 사용하지 않음)
        self.bot_username: Optional[str] = None

        # 브릿지가 직접 게시한 댓글 ID 추적 (필터링용)
        self.my_comment_ids: set = set()

        self._init_bot_identity()

    def _init_bot_identity(self):
        """봇 자신의 GitHub username 확인 (로깅 목적)"""
        try:
            username = self.get_bot_username()
            self.bot_username = username
            self.logger.info(f"GitHub 봇 계정: @{username}")
        except Exception as e:
            self.logger.warning(f"GitHub username 조회 실패 (계속 진행): {e}")

    def _check_rate_limit(self, response: requests.Response):
        """API Rate Limit 헤더 확인 및 경고"""
        remaining = response.headers.get('X-RateLimit-Remaining')
        limit = response.headers.get('X-RateLimit-Limit')
        if remaining is not None and limit is not None:
            remaining_int = int(remaining)
            limit_int = int(limit)
            # 남은 요청이 10% 미만이면 경고
            if remaining_int < limit_int * 0.1:
                self.logger.warning(
                    f"GitHub API Rate Limit 부족: {remaining_int}/{limit_int} 남음. "
                    "폴링 간격을 늘리는 것을 권장합니다."
                )

    def get_bot_username(self) -> str:
        """인증된 사용자(봇)의 GitHub username 조회"""
        url = f"{self.base_url}/user"
        resp = requests.get(url, headers=self.headers, timeout=10)
        resp.raise_for_status()
        return resp.json()['login']

    def get_comments(self, since: Optional[str] = None) -> list:
        """
        Issue 댓글 목록 조회

        Args:
            since: ISO8601 형식 타임스탬프 (이 시간 이후 댓글만 반환)
        Returns:
            댓글 dict 리스트
        """
        url = f"{self.base_url}/repos/{self.repo}/issues/{self.issue_number}/comments"
        params: dict = {"per_page": 100}
        if since:
            params["since"] = since

        try:
            resp = requests.get(url, headers=self.headers, params=params, timeout=10)
            self._check_rate_limit(resp)
            resp.raise_for_status()
            return resp.json()
        except requests.exceptions.RequestException as e:
            self.logger.error(f"댓글 조회 실패: {e}")
            return []

    def post_comment(self, body: str) -> Optional[dict]:
        """
        Issue에 댓글 작성

        Args:
            body: 댓글 내용 (마크다운 지원)
        Returns:
            생성된 댓글 dict (실패시 None)
        """
        # 길이 초과 시 잘라내기
        if len(body) > self.max_response_length:
            truncate_note = (
                f"\n\n---\n"
                f"> **[경고]** 응답이 너무 길어 잘렸습니다. "
                f"({len(body)}자 중 {self.max_response_length}자만 표시)"
            )
            cutoff = self.max_response_length - len(truncate_note)
            body = body[:cutoff] + truncate_note

        url = f"{self.base_url}/repos/{self.repo}/issues/{self.issue_number}/comments"
        payload = {"body": body}

        try:
            resp = requests.post(url, headers=self.headers, json=payload, timeout=15)
            self._check_rate_limit(resp)
            resp.raise_for_status()
            comment = resp.json()
            self.my_comment_ids.add(comment['id'])
            self.logger.debug(f"댓글 게시 완료: #{comment['id']}")
            return comment
        except requests.exceptions.RequestException as e:
            self.logger.error(f"댓글 게시 실패: {e}")
            return None

    def is_my_comment(self, comment_id: int) -> bool:
        """브릿지가 직접 게시한 댓글인지 확인"""
        return comment_id in self.my_comment_ids

    def close_issue(self):
        """현재 Issue를 close"""
        url = f"{self.base_url}/repos/{self.repo}/issues/{self.issue_number}"
        resp = requests.patch(url, headers=self.headers, json={"state": "closed"}, timeout=10)
        resp.raise_for_status()
        self.logger.info(f"Issue #{self.issue_number} closed")

    def create_new_issue(self) -> int:
        """새 Issue를 생성하고 번호를 반환"""
        url = f"{self.base_url}/repos/{self.repo}/issues"
        payload = {
            "title": "Claude Code Remote Control",
            "body": (
                "이 Issue의 댓글로 Claude Code에 명령을 전달합니다.\n\n"
                "**특수 명령:**\n"
                "- `/ping` - 연결 확인\n"
                "- `/status` - 브릿지 상태 조회\n"
                "- `/new` - 새 Issue로 전환 (채팅 초기화)\n"
                "- `/stop` - 브릿지 종료"
            )
        }
        resp = requests.post(url, headers=self.headers, json=payload, timeout=10)
        resp.raise_for_status()
        new_number = resp.json()['number']
        self.logger.info(f"새 Issue #{new_number} 생성")
        return new_number

    def rotate_issue(self) -> int:
        """현재 Issue close + 새 Issue 생성, config.json 업데이트, 새 번호 반환"""
        old_number = self.issue_number
        new_number = self.create_new_issue()
        self.post_comment(
            f"### 채팅 이동\n\n"
            f"새 Issue로 이동합니다 → **#{new_number}**"
        )
        self.close_issue()
        self.issue_number = new_number
        self.my_comment_ids.clear()
        # config.json에 새 Issue 번호 저장 (재시작 시 유지)
        self._save_issue_number(new_number)
        self.logger.info(f"Issue 교체: #{old_number} → #{new_number}")
        return new_number

    def _save_issue_number(self, number: int):
        """config.json의 github_issue_number를 업데이트"""
        config_path = Path(__file__).parent / "config.json"
        try:
            with open(config_path, 'r', encoding='utf-8') as f:
                config = json.load(f)
            config['github_issue_number'] = number
            with open(config_path, 'w', encoding='utf-8') as f:
                json.dump(config, f, indent=2, ensure_ascii=False)
            self.logger.debug(f"config.json 업데이트: issue_number={number}")
        except Exception as e:
            self.logger.warning(f"config.json 업데이트 실패: {e}")

    def add_reaction(self, comment_id: int, reaction: str) -> bool:
        """
        댓글에 이모지 리액션 추가

        Args:
            comment_id: 댓글 ID
            reaction: GitHub reaction 이름
                      (+1, -1, laugh, confused, heart, hooray, rocket, eyes)
        Returns:
            성공 여부
        """
        url = (
            f"{self.base_url}/repos/{self.repo}"
            f"/issues/comments/{comment_id}/reactions"
        )
        payload = {"content": reaction}

        try:
            resp = requests.post(url, headers=self.headers, json=payload, timeout=10)
            self._check_rate_limit(resp)
            # 201 Created 또는 200 OK (이미 있으면)
            return resp.status_code in (200, 201)
        except requests.exceptions.RequestException as e:
            self.logger.debug(f"리액션 추가 실패 (comment={comment_id}): {e}")
            return False

    def format_response_comment(
        self,
        original_message: str,
        response: str,
        elapsed: int,
        timed_out: bool = False,
        success: bool = True
    ) -> str:
        """
        Claude Code 응답을 GitHub 마크다운 댓글로 포맷

        Returns:
            마크다운 형식의 댓글 문자열
        """
        status_icon = "✅" if success and not timed_out else ("⏰" if timed_out else "❌")
        title = f"### {status_icon} Claude Code 응답"

        # 요청 메시지 (너무 길면 자름)
        display_msg = original_message
        if len(display_msg) > 200:
            display_msg = display_msg[:197] + "..."

        header = (
            f"{title}\n\n"
            f"**요청**: `{display_msg}`  \n"
            f"**소요**: {elapsed}초\n\n"
            f"---\n\n"
        )

        body = response if response else "_응답 없음_"
        footer = "\n\n---\n*via Claude Code Bridge*"

        return header + body + footer


# ─────────────────────────────────────────────
# 특수 명령 처리
# ─────────────────────────────────────────────

def handle_special_command(
    command: str,
    tmux: TmuxController,
    start_time: float
) -> Optional[str]:
    """
    /status, /ping, /stop 등 특수 명령 처리

    Returns:
        응답 문자열 (일반 명령이면 None 반환)
        '/stop' 이면 '__STOP__' 반환
    """
    cmd = command.strip().lower()

    if cmd == '/ping':
        now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        return f"pong\n\n현재 시각: `{now}`"

    if cmd == '/status':
        uptime_sec = int(time.time() - start_time)
        uptime_str = _format_uptime(uptime_sec)
        tmux_alive = tmux.is_alive()
        tmux_status = "실행 중" if tmux_alive else "오프라인"

        if tmux_alive:
            pane = tmux.capture_pane(lines=5)
            claude_ready = tmux.is_claude_ready(pane)
            claude_status = "대기 중 (입력 가능)" if claude_ready else "처리 중"
        else:
            claude_status = "N/A (tmux 없음)"

        return (
            f"### 브릿지 상태\n\n"
            f"| 항목 | 값 |\n"
            f"|------|----|\n"
            f"| 업타임 | {uptime_str} |\n"
            f"| tmux 세션 (`{tmux.session}`) | {tmux_status} |\n"
            f"| Claude Code 상태 | {claude_status} |\n"
            f"| 현재 시각 | {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} |"
        )

    if cmd == '/stop':
        return '__STOP__'

    if cmd == '/new':
        return '__NEW__'

    return None  # 특수 명령 아님


def _format_uptime(seconds: int) -> str:
    """초를 사람이 읽기 좋은 형식으로 변환"""
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours > 0:
        return f"{hours}시간 {minutes}분"
    elif minutes > 0:
        return f"{minutes}분 {secs}초"
    else:
        return f"{secs}초"


def extract_message_text(comment_body: str) -> str:
    """
    GitHub 댓글에서 실제 명령 텍스트를 추출.
    앞뒤 공백만 정리하고 내용은 그대로 보존.
    """
    return comment_body.strip()


# ─────────────────────────────────────────────
# 메인 루프
# ─────────────────────────────────────────────

def main():
    print()
    print("=" * 50)
    print("  Claude Code <-> GitHub Issue Bridge")
    print("=" * 50)
    print()

    # 설정 로드 및 검증
    config = load_config()
    validate_config(config)

    # 로깅 초기화
    logger = setup_logging(config['log_file'])

    print(f"  tmux 세션     : {config['tmux_session']}")
    print(f"  GitHub 레포   : {config['github_repo']}")
    print(f"  Issue 번호    : #{config['github_issue_number']}")
    print(f"  폴링 간격     : {config['poll_interval']}초")
    print()

    # TmuxController 초기화
    tmux = TmuxController(
        session_name=config['tmux_session'],
        capture_lines=config['capture_lines']
    )

    # tmux 세션 존재 확인
    if not tmux.is_alive():
        logger.error(f"tmux 세션 '{config['tmux_session']}' 을(를) 찾을 수 없습니다!")
        print()
        print("  다음 명령으로 먼저 Claude Code를 실행하세요:")
        print(f"    $ tmux new-session -d -s {config['tmux_session']}")
        print(f"    $ tmux send-keys -t {config['tmux_session']} 'claude' Enter")
        print()
        sys.exit(1)

    logger.info(f"tmux 세션 '{config['tmux_session']}' 연결 확인")

    # GitHubChat 초기화 (인증 및 봇 username 조회)
    try:
        github = GitHubChat(
            token=config['github_token'],
            repo=config['github_repo'],
            issue_number=config['github_issue_number'],
            max_response_length=config['max_response_length']
        )
    except Exception as e:
        logger.error(f"GitHub 초기화 실패: {e}")
        sys.exit(1)

    # 시작 시각 기록 (업타임 계산용)
    start_time = time.time()

    # 초기 상태 기록 (기존 댓글 건너뛰기)
    # since 파라미터 방식: 현재 시각 이후 댓글만 처리
    last_check_time = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    processed_comment_ids: set = set()

    # 기존 댓글 ID 미리 수집 (재시작 시 중복 처리 방지)
    existing_comments = github.get_comments()
    for c in existing_comments:
        processed_comment_ids.add(c['id'])
    logger.info(f"기존 댓글 {len(processed_comment_ids)}개 건너뜀")

    # 시작 알림 댓글 게시
    issue_url = (
        f"https://github.com/{config['github_repo']}"
        f"/issues/{config['github_issue_number']}"
    )
    start_msg = (
        f"### Claude Code Bridge 시작됨\n\n"
        f"| 항목 | 값 |\n"
        f"|------|----|\n"
        f"| tmux 세션 | `{config['tmux_session']}` |\n"
        f"| 시작 시각 | `{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}` |\n\n"
        f"이 Issue에 댓글을 달면 Claude Code에 전달됩니다.\n\n"
        f"**특수 명령**: `/status`, `/ping`, `/new` (채팅 초기화), `/stop`"
    )
    # 시작 댓글 게시 - ID는 post_comment 내부에서 my_comment_ids에 자동 추가됨
    github.post_comment(start_msg)

    logger.info("폴링 시작... (Ctrl+C로 중지)")
    print(f"  채팅 URL: {issue_url}")
    print()

    try:
        while True:
            # tmux 세션 생존 확인
            if not tmux.is_alive():
                logger.error("tmux 세션이 종료되었습니다!")
                github.post_comment(
                    "### Bridge 오류\n\n"
                    f"tmux 세션 `{config['tmux_session']}` 이 종료되었습니다. "
                    "브릿지를 중단합니다."
                )
                break

            # 새 댓글 조회 (since 파라미터로 효율적 조회)
            new_comments = github.get_comments(since=last_check_time)

            # last_check_time 업데이트 (다음 폴링에서 이번에 받은 것 이후만 조회)
            last_check_time = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')

            for comment in new_comments:
                comment_id = comment['id']
                author = comment['user']['login']

                # 이미 처리한 댓글 건너뜀
                if comment_id in processed_comment_ids:
                    continue
                processed_comment_ids.add(comment_id)

                # 브릿지가 직접 게시한 댓글 건너뜀
                if github.is_my_comment(comment_id):
                    logger.debug(f"브릿지 게시 댓글 무시: #{comment_id}")
                    continue

                message_body = comment.get('body', '').strip()
                if not message_body:
                    continue

                logger.info(f"새 댓글 from @{author}: {message_body[:60]}...")

                # 명령 수신 확인 리액션 (눈 모양: 확인 중)
                github.add_reaction(comment_id, 'eyes')

                # 메시지 텍스트 추출
                message_text = extract_message_text(message_body)

                # 특수 명령 처리
                special_result = handle_special_command(
                    message_text, tmux, start_time
                )

                if special_result == '__STOP__':
                    # /stop 명령: 종료
                    github.add_reaction(comment_id, '+1')
                    github.post_comment(
                        "### Bridge 종료\n\n"
                        f"`/stop` 명령을 받아 브릿지를 종료합니다.  \n"
                        f"종료 시각: `{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}`"
                    )
                    logger.info("/stop 명령으로 종료")
                    return

                elif special_result == '__NEW__':
                    # /new 명령: 새 Issue로 전환
                    github.add_reaction(comment_id, '+1')
                    new_number = github.rotate_issue()
                    # 새 Issue에 시작 알림
                    github.post_comment(start_msg)
                    # 폴링 상태 초기화
                    processed_comment_ids.clear()
                    last_check_time = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
                    issue_url = f"https://github.com/{config['github_repo']}/issues/{new_number}"
                    logger.info(f"/new → Issue #{new_number} ({issue_url})")
                    print(f"  새 채팅 URL: {issue_url}")

                elif special_result is not None:
                    # /status, /ping 등 특수 명령 응답
                    github.post_comment(special_result)
                    github.add_reaction(comment_id, '+1')

                else:
                    # 일반 메시지 → Claude Code에 전달
                    try:
                        result = tmux.send_and_capture(
                            message=message_text,
                            timeout=config['response_timeout'],
                            check_interval=config['response_check_interval']
                        )

                        # 응답 댓글 포맷 및 게시
                        comment_body = github.format_response_comment(
                            original_message=message_text,
                            response=result['response'],
                            elapsed=result['elapsed'],
                            timed_out=result['timed_out'],
                            success=result['success']
                        )
                        github.post_comment(comment_body)

                        # 성공/실패 리액션
                        if result['success']:
                            github.add_reaction(comment_id, '+1')
                        else:
                            github.add_reaction(comment_id, '-1')

                        # 콘솔 출력 (로컬 확인용)
                        print(f"{'─' * 50}")
                        print(f"@{author}: {message_text[:80]}")
                        print(f"응답 ({result['elapsed']}초):")
                        print(result['response'][:500])
                        print(f"{'─' * 50}\n")

                    except Exception as e:
                        logger.error(f"Claude Code 전달 실패: {e}")
                        github.post_comment(
                            f"### 오류 발생\n\n"
                            f"**요청**: `{message_text[:100]}`\n\n"
                            f"**오류**: `{e}`"
                        )
                        github.add_reaction(comment_id, '-1')

            time.sleep(config['poll_interval'])

    except KeyboardInterrupt:
        print()
        logger.info("사용자에 의해 중지됨")
        github.post_comment(
            "### Bridge 중지됨\n\n"
            f"사용자가 브릿지를 중지했습니다.  \n"
            f"중지 시각: `{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}`"
        )


if __name__ == '__main__':
    main()
