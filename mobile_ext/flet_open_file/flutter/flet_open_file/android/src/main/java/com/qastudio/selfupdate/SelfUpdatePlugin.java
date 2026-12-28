package com.qastudio.selfupdate;

import android.Manifest;
import android.app.Activity;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.content.pm.PackageInstaller;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;

import java.io.File;
import java.io.FileInputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

import io.flutter.embedding.engine.plugins.FlutterPlugin;
import io.flutter.embedding.engine.plugins.activity.ActivityAware;
import io.flutter.embedding.engine.plugins.activity.ActivityPluginBinding;
import io.flutter.plugin.common.MethodCall;
import io.flutter.plugin.common.MethodChannel;
import io.flutter.plugin.common.PluginRegistry;

/**
 * Hands a downloaded APK of this app to Android's PackageInstaller, the way
 * Mashaweer's packages/self-update does. Android itself refuses a file signed
 * with another key.
 */
public class SelfUpdatePlugin implements FlutterPlugin, ActivityAware,
        MethodChannel.MethodCallHandler, PluginRegistry.RequestPermissionsResultListener {
    private static final String CHANNEL = "com.qastudio/self_update";
    private static final int ASK_NOTIFY = 7302;

    private final ExecutorService work = Executors.newSingleThreadExecutor();
    private final Handler main = new Handler(Looper.getMainLooper());
    private MethodChannel channel;
    private Context context;
    private ActivityPluginBinding activity;
    private MethodChannel.Result notifyResult;

    @Override
    public void onAttachedToEngine(FlutterPluginBinding binding) {
        context = binding.getApplicationContext();
        channel = new MethodChannel(binding.getBinaryMessenger(), CHANNEL);
        channel.setMethodCallHandler(this);
    }

    @Override
    public void onDetachedFromEngine(FlutterPluginBinding binding) {
        channel.setMethodCallHandler(null);
    }

    @Override
    public void onAttachedToActivity(ActivityPluginBinding binding) {
        activity = binding;
        binding.addRequestPermissionsResultListener(this);
    }

    @Override
    public void onDetachedFromActivity() {
        if (activity != null) activity.removeRequestPermissionsResultListener(this);
        activity = null;
    }

    @Override
    public void onDetachedFromActivityForConfigChanges() {
        onDetachedFromActivity();
    }

    @Override
    public void onReattachedToActivityForConfigChanges(ActivityPluginBinding binding) {
        onAttachedToActivity(binding);
    }

    @Override
    public void onMethodCall(MethodCall call, MethodChannel.Result result) {
        switch (call.method) {
            case "state": {
                Map<String, Object> state = new HashMap<>();
                state.put("allowed", mayInstall());
                result.success(state);
                return;
            }
            case "settings":
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    context.startActivity(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                            Uri.parse("package:" + context.getPackageName()))
                            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
                }
                result.success("done");
                return;
            case "ask_notify":
                askNotify(result);
                return;
            case "install": {
                String path = call.argument("path");
                String title = call.argument("title");
                String text = call.argument("text");
                boolean interactive = Boolean.TRUE.equals(call.argument("interactive"));
                work.execute(() -> {
                    try {
                        install(new File(path), interactive, title, text, result);
                    } catch (Exception e) {
                        Reopen.set(context, null, null);
                        answer(result, "failed");
                    }
                });
                return;
            }
            default:
                result.notImplemented();
        }
    }

    private void askNotify(MethodChannel.Result result) {
        Activity host = activity == null ? null : activity.getActivity();
        if (Build.VERSION.SDK_INT < 33 || host == null || notifyResult != null
                || host.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                        == PackageManager.PERMISSION_GRANTED) {
            result.success("done");
            return;
        }
        notifyResult = result;
        host.requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, ASK_NOTIFY);
    }

    @Override
    public boolean onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        if (requestCode != ASK_NOTIFY) return false;
        if (notifyResult != null) notifyResult.success("done");
        notifyResult = null;
        return true;
    }

    private boolean mayInstall() {
        return Build.VERSION.SDK_INT < Build.VERSION_CODES.O
                || context.getPackageManager().canRequestPackageInstalls();
    }

    private void answer(MethodChannel.Result result, String value) {
        main.post(() -> result.success(value));
    }

    @SuppressWarnings("deprecation")
    private static long code(PackageInfo info) {
        return Build.VERSION.SDK_INT >= Build.VERSION_CODES.P ? info.getLongVersionCode() : info.versionCode;
    }

    private void install(File file, boolean interactive, String title, String text,
                         MethodChannel.Result result) throws Exception {
        PackageManager packages = context.getPackageManager();
        PackageInfo next = packages.getPackageArchiveInfo(file.getPath(), 0);
        if (next == null || !context.getPackageName().equals(next.packageName)
                || code(next) <= code(packages.getPackageInfo(context.getPackageName(), 0))) {
            answer(result, "not_newer");
            return;
        }
        PackageInstaller installer = packages.getPackageInstaller();
        // An earlier try that was never answered.
        for (PackageInstaller.SessionInfo old : installer.getMySessions()) {
            try {
                installer.abandonSession(old.getSessionId());
            } catch (Exception ignored) {
                // Already gone.
            }
        }
        PackageInstaller.SessionParams params =
                new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
        params.setAppPackageName(context.getPackageName());
        // Android 12 and later: an app that may install, updating itself, is not asked every time.
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            params.setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED);
        }
        int id = installer.createSession(params);
        try (PackageInstaller.Session session = installer.openSession(id)) {
            try (InputStream in = new FileInputStream(file);
                 OutputStream out = session.openWrite("app.apk", 0, file.length())) {
                byte[] buffer = new byte[65536];
                for (int n = in.read(buffer); n > 0; n = in.read(buffer)) out.write(buffer, 0, n);
                session.fsync(out);
            }
            Intent reply = new Intent(context, InstallReceiver.class)
                    .putExtra(InstallReceiver.INTERACTIVE, interactive);
            // Android writes its answer into the intent, so it has to stay open to change.
            int flags = PendingIntent.FLAG_UPDATE_CURRENT
                    | (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S ? PendingIntent.FLAG_MUTABLE : 0);
            // Only an update the person pressed for gets the "open me again" notification.
            Reopen.set(context, interactive ? title : null, text);
            InstallReceiver.WAITING.put(id, value -> answer(result, value));
            session.commit(PendingIntent.getBroadcast(context, id, reply, flags).getIntentSender());
        }
    }
}
