package com.qastudio.selfupdate;

import android.content.Context;
import android.content.SharedPreferences;

/** The words of the "open me again" notification, kept across the replacement of the app. */
final class Reopen {
    private static final String PREFS = "qa-studio-self-update";

    private Reopen() {
    }

    static void set(Context context, String title, String text) {
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
                .putString("title", title).putString("text", text).commit();
    }

    /** Title and text, once; null when there is nothing to say. */
    static String[] take(Context context) {
        SharedPreferences prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        String title = prefs.getString("title", null);
        String text = prefs.getString("text", "");
        if (title == null) return null;
        prefs.edit().clear().apply();
        return new String[]{title, text};
    }
}
