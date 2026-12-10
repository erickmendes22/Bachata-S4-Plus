// SPDX-License-Identifier: GPL-2.0-or-later
package ro.cobrabm.fexdroid;

import android.content.ContentResolver;
import android.content.Context;
import android.content.UriPermission;
import android.net.Uri;
import android.provider.DocumentsContract;
import com.bachatas4.android.data.AndroidGameDocumentTree;
import com.bachatas4.android.data.ParamSfoReader;
import com.bachatas4.android.data.ParamSfoMetadata;
import com.bachatas4.android.service.SafBrokerSession;
import com.bachatas4.android.service.SafGameBroker;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.Locale;

/** Connects a same-title base or update already covered by a saved Android grant. */
final class TlouContentPair {
    private static final String STORAGE_PROVIDER = "com.android.externalstorage.documents";
    final SafBrokerSession session;
    final boolean update;

    private TlouContentPair(SafBrokerSession session, boolean update) {
        this.session = session;
        this.update = update;
    }

    private static boolean contains(String root, String id) {
        return id.equals(root) || id.startsWith(root.endsWith(":") ? root : root + "/");
    }

    private static boolean sameTitle(InputStream sfo, String title) throws IOException {
        if (sfo == null) return false;
        ByteArrayOutputStream data = new ByteArrayOutputStream();
        byte[] buffer = new byte[4096];
        int count;
        while ((count = sfo.read(buffer)) > 0 && data.size() <= 1024 * 1024)
            data.write(buffer, 0, count);
        if (data.size() > 1024 * 1024) return false;
        ParamSfoMetadata metadata = ParamSfoReader.INSTANCE.parse(data.toByteArray());
        return metadata != null && title.equals(metadata.getTitleId());
    }

    static Path localUpdate(Path game, String title) throws IOException {
        for (String suffix : List.of("-UPDATE", "-update", "-patch")) {
            Path candidate = game.resolveSibling(game.getFileName() + suffix);
            for (Path root : List.of(candidate, candidate.resolve("app0"), candidate.resolve("Image0"))) {
                Path sfo = root.resolve("sce_sys/param.sfo");
                if (!Files.isRegularFile(sfo)) continue;
                try (InputStream input = Files.newInputStream(sfo)) {
                    if (sameTitle(input, title)) return root;
                }
            }
        }
        return null;
    }

    static TlouContentPair open(Context context, String title) {
        if (!title.matches("CUSA[0-9]{5}")) return null;
        String stored = context.getSharedPreferences("direct-games", Context.MODE_PRIVATE).getString(title, "");
        Uri selected = Uri.parse(stored);
        if (!STORAGE_PROVIDER.equals(selected.getAuthority()) || !DocumentsContract.isTreeUri(selected)) return null;
        String id = DocumentsContract.isDocumentUri(context, selected) ?
                DocumentsContract.getDocumentId(selected) : DocumentsContract.getTreeDocumentId(selected);
        if (id.endsWith("/app0") || id.toLowerCase(Locale.ROOT).endsWith("/image0"))
            id = id.substring(0, id.lastIndexOf('/'));
        String lower = id.toLowerCase(Locale.ROOT);
        int updateEnding = lower.endsWith("-update") ? 7 : lower.endsWith("-patch") ? 6 : 0;
        List<String> candidates = updateEnding == 0 ?
                List.of(id + "-UPDATE", id + "-update", id + "-patch") :
                        List.of(id.substring(0, id.length() - updateEnding));
        ContentResolver content = context.getContentResolver();
        for (String candidate : candidates) {
            for (UriPermission permission : content.getPersistedUriPermissions()) {
                Uri grant = permission.getUri();
                if (!permission.isReadPermission() || !STORAGE_PROVIDER.equals(grant.getAuthority()) ||
                        !DocumentsContract.isTreeUri(grant) ||
                        !contains(DocumentsContract.getTreeDocumentId(grant), candidate)) continue;
                for (String directory : List.of(candidate, candidate + "/app0", candidate + "/Image0")) {
                    Uri root = DocumentsContract.buildDocumentUriUsingTree(grant, directory);
                    try (InputStream sfo = new AndroidGameDocumentTree(content, root.toString())
                            .open("sce_sys/param.sfo")) {
                        if (!sameTitle(sfo, title)) continue;
                        return new TlouContentPair(new SafGameBroker(content).start(root.toString()), updateEnding == 0);
                    } catch (IOException | IllegalArgumentException | SecurityException unavailable) {
                        // Try the next layout covered by the existing grant.
                    }
                }
            }
        }
        return null;
    }

    void close() { session.close(); }
}
