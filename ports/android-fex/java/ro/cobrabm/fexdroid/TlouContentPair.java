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
import java.io.DataInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.ByteBuffer;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.Locale;

/** Connects a same-title base or update already covered by a saved Android grant. */
final class TlouContentPair {
    private static final String STORAGE_PROVIDER = "com.android.externalstorage.documents";
    private static final String BASE_PREFS = "tlou-content-folders";
    private static final List<String> BASE_FILES = List.of("build/ps4/main/bin.psarc",
            "build/ps4/main/core.psarc", "build/ps4/main/common.psarc",
            "build/ps4/main/sp-common.psarc", "build/ps4/main/data.psarc",
            "bin.psarc", "core.psarc", "common.psarc", "sp-common.psarc", "data.psarc",
            "build/ps4/main/publish1/bin-2863488/shaders/bytecode/VS_ScreenSpace.vxo");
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

    private static boolean hasBaseAssets(AndroidGameDocumentTree tree) {
        for (String prefix : List.of("", "dvdroot_ps4/", "app0/", "app0/dvdroot_ps4/",
                "Image0/", "Image0/dvdroot_ps4/")) {
            for (String file : BASE_FILES) {
                try (InputStream stream = tree.open(prefix + file)) {
                    if (stream == null) continue;
                    if (!file.endsWith(".psarc")) {
                        if (stream.read() >= 0) return true;
                    } else {
                        byte[] bytes = new byte[32];
                        new DataInputStream(stream).readFully(bytes);
                        ByteBuffer header = ByteBuffer.wrap(bytes);
                        long toc = Integer.toUnsignedLong(header.getInt(12));
                        int entry = header.getInt(16);
                        int count = header.getInt(20);
                        int block = header.getInt(24);
                        if (header.getInt(0) == 0x50534152 && entry >= 30 && entry <= 256
                                && count > 0 && count <= 1_000_000 && block > 0 && block <= 16 * 1024 * 1024
                                && toc >= 32L + (long) entry * count) return true;
                    }
                } catch (IOException | IllegalArgumentException missing) {
                    // Check the alternate layout.
                }
            }
        }
        return false;
    }

    private static String documentId(Context context, Uri uri) {
        return DocumentsContract.isDocumentUri(context, uri) ?
                DocumentsContract.getDocumentId(uri) : DocumentsContract.getTreeDocumentId(uri);
    }

    private static Uri findBase(Context context, Uri granted, String title) {
        if (!STORAGE_PROVIDER.equals(granted.getAuthority()) || !DocumentsContract.isTreeUri(granted)) return null;
        String id = documentId(context, granted);
        String prefix = id + (id.endsWith(":") ? "" : "/");
        String child = prefix + title;
        for (String directory : List.of(id, prefix + "app0", prefix + "Image0",
                child, child + "/app0", child + "/Image0")) {
            Uri candidate = DocumentsContract.buildDocumentUriUsingTree(granted, directory);
            try {
                AndroidGameDocumentTree tree = new AndroidGameDocumentTree(context.getContentResolver(),
                        candidate.toString());
                try (InputStream sfo = tree.open("sce_sys/param.sfo")) {
                    if (sameTitle(sfo, title) && hasBaseAssets(tree)) return candidate;
                }
            } catch (IOException | IllegalArgumentException | SecurityException unavailable) {
                // A granted parent can contain unrelated folders.
            }
        }
        return null;
    }

    static void setBase(Context context, String title, Uri granted) throws IOException {
        Uri base = findBase(context, granted, title);
        if (base == null) throw new IOException("A pasta não contém os arquivos do jogo base " + title
                + ". Selecione a pasta extraída com sce_sys e os arquivos de dados.");
        if (!context.getSharedPreferences(BASE_PREFS, Context.MODE_PRIVATE)
                .edit().putString(title, base.toString()).commit())
            throw new IOException("O Bachata não conseguiu gravar o vínculo da pasta base.");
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
        String id = documentId(context, selected);
        String selectedId = id;
        ContentResolver content = context.getContentResolver();
        String explicit = context.getSharedPreferences(BASE_PREFS, Context.MODE_PRIVATE).getString(title, "");
        if (!explicit.isEmpty()) {
            Uri base = findBase(context, Uri.parse(explicit), title);
            if (base != null && !selectedId.equals(documentId(context, base)))
                return new TlouContentPair(new SafGameBroker(content).start(base.toString()), false);
        }
        if (id.endsWith("/app0") || id.toLowerCase(Locale.ROOT).endsWith("/image0"))
            id = id.substring(0, id.lastIndexOf('/'));
        String lower = id.toLowerCase(Locale.ROOT);
        int updateEnding = lower.endsWith("-update") ? 7 : lower.endsWith("-patch") ? 6 : 0;
        List<String> candidates = updateEnding == 0 ?
                List.of(id + "-UPDATE", id + "-update", id + "-patch") :
                        List.of(id.substring(0, id.length() - updateEnding));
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
        if (findBase(context, selected, title) != null) return null;
        for (UriPermission permission : content.getPersistedUriPermissions()) {
            if (!permission.isReadPermission()) continue;
            Uri base = findBase(context, permission.getUri(), title);
            if (base != null && !selectedId.equals(documentId(context, base)))
                return new TlouContentPair(new SafGameBroker(content).start(base.toString()), false);
        }
        return null;
    }

    void close() { session.close(); }
}
