#!/usr/bin/env bash
#
# Regression test for check-structure.sh: a good fixture passes; each failure class fails.
#
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# Scratch never goes in an `_agent/` store (#326).
/usr/bin/python3 -I "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/hooks/claude-code/store_check.py" scratch -- "${TMPDIR:-/tmp}" || exit 1
fixture="$(mktemp -d)"
cleanup() { rm -rf -- "$fixture"; }
trap cleanup EXIT

repo="$fixture/repo"
mkdir -p "$repo/procedures/acme" "$repo/clients" "$repo/profiles" "$repo/scripts"
cp "$ROOT/scripts/check-structure.sh" "$repo/scripts/"
chmod 755 "$repo/scripts/check-structure.sh"

clause='a rule here that contradicts one there is the rule that is wrong.'

good() {
  rm -f "$repo/procedures/acme"/*.md "$repo/procedures/two.md"
  printf '# Acme\n\nA client. See [the runbook](../procedures/acme/run.md).\n' >"$repo/clients/acme.md"
  cat >"$repo/procedures/acme/run.md" <<EOF
# Run

This procedure never overrides Parts A–B, and $clause

**Trigger:** x

**Owner:** y

**Implements:** B0

**Stop:** none
EOF
  cat >"$repo/AGENT-WORKING-AGREEMENTS.md" <<EOF
# Agreement

The owner merges base branches; adapter openers name any profile.
EOF
  cat >"$repo/profiles/studio.md" <<EOF
# Studio profile

## Triggers

| When | Read |
| --- | --- |
| x | [\`one.md\`](../procedures/one.md) |

## Notes

Other profile text.
EOF
  cat >"$repo/procedures/README.md" <<EOF
# Procedures

Each procedure is a row below.

| Procedure |
| --- |
| [\`one.md\`](one.md) |
| [\`acme/run.md\`](acme/run.md) |
EOF
  cat >"$repo/procedures/one.md" <<EOF
# One

This procedure never overrides Parts A–B, and $clause

**Trigger:** x

**Owner:** y

**Implements:** A1

**Stop:** none
EOF
}

expect_pass() {
  if ! out="$(cd "$repo" && ./scripts/check-structure.sh 2>&1)"; then
    echo "FAIL: expected pass: $1"; echo "$out"; exit 1
  fi
}
expect_fail() {
  if out="$(cd "$repo" && ./scripts/check-structure.sh 2>&1)"; then
    echo "FAIL: expected failure: $1"; echo "$out"; exit 1
  fi
  grep -q "$2" <<<"$out" || { echo "FAIL: $1: message missing '$2'"; echo "$out"; exit 1; }
}

good; expect_pass "good fixture"

good; printf '%.0s\n' $(seq 1 300) >>"$repo/AGENT-WORKING-AGREEMENTS.md"
expect_fail "core over the ceiling" "ceiling"

good; sed -i.bak '/^\*\*Stop:\*\*/d' "$repo/procedures/one.md"; rm -f "$repo/procedures/one.md.bak"
expect_fail "procedure missing a field" "lacks \*\*Stop:\*\*"

good; cp "$repo/procedures/one.md" "$repo/procedures/two.md"
expect_fail "unindexed procedure" "not listed in procedures/README.md"

good; printf '| y | [`gone.md`](procedures/gone.md) |\n' >>"$repo/AGENT-WORKING-AGREEMENTS.md"
expect_fail "dangling core link" "does not exist"

good; printf 'pinned at %s\n' "$(printf 'a%.0s' $(seq 1 40))" >>"$repo/procedures/one.md"
expect_fail "40-hex pin in a procedure" "hex pin"

good; sed -i.bak '/contradicts one there/d' "$repo/procedures/one.md"; rm -f "$repo/procedures/one.md.bak"
expect_fail "procedure missing the precedence clause" "precedence clause"

good; sed -i.bak '/procedures\/one.md/d' "$repo/profiles/studio.md"; rm -f "$repo/profiles/studio.md.bak"
expect_fail "procedure absent from the profile's Triggers table" "profile's Triggers table"

good; sed -i.bak '/procedures\/one.md/d' "$repo/profiles/studio.md"; rm -f "$repo/profiles/studio.md.bak"
printf 'Prose naming [one](../procedures/one.md).\n' >>"$repo/profiles/studio.md"
expect_fail "procedure linked only in profile prose" "profile's Triggers table"

good; sed -i.bak '/procedures\/one.md/d' "$repo/profiles/studio.md"; rm -f "$repo/profiles/studio.md.bak"
printf '\n| y | [one](../procedures/one.md) |\n' >>"$repo/profiles/studio.md"
expect_fail "procedure linked only in another section's table" "profile's Triggers table"

good; sed -i.bak '/procedures\/one.md/d' "$repo/profiles/studio.md"; rm -f "$repo/profiles/studio.md.bak"
perl -0pi -e 's{\n## Notes}{\nRetired:\n\n| When | Read |\n| --- | --- |\n| y | [one](../procedures/one.md) |\n\n## Notes}' \
  "$repo/profiles/studio.md"
expect_fail "procedure linked only in another table of the Triggers section" "profile's Triggers table"

good; sed -i.bak '/procedures\/one.md/d' "$repo/profiles/studio.md"; rm -f "$repo/profiles/studio.md.bak"
perl -0pi -e 's#(\| --- \| --- \|\n)#$1\n| y | [one](../procedures/one.md) |\n#' "$repo/profiles/studio.md"
expect_fail "procedure in a pipe line after the Triggers table ends" "profile's Triggers table"

good; sed -i.bak '/](one.md)/d' "$repo/procedures/README.md"; rm -f "$repo/procedures/README.md.bak"
printf '\nSee also [one](one.md).\n' >>"$repo/procedures/README.md"
expect_fail "procedure linked only in README prose" "one.md is not listed in procedures/README.md"

good; sed -i.bak '/](one.md)/d' "$repo/procedures/README.md"; rm -f "$repo/procedures/README.md.bak"
printf '\n| Retired |\n| --- |\n| [one](one.md) |\n' >>"$repo/procedures/README.md"
expect_fail "procedure linked only in another README table" "one.md is not listed in procedures/README.md"

good; sed -i.bak '/](one.md)/d' "$repo/procedures/README.md"; rm -f "$repo/procedures/README.md.bak"
printf '\n## Elsewhere\n\n| Procedure |\n| --- |\n| [one](one.md) |\n' >>"$repo/procedures/README.md"
expect_fail "procedure in a second Procedure table" "one.md is not listed in procedures/README.md"

good; perl -0pi -e 's#(Each procedure is a row below\.\n)#$1\n| Note |\n| --- |\n| a table before the index |\n#' \
  "$repo/procedures/README.md"
expect_pass "another table before the README index"

good; printf '| y | [`gone.md`](../procedures/gone.md) |\n' >>"$repo/profiles/studio.md"
expect_fail "dangling profile link" "profiles/studio.md links procedures/gone.md"

good; printf '%.0s\n' $(seq 1 300) >>"$repo/profiles/studio.md"
expect_fail "core plus profile over the ceiling" "core plus profiles/studio.md"

good; printf 'Brandon merges.\n' >>"$repo/AGENT-WORKING-AGREEMENTS.md"
expect_fail "owner identity in the portable core" "studio-specific text"

good; printf 'Branch off `develop`.\n' >>"$repo/AGENT-WORKING-AGREEMENTS.md"
expect_fail "studio base-branch name in the portable core" "studio-specific text"

good; printf 'Write to _agent/notes/.\n' >>"$repo/AGENT-WORKING-AGREEMENTS.md"
expect_fail "studio path in the portable core" "studio-specific text"

good; printf 'Studio callers read [the profile](profiles/sansfaux.md).\n' >>"$repo/AGENT-WORKING-AGREEMENTS.md"
expect_fail "studio profile named in the portable core" "studio-specific text"

good; printf 'Brandon and `develop` are fine here.\n' >>"$repo/profiles/studio.md"
expect_pass "studio text belongs in the profile"

good; printf 'pinned at %s\n' "$(printf 'c%.0s' $(seq 1 40))" >>"$repo/profiles/studio.md"
expect_fail "40-hex pin in a profile" "hex pin"

good; printf '%.0s\n' $(seq 1 200) >>"$repo/clients/acme.md"
expect_fail "client over the ceiling" "clients/acme.md"

good; printf '# Acme\n\nA client with no link.\n' >"$repo/clients/acme.md"
expect_fail "nested procedure not linked from its client" "not linked from clients/acme.md"

good; printf 'pinned at %s\n' "$(printf 'b%.0s' $(seq 1 64))" >>"$repo/clients/acme.md"
expect_fail "64-hex pin in a client file" "hex pin"

good; CORE_MAX=2 expect_fail "ceiling honours CORE_MAX" "ceiling"

good; printf '\n## Hosted green, before merge\n\nSee [the section](../procedures/one.md#hosted-green-before-merge).\n' \
  >>"$repo/profiles/studio.md"
printf '\n## Hosted green, before merge\n\nText. See [below](#hosted-green-before-merge) and [the run](acme/run.md#run).\n' \
  >>"$repo/procedures/one.md"
expect_pass "anchored links that name a heading"

good; printf 'See [the section](../procedures/one.md#hosted-green).\n' >>"$repo/profiles/studio.md"
expect_fail "anchored link to a heading that does not exist" "one.md#hosted-green, which names no heading"

good; printf 'See [above](#gone).\n' >>"$repo/procedures/one.md"
expect_fail "same-file anchor that names no heading" "#gone, which names no heading"

good; printf '\n```text\n## Fenced\n```\n\nSee [it](#fenced).\n' >>"$repo/procedures/one.md"
expect_fail "a heading inside a code fence is no anchor" "#fenced, which names no heading"

good; printf '\n   ~~~text\n## Indented\n   ~~~\n\nSee [it](#indented).\n' >>"$repo/procedures/one.md"
expect_fail "a heading inside an indented fence is no anchor" "#indented, which names no heading"

good; printf 'See [the section](../procedures/one.md#gone "a title").\n' >>"$repo/profiles/studio.md"
expect_fail "a titled anchored link is checked too" "one.md#gone, which names no heading"

good; printf "See [the section](../procedures/one.md#gone 'a title').\\n" >>"$repo/profiles/studio.md"
expect_fail "a single-quoted titled anchored link is checked too" "one.md#gone, which names no heading"

good; printf 'See [the section](../procedures/one.md#gone (a title)).\n' >>"$repo/profiles/studio.md"
expect_fail "a parenthesized titled anchored link is checked too" "one.md#gone, which names no heading"

good; printf '\n## Titled\n\nSee [it](#titled \x27a title\x27) and [again](#titled (a title)).\n' >>"$repo/procedures/one.md"
expect_pass "titled anchored links that name a heading"

good; printf '\n```text\nSee [an example](#not-a-heading).\n```\n' >>"$repo/procedures/one.md"
expect_pass "a link inside a code fence is no pointer"

good; printf 'See [it](gone.md#gone).\n' >>"$repo/procedures/one.md"
expect_fail "an anchored link to a missing procedure file" "gone.md#gone, whose file does not exist"

echo "ok: check-structure passes the good fixture and rejects each failure class"
