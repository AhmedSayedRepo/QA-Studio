"""Android signing epoch.

Bump SIGNING_EPOCH by one ONLY in the build that is the first one signed with
a NEW release key (keystore rotation). Android refuses to install an APK over
one signed with a different key, so phones on an older epoch must uninstall
and reinstall instead of updating in place.

build-apk.yml publishes this number next to the APK as mobile-signing-epoch.txt.
engine.check_mobile_update compares it with this file and, when the published
epoch is newer, main.py shows the "reinstall needed" popup (Download, then
Uninstall) instead of the normal in-place update.
"""

SIGNING_EPOCH = 1
