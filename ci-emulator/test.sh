set -u
PKG=com.qastudio.qa_studio
mkdir -p evidence serve
cp out/next.apk serve/next.apk
( cd serve && python3 -u -m http.server 8000 >../evidence/server.log 2>&1 ) &
SERVER=$!
code() { adb shell dumpsys package $PKG | grep -oE 'versionCode=[0-9]+' | head -n1 | cut -d= -f2; }
shot() { adb exec-out screencap -p > "evidence/$1.png" || true; }
result=0

run() {  # $1 = leave | pressed
  echo "== $1 =="
  echo "$1" > serve/mode
  : > evidence/server.log.mark
  start=$(wc -l < evidence/server.log)
  adb uninstall $PKG >/dev/null 2>&1 || true
  adb install out/first.apk
  adb shell appops set --uid $PKG REQUEST_INSTALL_PACKAGES allow
  adb shell pm grant $PKG android.permission.POST_NOTIFICATIONS
  adb logcat -c
  echo "installed versionCode $(code)"
  adb shell monkey -p $PKG -c android.intent.category.LAUNCHER 1 >/dev/null
  for i in $(seq 1 90); do
    tail -n +$((start + 1)) evidence/server.log | grep -q "ready+mode" && break
    sleep 2
  done
  shot "$1-before"
  if [ "$1" = leave ]; then
    adb shell input keyevent KEYCODE_HOME
  fi
  for i in $(seq 1 45); do
    [ "$(code)" = 101 ] && break
    sleep 2
  done
  sleep 5
  shot "$1-after"
  now=$(code)
  notes=$(adb shell dumpsys notification --noredact | grep -c "QA Studio is updated")
  echo "RESULT $1: versionCode=$now reopen_notification_lines=$notes"
  adb shell cmd statusbar expand-notifications; sleep 2; shot "$1-shade"; adb shell cmd statusbar collapse
  adb logcat -d > "evidence/$1-logcat.txt"
  grep -iE "PackageInstaller|selfupdate|OpenFileService|PACKAGE_REPLACED|FATAL" "evidence/$1-logcat.txt" | grep -v chatty | tail -n 40
  tail -n +$((start + 1)) evidence/server.log | grep "/log" | tail -n 12
  [ "$now" = 101 ] || result=1
  if [ "$1" = pressed ] && [ "$notes" = 0 ]; then result=1; fi
}

run leave
run pressed
kill $SERVER
exit $result
