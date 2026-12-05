#!/usr/bin/env bash
# 方舟大脑仓库安全闸门（COO 2026-12-06）
# 用法：
#   repo-guard.sh --staged              预提交：扫描暂存区
#   repo-guard.sh --range <range>        预推送：扫描提交范围（如 fork/main..main）
#   repo-guard.sh --tree <rev>           扫描某提交树
# 退出码：0 通过 / 1 拦截
# 绕过：GUARD_BYPASS=1（会写 .git/guard-bypass.log，仍会打印风险清单）
set -uo pipefail

MODE="${1:---staged}"
ARG="${2:-}"
BYPASS="${GUARD_BYPASS:-0}"
MAX_WARN=$((50*1024*1024))    # 50MB 警告并拦截
MAX_HARD=$((100*1024*1024))   # 100MB GitHub 硬限
LOG="$(git rev-parse --git-dir 2>/dev/null || echo .git)/guard-bypass.log"

# ---------- 规则 ----------
# 1) 路径黑名单（命中即拦）
PATH_DENY='(^|/)\.env($|\.(bak|old|local|prod|stage|test|dev))|(^|/)\.backup/|(^|/)corpus/|(^|/)node_modules/|\.(pem|p12|pfx|jks|keystore)$|(^|/)id_(rsa|dsa|ecdsa|ed25519)(\.|$)|(^|/)[^/]*(credential|secret)[^/]*\.(json|ya?ml|txt|env)$'
# 2) 允许例外
PATH_ALLOW='(^|/)\.env\.(example|sample|template)$|(^|/)bridge/accounts\.example\.json$|(^|/).*\.example\.(json|ya?ml|env)$'

# 3) 内容特征（高置信度密钥）
SECRET_PATTERNS=(
  'AKID[A-Za-z0-9]{13,}'
  'sk-[A-Za-z0-9_-]{20,}'
  'gh[pousr]_[A-Za-z0-9]{30,}'
  '-----BEGIN [A-Z ]*PRIVATE KEY-----'
  '(sk|pk)_(live|test)_[A-Za-z0-9]{16,}'
  'xox[baprs]-[A-Za-z0-9-]{10,}'
)
# 键值型：需要"键名像密钥 + 值够长"，降低误报
KV_PATTERN='(?i)(api[_-]?key|app[_-]?key|secret|token|passwd|password|access[_-]?key)[[:space:]]*[:=][[:space:]]*["'"'"']?[A-Za-z0-9/+_.-]{16,}'

fail=0
declare -a HITS=()

add_hit() { HITS+=("$1"); fail=1; }

# ---------- 取文件清单 ----------
collect_staged() {
  git diff --cached --name-only --diff-filter=ACMR
}
collect_range() {
  local r="$1"
  git diff --name-only --diff-filter=ACMR "$r"
}
collect_tree() {
  git ls-tree -r --name-only "$1"
}

check_path() {
  local p="$1"
  if echo "$p" | grep -Eq "$PATH_ALLOW"; then return 0; fi
  if echo "$p" | grep -Eq "$PATH_DENY"; then
    add_hit "路径黑名单: $p"
    return 1
  fi
  return 0
}

# 取某路径在某模式下的内容大小
size_of() {
  local p="$1"
  case "$MODE" in
    --staged) git cat-file -s ":$p" 2>/dev/null || echo 0 ;;
    *)        git cat-file -s "$ARG:$p" 2>/dev/null || echo 0 ;;
  esac
}

scan_content() {
  local p="$1" sz
  sz=$(size_of "$p")
  [ "${sz:-0}" -gt 2097152 ] && return 0   # >2MB 不做正则，交给体积闸门
  local body
  case "$MODE" in
    --staged) body=$(git show ":$p" 2>/dev/null) ;;
    *)        body=$(git show "$ARG:$p" 2>/dev/null) ;;
  esac
  [ -z "$body" ] && return 0
  for pat in "${SECRET_PATTERNS[@]}"; do
    if echo "$body" | grep -Eq -- "$pat"; then
      add_hit "疑似密钥(${pat:0:18}…): $p"
    fi
  done
  if echo "$body" | grep -qP -- "$KV_PATTERN"; then
    add_hit "疑似键值型密钥: $p"
  fi
}

case "$MODE" in
  --staged) FILES=$(collect_staged) ;;
  --range)  FILES=$(collect_range "$ARG") ;;
  --tree)   FILES=$(collect_tree "$ARG") ;;
  *) echo "未知模式: $MODE"; exit 2 ;;
esac

[ -z "$FILES" ] && { echo "[guard] 无文件，通过"; exit 0; }

while IFS= read -r p; do
  [ -z "$p" ] && continue
  check_path "$p" || continue
  sz=$(size_of "$p")
  if [ "${sz:-0}" -ge "$MAX_HARD" ]; then
    add_hit "超过 GitHub 100MB 硬限 ($(numfmt --to=iec "$sz")): $p"
  elif [ "${sz:-0}" -ge "$MAX_WARN" ]; then
    add_hit "文件过大需评估 ($(numfmt --to=iec "$sz")): $p"
  fi
  scan_content "$p"
done <<< "$FILES"

if [ "$fail" -eq 0 ]; then
  echo "[guard] 通过：$(echo "$FILES" | grep -c . ) 个文件，无密钥/无超限/无黑名单路径"
  exit 0
fi

echo ""
echo "════════ 仓库安全闸门拦截 ════════"
for h in "${HITS[@]}"; do echo "  ✗ $h"; done
echo "════════════════════════════════"
echo "规则：密钥与语料一律不进仓；单文件 ≥100MB 会被 GitHub 拒绝。"
echo "确需绕过（仅限确认过内容的情况）：GUARD_BYPASS=1 git ..."
echo ""

if [ "$BYPASS" = "1" ]; then
  { echo "$(date '+%F %T') mode=$MODE arg=$ARG user=$(git config user.name)"; printf '  %s\n' "${HITS[@]}"; } >> "$LOG"
  echo "[guard] GUARD_BYPASS=1，已放行并记入 $LOG"
  exit 0
fi
exit 1