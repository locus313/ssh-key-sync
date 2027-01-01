#!/bin/bash
# Functional tests for sync-ssh-keys.sh, run by .github/workflows/test.yml's `test` job.
#
# Assumes: script is executable, testuser1/testuser2/testuser3 system users exist,
# and the job runs with sudo access. To add a new test, write a test_* function and
# add a run_test line at the bottom — no workflow.yml changes needed.
set -u

cd "$(dirname "${BASH_SOURCE[0]}")/../.." || exit 1
readonly MAIN_SCRIPT="./sync-ssh-keys.sh"

RED='\033[0;31m'
GREEN='\033[0;32m'
NC='\033[0m'
TESTS_RUN=0
TESTS_FAILED=0

run_test() {
  local name="$1"
  shift
  TESTS_RUN=$((TESTS_RUN + 1))
  echo -n "Running test: $name... "
  if "$@"; then
    echo -e "${GREEN}PASS${NC}"
  else
    echo -e "${RED}FAIL${NC}"
    TESTS_FAILED=$((TESTS_FAILED + 1))
  fi
}

test_missing_config_rejected() {
  mv users.conf users.conf.backup
  local out
  out=$(sudo "$MAIN_SCRIPT" 2>&1) || true
  mv users.conf.backup users.conf
  [[ "$out" == *"Failed to load configuration file 'users.conf'"* ]]
}

test_config_loading() {
  cat >users.conf <<'EOF'
#!/bin/bash
CONF_GITHUB_TOKEN=""
declare -A USER_KEYS=(
  ["testuser1"]="ghuser:locus313"
  ["testuser2"]="raw:https://github.com/locus313.keys"
)
EOF
  bash -c 'source users.conf && declare -p USER_KEYS >/dev/null'
}

test_invalid_method_rejected() {
  cat >users.conf <<'EOF'
#!/bin/bash
declare -A USER_KEYS=(
  ["testuser1"]="invalid:test"
)
EOF
  local out
  out=$(sudo "$MAIN_SCRIPT" 2>&1) || true
  [[ "$out" == *"Unsupported method 'invalid'"* ]]
}

test_required_functions_present() {
  grep -q "^log_message()" "$MAIN_SCRIPT" &&
    grep -q "^fetch_key_file()" "$MAIN_SCRIPT" &&
    grep -q "^validate_method()" "$MAIN_SCRIPT" &&
    grep -q "^load_configuration()" "$MAIN_SCRIPT"
}

test_empty_user_array() {
  cat >users.conf <<'EOF'
#!/bin/bash
declare -A USER_KEYS=()
EOF
  local out
  out=$("$MAIN_SCRIPT" 2>&1) || true
  [[ "$out" == *"No users defined in USER_KEYS array"* ]]
}

test_ghuser_endpoint_reachable() {
  curl -fsSL "https://github.com/locus313.keys" | head -2 >/dev/null
}

test_version_extractable() {
  local version
  version=$(awk -F'"' '/SCRIPT_VERSION/ {print $2; exit}' "$MAIN_SCRIPT")
  [[ -n "$version" ]]
}

test_self_update_functions_present() {
  grep -q "self_update()" "$MAIN_SCRIPT" &&
    grep -q "get_latest_release_url" "$MAIN_SCRIPT" &&
    grep -q "download_latest_script" "$MAIN_SCRIPT"
}

# Full self-update round trip with a deterministic mock release, so CI does not
# depend on GitHub's anonymous API rate limit or a moving live release.
test_self_update_round_trip() (
  set -uo pipefail
  local scratch current_version major minor patch next_version expected_digest updated_version negative_version
  scratch=$(mktemp -d) || return 1
  trap 'rm -rf "$scratch"' EXIT
  mkdir -p "$scratch/bin" "$scratch/release" "$scratch/negative" || return 1
  cp "$MAIN_SCRIPT" "$scratch/sync-ssh-keys.sh" || return 1
  cp "$MAIN_SCRIPT" "$scratch/negative/sync-ssh-keys.sh" || return 1
  chmod +x "$scratch/sync-ssh-keys.sh" "$scratch/negative/sync-ssh-keys.sh" || return 1

  current_version=$(awk -F'"' '/SCRIPT_VERSION/ {print $2; exit}' "$MAIN_SCRIPT") || return 1
  IFS=. read -r major minor patch <<< "$current_version" || return 1
  [[ "$major" =~ ^[0-9]+$ && "$minor" =~ ^[0-9]+$ && "$patch" =~ ^[0-9]+$ ]] || return 1
  next_version="${major}.${minor}.$((10#$patch + 1))"
  awk -v version="$next_version" '
    /^readonly SCRIPT_VERSION=/ { printf "readonly SCRIPT_VERSION=\"%s\"\n", version; next }
    { print }
  ' "$MAIN_SCRIPT" > "$scratch/release/sync-ssh-keys.sh" || return 1
  chmod +x "$scratch/release/sync-ssh-keys.sh" || return 1
  expected_digest=$(sha256sum "$scratch/release/sync-ssh-keys.sh" | awk '{print "sha256:" $1}') || return 1

  cat > "$scratch/release/release.json" <<EOF || return 1
{
  "assets": [
    {
      "name": "sync-ssh-keys.sh",
      "browser_download_url": "https://release.test/sync-ssh-keys.sh",
      "digest": "$expected_digest"
    }
  ]
}
EOF
  cat > "$scratch/release/release-bad-digest.json" <<'EOF' || return 1
{
  "assets": [
    {
      "name": "sync-ssh-keys.sh",
      "browser_download_url": "https://release.test/sync-ssh-keys.sh",
      "digest": "sha256:0000000000000000000000000000000000000000000000000000000000000000"
    }
  ]
}
EOF

  cat > "$scratch/bin/curl" <<'MOCK_CURL' || return 1
#!/bin/bash
set -euo pipefail
output_file=""
url=""
while (($#)); do
  case "$1" in
    -o) output_file="$2"; shift 2 ;;
    -*) shift ;;
    *) url="$1"; shift ;;
  esac
