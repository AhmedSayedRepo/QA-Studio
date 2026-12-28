import 'dart:async';

import 'package:flet/flet.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:android_intent_plus/android_intent.dart';
import 'package:open_filex/open_filex.dart';

/// Dart side of flet_open_file. Mirrors flet_local_auth's service pattern.
///
/// Opening a downloaded .apk here makes Android resolve it to the package
/// installer directly, instead of the share-sheet chooser ft.Share produced.
/// Requires REQUEST_INSTALL_PACKAGES in the manifest (see build-apk.yml); the
/// system install confirmation and the one-time "unknown sources" grant still
/// apply and cannot be bypassed by any app.
class OpenFileService extends FletService {
  // The Java half of the self-update (android/.../SelfUpdatePlugin.java).
  static const _selfUpdate = MethodChannel('com.qastudio/self_update');

  OpenFileService({required super.control});

  @override
  void init() {
    super.init();
    debugPrint("OpenFileService(${control.id}).init");
    control.addInvokeMethodListener(_invokeMethod);
  }

  Future<dynamic> _invokeMethod(String name, dynamic args) async {
    switch (name) {
      case "open":
        // Never let an exception cross the bridge — the caller falls back to
        // the share sheet on anything other than "done".
        try {
          final path = (args?["path"] ?? "") as String;
          if (path.isEmpty) return "error";
          final res = await OpenFilex.open(path);
          return res.type.name;
        } catch (e) {
          debugPrint("OpenFileService.open error: $e");
          return "error";
        }
      case "uninstall":
        // Key-rotation reinstall: Android can't update over an APK signed
        // with a different key, so the app offers to remove itself first.
        // ACTION_DELETE shows the system "Uninstall this app?" prompt (needs
        // REQUEST_DELETE_PACKAGES). If that is refused, open the app's
        // settings page, where the user taps Uninstall themselves.
        final pkg = (args?["package"] ?? "") as String;
        if (pkg.isEmpty) return "error";
        try {
          await AndroidIntent(
            action: "android.intent.action.DELETE",
            data: "package:$pkg",
          ).launch();
          return "done";
        } catch (e) {
          debugPrint("OpenFileService.uninstall delete error: $e");
        }
        try {
          await AndroidIntent(
            action: "android.settings.APPLICATION_DETAILS_SETTINGS",
            data: "package:$pkg",
          ).launch();
          return "settings";
        } catch (e) {
          debugPrint("OpenFileService.uninstall settings error: $e");
          return "error";
        }
      case "update_state":
        // Null when this build has no installer: the caller opens the file instead.
        try {
          return await _selfUpdate.invokeMapMethod<String, dynamic>("state");
        } catch (e) {
          debugPrint("OpenFileService.update_state error: $e");
          return null;
        }
      case "update_settings":
      case "ask_notify":
      case "install":
        try {
          return await _selfUpdate.invokeMethod<String>(
              name == "update_settings" ? "settings" : name,
              args == null ? null : Map<String, dynamic>.from(args));
        } catch (e) {
          debugPrint("OpenFileService.$name error: $e");
          return "failed";
        }
      default:
        throw Exception("Unknown OpenFile method: $name");
    }
  }

  @override
  void dispose() {
    control.removeInvokeMethodListener(_invokeMethod);
    super.dispose();
  }
}
