// SPDX-License-Identifier: GPL-2.0-or-later
package ro.cobrabm.fexdroid;

import java.io.IOException;
import java.net.StandardProtocolFamily;
import java.net.UnixDomainSocketAddress;
import java.nio.ByteBuffer;
import java.nio.channels.ServerSocketChannel;
import java.nio.channels.SocketChannel;
import java.nio.file.Files;
import java.nio.file.Path;

public final class BachataControlSocketTest {
    public static void main(String[] args) throws IOException {
        Path dir = Path.of(args[0]).toRealPath();
        Path files = Files.createDirectory(dir.resolve("files"));
        Path alias = Files.createSymbolicLink(dir.resolve("alias"), files);
        Path address = alias.resolve("runtime-control.sock");
        Path outside = Files.createDirectory(dir.resolve("outside"));
        Path escape = Files.createSymbolicLink(files.resolve("escape"), outside);
        reject(files, outside.resolve("runtime-control.sock").toString());
        reject(files, escape.resolve("runtime-control.sock").toString());
        reject(files, "runtime-control.sock");

        try (ServerSocketChannel server = ServerSocketChannel.open(StandardProtocolFamily.UNIX)) {
            server.bind(UnixDomainSocketAddress.of(address));
            Path socket = BachataControlSocket.resolve(files, address.toString());
            if (!socket.equals(files.resolve(address.getFileName())))
                throw new AssertionError("The two Android app-directory names must resolve to the same socket");
            if (!socket.equals(BachataControlSocket.resolve(alias, address.toString())))
                throw new AssertionError("The storage root can also use the alias");
            try (SocketChannel client = SocketChannel.open(UnixDomainSocketAddress.of(socket));
                 SocketChannel accepted = server.accept()) {
                client.write(ByteBuffer.wrap(new byte[]{42}));
                ByteBuffer received = ByteBuffer.allocate(1);
                if (accepted.read(received) != 1 || received.get(0) != 42)
                    throw new AssertionError("The canonical path did not reach the bound socket");
            }
        }
        System.out.println("Bachata control socket aliases and connection verified");
    }

    private static void reject(Path files, String path) throws IOException {
        try {
            BachataControlSocket.resolve(files, path);
        } catch (IOException expected) {
            return;
        }
        throw new AssertionError("Accepted a socket outside the app storage: " + path);
    }
}
