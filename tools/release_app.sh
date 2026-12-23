#!/bin/zsh
# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# What the iPhone app has to pass before a release goes out. For whoever makes
# releases; nobody needs it to put the app on their own phone (build_app.py).
#
#   tools/release_app.sh             all of it, about ten minutes
#   IPHONE="iPhone 17" IPAD="iPad Pro 11-inch (M5)" tools/release_app.sh
#                                    on other simulators than those
#
# Nothing here is signed, goes to Apple or touches a phone:
#
#   the project     made by the same XcodeGen the owner's Mac would fetch
#   for a phone     the app as an owner gets it, laid out and named by
#                   build_app.py, but not signed: its name, id and icon are in
#                   it, and the made-up Mac the screen tests use isn't
#   the app's tests on an iPhone simulator
#   the real door   the app and the assistant's own way in, talking to each other
#   the screens     as somebody would use them, on an iPhone and an iPad
#
# Two simulators at most are open at once. What Xcode said is in ios/build/.
set -u
cd "${0:A:h}/.."
IPHONE="${IPHONE:-iPhone 17}"; IPAD="${IPAD:-iPad Pro 11-inch (M5)}"
PY=.venv/bin/python
OUT=$PWD/ios/build; mkdir -p "$OUT"
export ASSISTANT_HOME=$(mktemp -d)            # so nothing of the assistant's own is touched
trap 'rm -rf "$ASSISTANT_HOME"' EXIT
wrong=0

say() { print -r -- "$1  $2"; [[ $1 == "ok   " ]] || wrong=1 }
sim() { print -r -- "platform=iOS Simulator,name=$1" }
it() { xcodebuild "$@" -project ios/AssistantApp.xcodeproj -derivedDataPath "$OUT/dd" }
# How many ran and whether all of them passed, from Xcode's own last count. The
# screens skip the ones for the other kind of device; nothing else may skip any.
told() {
  local count=$(grep -E "Executed [0-9]+ tests?" "$2" | tail -1 | sed 's/^[[:space:]]*//')
  if [[ $3 == 0 && $count == *" 0 failures"* && $count != "Executed 0 "* && ( $count != *skipped* || $1 == "the screens"* ) ]]; then say "ok   " "$1: $count"
  else say "WRONG" "$1: ${count:-nothing ran}. See $2"; grep -E "error:" "$2" | sort -u | head -10; fi
}

xcodegen=$($PY -c 'from tools import build_app; print(build_app.xcodegen())') || { say "WRONG" "XcodeGen"; exit 1 }
$xcodegen --quiet --spec ios/project.yml --project ios || { say "WRONG" "the project"; exit 1 }
say "ok   " "the project"

$PY - > "$OUT/release-phone.log" 2>&1 <<'PY'
import plistlib
import sys
from tools import build_app as app
at = app.lay_out(free=True)
if app._run([app.xcodegen(), "--quiet", "--spec", at / "project.yml", "--project", at]).returncode:
    sys.exit("no project")
its = [s for s in app.settings("Juniper", "local.assistant.a0", 7, app.Team("", "", True)) if not s.startswith("DEVELOPMENT_TEAM")]
got = app._run(["/usr/bin/xcodebuild", "build", "-project", at / "AssistantApp.xcodeproj", "-scheme", "AssistantApp", "-configuration", "Release",
                "-destination", "generic/platform=iOS", "-derivedDataPath", app._folder() / "made", "CODE_SIGNING_ALLOWED=NO", *its], 1800)
print(got.stdout)
made = app._folder() / "made/Build/Products/Release-iphoneos/AssistantApp.app"
info = plistlib.loads((made / "Info.plist").read_bytes())
widgets = plistlib.loads((made / "PlugIns/AssistantWidgets.appex/Info.plist").read_bytes())
assert (info["CFBundleDisplayName"], info["CFBundleIdentifier"], info["CFBundleVersion"]) == ("Juniper", "local.assistant.a0", "7"), info
assert info["BGTaskSchedulerPermittedIdentifiers"] == ["local.assistant.a0.check"], info
assert info["CFBundleIcons"]["CFBundlePrimaryIcon"]["CFBundleIconName"] == "AppIcon", info
assert widgets["CFBundleIdentifier"] == "local.assistant.a0.widgets", widgets
assert b"MADE_UP_MAC" not in (made / "AssistantApp").read_bytes(), "the made-up Mac is in it"
PY
if (( $? == 0 )); then say "ok   " "for a phone"; else say "WRONG" "for a phone. See $OUT/release-phone.log"; fi

for scheme in AssistantApp AssistantAppScreens; do
  it build-for-testing -quiet -scheme $scheme -destination "generic/platform=iOS Simulator" > "$OUT/release-$scheme.log" 2>&1 \
    || { say "WRONG" "$scheme can't be built. See $OUT/release-$scheme.log"; exit 1 }
done

# The iPad's screens beside everything on the iPhone, one after the other there.
it test-without-building -scheme AssistantAppScreens -destination "$(sim $IPAD)" > "$OUT/release-ipad.log" 2>&1 &
ipad=$!
it test-without-building -scheme AssistantApp -destination "$(sim $IPHONE)" -skip-testing:AssistantAppTests/DoorTests > "$OUT/release-tests.log" 2>&1
told "the app's tests" "$OUT/release-tests.log" $?

$PY -u -m tests.app_door > "$OUT/release-door-mac.log" 2>&1 &
door=$!
for i in {1..100}; do grep -q TEST_RUNNER_DOOR "$OUT/release-door-mac.log" && break; sleep 0.2; done
( eval "export $(grep TEST_RUNNER_DOOR "$OUT/release-door-mac.log")"
  it test-without-building -scheme AssistantApp -destination "$(sim $IPHONE)" -only-testing:AssistantAppTests/DoorTests ) > "$OUT/release-door.log" 2>&1
went=$?
grep -q TEST_RUNNER_DOOR "$OUT/release-door-mac.log" || went=1       # with no Mac there, its test skips itself
told "the real door" "$OUT/release-door.log" $went
kill $door 2>/dev/null

it test-without-building -scheme AssistantAppScreens -destination "$(sim $IPHONE)" > "$OUT/release-iphone.log" 2>&1
told "the screens, $IPHONE" "$OUT/release-iphone.log" $?
wait $ipad
told "the screens, $IPAD" "$OUT/release-ipad.log" $?

(( wrong )) && print "\nNot ready to go out." || print "\nAll of it passed. What's left is a real iPhone: tools/build_app.py."
exit $wrong
