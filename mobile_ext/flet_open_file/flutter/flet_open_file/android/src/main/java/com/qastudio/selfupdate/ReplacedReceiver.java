package com.qastudio.selfupdate;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.os.Build;

/**
 * Android closes an app it replaces, and lets nothing open it again by itself.
 * After an update the person pressed for, a notification does it in one tap.
 */
public class ReplacedReceiver extends BroadcastReceiver {
    private static final String CHANNEL = "self-update";
    private static final int ID = 7301;

    @Override
    @SuppressWarnings("deprecation")
    public void onReceive(Context context, Intent intent) {
        if (!Intent.ACTION_MY_PACKAGE_REPLACED.equals(intent.getAction())) return;
        String[] words = Reopen.take(context);
        if (words == null) return;
        Intent open = context.getPackageManager().getLaunchIntentForPackage(context.getPackageName());
        NotificationManager manager =
                (NotificationManager) context.getSystemService(Context.NOTIFICATION_SERVICE);
        if (open == null || manager == null) return;
        Notification.Builder builder;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            manager.createNotificationChannel(
                    new NotificationChannel(CHANNEL, words[0], NotificationManager.IMPORTANCE_HIGH));
            builder = new Notification.Builder(context, CHANNEL);
        } else {
            builder = new Notification.Builder(context);
        }
        PendingIntent tap = PendingIntent.getActivity(context, 0, open,
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        try {
            // Without the notification permission this shows nothing, and the app is opened as usual.
            manager.notify(ID, builder.setSmallIcon(R.drawable.qa_self_update)
                    .setContentTitle(words[0])
                    .setContentText(words[1])
                    .setContentIntent(tap)
                    .setAutoCancel(true)
                    .build());
        } catch (SecurityException ignored) {
            // No permission.
        }
    }
}
