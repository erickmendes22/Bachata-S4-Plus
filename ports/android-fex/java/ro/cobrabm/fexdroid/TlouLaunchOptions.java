// SPDX-License-Identifier: GPL-2.0-or-later
package ro.cobrabm.fexdroid;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Context;
import android.content.SharedPreferences;
import android.widget.ArrayAdapter;
import android.widget.CheckBox;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Spinner;
import android.widget.TextView;
import com.bachatas4.android.feature.session.SessionViewModel;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.atomic.AtomicBoolean;

public final class TlouLaunchOptions {
    private static final List<String> RESOLUTIONS = List.of("original", "720", "540", "360");
    private static final String[] EFFECT_LABELS = {"Desativar SSAO", "Desativar desfoque de movimento",
            "Desativar profundidade de campo", "Desativar bloom", "Desativar sombras solares",
            "Desativar subsurface", "Desativar sombras de luzes omni (1.11)",
            "Desativar sombras de holofotes (1.11)"};
    private static final String[] CHEAT_LABELS = {"Munição infinita", "Lanterna infinita"};
    private static final AtomicBoolean SHOWING = new AtomicBoolean();

    private TlouLaunchOptions() {}

    static void initialize(Context context) {
        SharedPreferences preferences = PortSettings.prefs(context);
        SharedPreferences.Editor defaults = preferences.edit();
        if (!preferences.contains("resolution")) defaults.putString("resolution", "720");
        for (String key : PortSettings.EFFECTS) {
            if (!preferences.contains(key)) defaults.putBoolean(key,
                    !key.equals("omni_light_shadows") && !key.equals("spot_light_shadows"));
        }
        defaults.apply();
    }

    public static boolean confirm(SessionViewModel session, String title) {
        Activity activity = TlouFrontend.activity();
        if (!TlouFrontend.supports(title) || activity == null) return false;
        if (SHOWING.compareAndSet(false, true)) activity.runOnUiThread(() -> {
            if (TlouFrontend.activity() == activity) show(activity, () -> session.launchWithPortOptions(title));
            else {
                SHOWING.set(false);
                session.launchWithPortOptions(title);
            }
        });
        return true;
    }

    private static void show(Activity activity, Runnable launch) {
        SharedPreferences preferences = PortSettings.prefs(activity);
        LinearLayout panel = new LinearLayout(activity);
        panel.setOrientation(LinearLayout.VERTICAL);
        int padding = Math.round(20 * activity.getResources().getDisplayMetrics().density);
        panel.setPadding(padding, padding / 2, padding, 0);
        ScrollView scroll = new ScrollView(activity);
        scroll.addView(panel);

        heading(panel, "Resolução interna");
        Spinner resolution = new Spinner(activity);
        String[] sizes = {TlouLanguage.t(activity, "Original (1080p)"), "1280 × 720", "960 × 540", "640 × 360"};
        ArrayAdapter<String> adapter = new ArrayAdapter<>(activity, android.R.layout.simple_spinner_item, sizes);
        adapter.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);
        resolution.setAdapter(adapter);
        resolution.setSelection(Math.max(0, RESOLUTIONS.indexOf(preferences.getString("resolution", "720"))));
        panel.addView(resolution);

        List<CheckBox> effects = toggles(panel, preferences, PortSettings.EFFECTS, EFFECT_LABELS);
        heading(panel, "CHEATS (1.11)");
        List<CheckBox> cheats = toggles(panel, preferences, PortSettings.CHEATS, CHEAT_LABELS);
        AlertDialog dialog = new AlertDialog.Builder(activity)
                .setTitle(TlouLanguage.t(activity, "Patches") + " · The Last of Us Remastered")
                .setView(scroll)
                .setNegativeButton(TlouLanguage.t(activity, "Cancelar"), null)
                .setNeutralButton(TlouLanguage.t(activity, "Restaurar patches e resolução"), null)
                .setPositiveButton(TlouLanguage.t(activity, "Jogar"), (window, id) -> {
                    SharedPreferences.Editor edited = preferences.edit()
                            .putString("resolution", RESOLUTIONS.get(resolution.getSelectedItemPosition()));
                    save(edited, PortSettings.EFFECTS, effects);
                    save(edited, PortSettings.CHEATS, cheats);
                    edited.apply();
                    launch.run();
                }).create();
        dialog.setOnDismissListener(window -> SHOWING.set(false));
        dialog.show();
        dialog.getButton(AlertDialog.BUTTON_NEUTRAL).setOnClickListener(view -> {
            resolution.setSelection(0);
            effects.forEach(toggle -> toggle.setChecked(false));
            cheats.forEach(toggle -> toggle.setChecked(false));
        });
    }

    private static void heading(LinearLayout panel, String caption) {
        TextView heading = new TextView(panel.getContext());
        heading.setText(TlouLanguage.t(panel.getContext(), caption));
        panel.addView(heading);
    }

    private static List<CheckBox> toggles(LinearLayout panel, SharedPreferences preferences,
                                         String[] keys, String[] labels) {
        List<CheckBox> toggles = new ArrayList<>();
        for (int i = 0; i < keys.length; i++) {
            CheckBox control = new CheckBox(panel.getContext());
            control.setText(TlouLanguage.t(panel.getContext(), labels[i]));
            control.setChecked(preferences.getBoolean(keys[i], false));
            panel.addView(control);
            toggles.add(control);
        }
        return toggles;
    }

    private static void save(SharedPreferences.Editor options, String[] keys, List<CheckBox> toggles) {
        for (int i = 0; i < keys.length; i++) options.putBoolean(keys[i], toggles.get(i).isChecked());
    }
}
