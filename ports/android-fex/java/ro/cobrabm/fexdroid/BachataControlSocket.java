// SPDX-License-Identifier: GPL-2.0-or-later
package ro.cobrabm.fexdroid;

import java.io.IOException;
import java.nio.file.Path;

final class BachataControlSocket {
    private BachataControlSocket() {}

    static Path resolve(Path storageRoot, String socketPath) throws IOException {
        Path requested = Path.of(socketPath);
        if (!requested.isAbsolute() || requested.getParent() == null)
            throw new IOException("O Bachata não forneceu um caminho absoluto para o socket de controle.");

        // EmulationService supplies the absolute File.getPath() used to bind the
        // socket. Canonicalize its parent exactly as NativeRuntimeProcessLauncher
        // does, since Android can expose the app directory under two names.
        Path root = storageRoot.toRealPath();
        Path socket = requested.getParent().toRealPath().resolve(requested.getFileName()).normalize();
        if (socket.equals(root) || !socket.startsWith(root))
            throw new IOException("Socket fora do diretório do Bachata.");
        return socket;
    }
}
