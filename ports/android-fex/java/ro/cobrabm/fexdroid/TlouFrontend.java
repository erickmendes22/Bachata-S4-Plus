// SPDX-License-Identifier: GPL-2.0-or-later
package ro.cobrabm.fexdroid;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import java.io.IOException;
import java.lang.ref.WeakReference;
import java.util.Set;
import java.util.concurrent.atomic.AtomicBoolean;

/** Routes game content selection and Android save dialogs through the Bachata activity. */
public final class TlouFrontend {
    private static final int PICK_BASE = 0x745c;
    private static final Set<String> TITLES = Set.of("CUSA00552", "CUSA00554", "CUSA00556", "CUSA00557", "CUSA00559");
    private static volatile WeakReference<Activity> host = new WeakReference<>(null);
    private static volatile Intent lastLaunch;
    private static final AtomicBoolean BASE_PROMPT = new AtomicBoolean();

    private TlouFrontend() {}

    public static void attach(Activity activity) {
        host = new WeakReference<>(activity);
        TlouLaunchOptions.initialize(activity);
    }

    static boolean supports(String title) { return title != null && TITLES.contains(title); }

    static Activity activity() {
        Activity current = host.get();
        return current != null && !current.isFinishing() && !current.isDestroyed() ? current : null;
    }

    public static void rememberLaunch(Intent launch) {
        if (launch == null || !"com.bachatas4.android.action.START_EMULATION".equals(launch.getAction())) return;
        String title = launch.getStringExtra("game_id");
        lastLaunch = supports(title) ? new Intent(launch) : null;
    }

    static void requestBase(String title) {
        Activity current = activity();
        if (current == null || !TITLES.contains(title) || !BASE_PROMPT.compareAndSet(false, true)) return;
        current.runOnUiThread(() -> {
            if (activity() != current) {
                BASE_PROMPT.set(false);
                requestBase(title);
                return;
            }
            AlertDialog dialog = new AlertDialog.Builder(current)
                    .setTitle("Pasta do jogo base")
                    .setMessage("Selecione a pasta extraída do jogo base de The Last of Us Remastered (" + title
                            + ") para completar os arquivos da atualização.")
                    .setNegativeButton("Cancelar", null)
                    .setPositiveButton("Selecionar pasta", (window, button) -> {
                        current.getSharedPreferences("tlou-content-folders", Context.MODE_PRIVATE)
                                .edit().putString("pending-picker", title).commit();
                        Intent select = new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE);
                        select.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION
                                | Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION);
                        try {
                            current.startActivityForResult(select, PICK_BASE);
                        } catch (RuntimeException failure) {
                            current.getSharedPreferences("tlou-content-folders", Context.MODE_PRIVATE)
                                    .edit().remove("pending-picker").apply();
                            showError(current, "O seletor de pastas do Android não está disponível.");
                        }
                    }).create();
            dialog.setOnDismissListener(window -> BASE_PROMPT.set(false));
            dialog.show();
        });
    }

    public static void folderResult(Activity activity, int request, int result, Intent data) {
        if (request != PICK_BASE) return;
        android.content.SharedPreferences prefs =
                activity.getSharedPreferences("tlou-content-folders", Context.MODE_PRIVATE);
        String title = prefs.getString("pending-picker", "");
        prefs.edit().remove("pending-picker").apply();
        Uri selected = data == null ? null : data.getData();
        if (result != Activity.RESULT_OK || selected == null || !TITLES.contains(title)) return;
        try {
            activity.getContentResolver().takePersistableUriPermission(selected, Intent.FLAG_GRANT_READ_URI_PERMISSION);
        } catch (SecurityException failure) {
            showError(activity, "O Android não manteve a autorização de leitura dessa pasta.");
            return;
        }
        Context context = activity.getApplicationContext();
        new Thread(() -> {
            try {
                TlouContentPair.setBase(context, title, selected);
                Activity current = activity();
                if (current == null) return;
                current.runOnUiThread(() -> {
                    Intent pending = lastLaunch;
                    if (pending != null && title.equals(pending.getStringExtra("game_id"))) {
                        lastLaunch = null;
                        try {
                            current.startService(pending);
                            return;
                        } catch (IllegalStateException failure) {
                            android.util.Log.w("BachataPort", "O jogo pode ser iniciado pelo launcher", failure);
                        }
                    }
                    new AlertDialog.Builder(current).setMessage("Pasta base vinculada. Abra o jogo para continuar.")
                            .setPositiveButton("OK", null).show();
                });
            } catch (IOException | RuntimeException failure) {
                Activity current = activity();
                if (current != null) current.runOnUiThread(() -> showError(current, failure.getMessage()));
            }
        }, "tlou-content-picker").start();
    }

    private static void showError(Activity activity, String message) {
        if (activity.isFinishing() || activity.isDestroyed()) return;
        new AlertDialog.Builder(activity).setTitle("Pasta do jogo base").setMessage(message)
                .setPositiveButton("OK", null).show();
    }
}
