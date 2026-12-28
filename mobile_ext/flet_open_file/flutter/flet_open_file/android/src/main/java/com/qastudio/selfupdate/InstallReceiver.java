package com.qastudio.selfupdate;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInstaller;

import java.util.concurrent.ConcurrentHashMap;
import java.util.function.Consumer;

/** What the installer says about an install this app asked for. */
public class InstallReceiver extends BroadcastReceiver {
    static final String INTERACTIVE = "interactive";
    static final ConcurrentHashMap<Integer, Consumer<String>> WAITING = new ConcurrentHashMap<>();

    @Override
    @SuppressWarnings("deprecation")
    public void onReceive(Context context, Intent intent) {
        int id = intent.getIntExtra(PackageInstaller.EXTRA_SESSION_ID, -1);
        Consumer<String> waiting = WAITING.remove(id);
        String said;
        switch (intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)) {
            case PackageInstaller.STATUS_PENDING_USER_ACTION: {
                Intent question = intent.getParcelableExtra(Intent.EXTRA_INTENT);
                if (intent.getBooleanExtra(INTERACTIVE, false) && question != null) {
                    context.startActivity(question.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
                    said = "asked";
                } else {
                    try {
                        context.getPackageManager().getPackageInstaller().abandonSession(id);
                    } catch (Exception ignored) {
                        // Already gone.
                    }
                    said = "needs_user";
                }
                break;
            }
            case PackageInstaller.STATUS_SUCCESS:
                said = "done";
                break;
            default:
                Reopen.set(context, null, null);
                said = "failed";
        }
        if (waiting != null) waiting.accept(said);
    }
}