done
case "$url" in
  https://api.github.com/repos/locus313/ssh-key-sync/releases/latest)
    cat "$MOCK_RELEASE_JSON"
    ;;
  https://release.test/sync-ssh-keys.sh)
    [[ -n "$output_file" ]] || { echo "Mock release download requires -o" >&2; exit 2; }
    cp "$MOCK_RELEASE_ASSET" "$output_file"
    ;;
  *)
    echo "Unexpected URL in self-update test: $url" >&2
    exit 22
    ;;
esac
MOCK_CURL
  chmod +x "$scratch/bin/curl" || return 1

  (cd "$scratch" && \
    PATH="$scratch/bin:$PATH" \
    MOCK_RELEASE_JSON="$scratch/release/release.json" \
    MOCK_RELEASE_ASSET="$scratch/release/sync-ssh-keys.sh" \
    ./sync-ssh-keys.sh --self-update) || return 1

  updated_version=$(awk -F'"' '/SCRIPT_VERSION/ {print $2; exit}' "$scratch/sync-ssh-keys.sh") || return 1
  [[ -x "$scratch/sync-ssh-keys.sh" ]] || return 1
  bash -n "$scratch/sync-ssh-keys.sh" || return 1
  [[ "$updated_version" == "$next_version" ]] || return 1

  if (cd "$scratch/negative" && \
    PATH="$scratch/bin:$PATH" \
    MOCK_RELEASE_JSON="$scratch/release/release-bad-digest.json" \
    MOCK_RELEASE_ASSET="$scratch/release/sync-ssh-keys.sh" \
    ./sync-ssh-keys.sh --self-update > "$scratch/negative.log" 2>&1); then
    echo "Self-update unexpectedly accepted a mismatched asset digest" >&2
    return 1
  fi
  grep -q "Checksum mismatch" "$scratch/negative.log" || return 1
  negative_version=$(awk -F'"' '/SCRIPT_VERSION/ {print $2; exit}' "$scratch/negative/sync-ssh-keys.sh") || return 1
  [[ "$negative_version" == "$current_version" ]] || return 1
)

test_error_config_syntax_valid() {
  cat >/tmp/test-errors.conf <<'EOF'
#!/bin/bash
declare -A USER_KEYS=(
  ["nonexistentuser"]="ghuser:nonexistentuser12345"
  ["testuser1"]="raw:https://invalid-url-that-does-not-exist.example.com/keys"
)
EOF
  bash -n /tmp/test-errors.conf
}

test_log_functions_present() {
  grep -q "log_message()" "$MAIN_SCRIPT" &&
    grep -q "log_error()" "$MAIN_SCRIPT" &&
    grep -q "log_warning()" "$MAIN_SCRIPT" &&
    grep -q "log_info()" "$MAIN_SCRIPT"
}

cleanup() {
  git checkout users.conf 2>/dev/null || true
  rm -f /tmp/test-errors.conf
}
trap cleanup EXIT

run_test "Configuration file validation"      test_missing_config_rejected
run_test "Configuration loading"              test_config_loading
run_test "Invalid method handling"            test_invalid_method_rejected
run_test "Required functions present"         test_required_functions_present
run_test "Empty user array handling"          test_empty_user_array
run_test "GitHub user key endpoint reachable" test_ghuser_endpoint_reachable
run_test "Script version extraction"          test_version_extractable
run_test "Self-update functions present"      test_self_update_functions_present
run_test "Self-update round trip succeeds"    test_self_update_round_trip
run_test "Error handling config syntax"       test_error_config_syntax_valid
run_test "Log functions present"              test_log_functions_present
run_test "Safe key replacement"               python3 .github/scripts/safety-tests.py

echo "========================================"
echo "Tests run: $TESTS_RUN, failed: $TESTS_FAILED"
[[ $TESTS_FAILED -eq 0 ]]
