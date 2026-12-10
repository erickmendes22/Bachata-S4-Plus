// SPDX-License-Identifier: GPL-2.0-or-later
package ro.cobrabm.fexdroid;

import java.nio.file.Files;
import java.nio.file.Path;

final class TlouAssetViewTest {
    public static void main(String[] args) throws Exception {
        Path fixture = Path.of(args[0]);
        Path original = Files.createDirectories(fixture.resolve("game"));
        Path originalBuild = Files.createDirectories(original.resolve("dvdroot_ps4/build/ps4/main"));
        Path direct = Files.createDirectories(original.resolve("build/ps4/main"));
        Path view = Files.createDirectories(fixture.resolve("view"));
        Files.createSymbolicLink(view.resolve("dvdroot_ps4"), original.resolve("dvdroot_ps4"));
        Files.createSymbolicLink(view.resolve("build"), original.resolve("build"));
        Path archives = Files.createDirectories(originalBuild.resolve("publish1/shaders/bytecode"));
        Files.writeString(archives.resolve("shader.vxo"), "synthetic shader");
        Files.writeString(originalBuild.resolve("common-textures.psarc"), "base");
        Files.writeString(direct.resolve("common-textures.psarc"), "update");
        TlouApp0Assets.ensure(view.toFile());
        Path app0 = view.resolve("build/ps4/main");
        if (!Files.readString(app0.resolve("publish1/shaders/bytecode/shader.vxo")).equals("synthetic shader"))
            throw new AssertionError("Missing shader path in the private /app0 view");
        if (!Files.readString(app0.resolve("common-textures.psarc")).equals("update"))
            throw new AssertionError("Nested data replaced an existing game update");
        if (Files.exists(direct.resolve("publish1")))
            throw new AssertionError("Asset mapping modified the source game folder");
        System.out.println("TLOU port asset view verified");
    }
}
