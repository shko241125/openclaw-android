#!/usr/bin/env bash
# 5턴 멀티턴 시나리오 테스트.
# 같은 session_id로 /chat을 순차 호출한다. 서버가 동기적으로 ReAct 루프를 끝까지 실행하므로
# 각 curl 호출은 자연히 이전 턴이 끝난 뒤 다음 턴을 보내는 구조가 된다.
#
# 사용법:
#   AGENT_URL=http://localhost:8080 ./multiturn_test.sh [session_id] [user_id]

set -euo pipefail

AGENT_URL="${AGENT_URL:-http://localhost:8080}"
SESSION_ID="${1:-multiturn-demo-$(date +%s)}"
USER_ID="${2:-default}"

echo "=== session_id=${SESSION_ID} user_id=${USER_ID} target=${AGENT_URL} ==="

pretty() {
  if command -v jq >/dev/null 2>&1; then
    jq .
  else
    cat
  fi
}

send_turn() {
  local n="$1"
  local task="$2"
  echo ""
  echo "--- 턴 ${n}: ${task}"
  curl -sS -X POST "${AGENT_URL}/chat" \
    -H 'Content-Type: application/json' \
    -d "$(cat <<EOF
{"task": "${task}", "session_id": "${SESSION_ID}", "user_id": "${USER_ID}", "use_history": true}
EOF
)" | pretty
}

send_turn 1 "현재 폴더의 파일 목록을 ls로 보여줘."

send_turn 2 "방금 확인한 파일 목록을 바탕으로 어떤 파일들이 있는지 분석해서 설명해줘."

send_turn 3 "test 폴더를 만들고, 그 안에 실행하면 hello world를 출력하는 hello.py를 작성해줘."

send_turn 4 "test 폴더 안의 hello.py를 실행해서 그 출력 결과를 보여줘."

send_turn 5 "지금까지 이 세션에서 한 작업 전체를 요약해줘."

echo ""
echo "=== 완료: session_id=${SESSION_ID} ==="
