// SPDX-License-Identifier: GPL-2.0-or-later
package ro.cobrabm.fexdroid;

import android.app.Activity;
import android.app.ActivityManager;
import android.content.Context;
import android.hardware.display.DisplayManager;
import android.util.DisplayMetrics;
import android.view.Display;
import android.view.Surface;
import com.bachatas4.android.bridge.ExternalDirectRuntimeBridge;
import com.bachatas4.android.runtime.process.RuntimeProcessHandle;
import com.bachatas4.android.runtime.process.RuntimeProcessRequest;
import java.io.File;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.nio.file.StandardOpenOption;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;
import org.json.JSONException;
import org.json.JSONObject;

/** Launches the actual TLOU port using an attached Bachata Surface. */
public final class TlouPortSession implements RuntimeProcessHandle {
    static {
        System.loadLibrary("bachata_port_control");
        System.loadLibrary("bachata_port_saf");
    }

    private static final AtomicBoolean ACTIVE = new AtomicBoolean();
    private static final String SAF_SOCKET = "--bachata-saf-socket";
    private static final String SAF_TOKEN = "--bachata-saf-token";
    private final Process child;
    private final CountDownLatch stopped = new CountDownLatch(1);

    private static final class MissingBaseException extends IOException {
        final String title;

        MissingBaseException(String title) {
            super("Os arquivos do jogo base não estão acessíveis para " + title + ".");
            this.title = title;
        }
    }

    private static native long connectControl(String socket, String pad);
    private static native void reportFrames(long handle, boolean first, long frames);
    private static native void disconnectControl(long handle, int exitCode);
    private static native String stageSafBoot(String socket, String token, String hint, String output,
                                             String otherSocket, String otherToken, boolean otherIsUpdate);

    private TlouPortSession(Process child, long control, AudioBridge audio, Path work,
                            long initialFrames, boolean ownsBroker, TlouContentPair pair,
                            GameChoiceBridge choices) {
        this.child = child;
        Thread monitor = new Thread(() -> {
            int cause = -1;
            try {
                long previousFrames = initialFrames;
                boolean exited;
                do {
                    exited = child.waitFor(20, TimeUnit.MILLISECONDS);
                    long frames = Gow3Present.framesIfLoaded();
                    if (frames > previousFrames) {
                        reportFrames(control, previousFrames == initialFrames, frames - previousFrames);
                        previousFrames = frames;
                    }
                } while (!exited);
                cause = child.exitValue();
            } catch (InterruptedException cancelled) {
                child.destroyForcibly();
                Thread.currentThread().interrupt();
            } finally {
                disconnectControl(control, cause < 0 ? 1 : cause);
                Gow3Present.stop();
                audio.stop();
                if (choices != null) choices.close();
                if (pair != null) pair.close();
                if (ownsBroker) ExternalDirectRuntimeBridge.close();
                removeSessionFiles(work);
                ACTIVE.set(false);
                stopped.countDown();
            }
        }, "tlou-port-session");
        monitor.setDaemon(true);
        monitor.start();
    }

    private static Path gameDirectory(List<String> args) throws IOException {
        String gamePath = option(args, "-g");
        if (gamePath == null)
            throw new IOException("O Bachata não forneceu o caminho do jogo.");
        Path game = new File(gamePath).getCanonicalFile().toPath();
        if (Files.isRegularFile(game)) game = game.getParent();
        if (game == null || !Files.isRegularFile(game.resolve("eboot.bin")))
            throw new IOException("O port precisa de uma pasta local extraída com eboot.bin.");
        return game;
    }

    private static String option(List<String> args, String key) throws IOException {
        int index = args.indexOf(key);
        if (index < 0) return null;
        if (index + 1 >= args.size() || args.get(index + 1).isEmpty() || args.get(index + 1).startsWith("--"))
            throw new IOException("Argumento de inicialização inválido " + key);
        return args.get(index + 1);
    }

    private static Path stageGame(String socket, String token, String hint, Path work, Path state,
                                  TlouContentPair pair)
            throws IOException {
        Path staged = Files.createDirectory(work.resolve("saf-boot"));
        String error = stageSafBoot(socket, token, hint, staged.toString(),
                pair == null ? "" : pair.session.getSocketName(),
                pair == null ? "" : pair.session.getToken(), pair != null && pair.update);
        if ("BASE_DATA_REQUIRED".equals(error)) throw new MissingBaseException(hint);
        if (error != null) throw new IOException(error);
        Path game = Files.createDirectories(state.resolve("saf-input"));
        try (var paths = Files.walk(staged)) {
            for (Path path : paths.filter(Files::isRegularFile).toArray(Path[]::new)) {
                Path target = game.resolve(staged.relativize(path));
                Files.createDirectories(target.getParent());
                Files.move(path, target, StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
            }
        }
        return game;
    }

    private static GameChoiceBridge startChoices(Path state, Path pad) throws IOException {
        Activity activity = TlouFrontend.activity();
        if (activity == null) return null;
        GameChoiceBridge bridge = new GameChoiceBridge(activity, state.toFile(), () -> {
            try {
                Files.deleteIfExists(pad);
            } catch (IOException problem) {
                android.util.Log.w("BachataPort", "Falha ao soltar o controle no diálogo de saves", problem);
            }
        }, null);
        try {
            bridge.start();
            return bridge;
        } catch (IOException | RuntimeException problem) {
            bridge.close();
            throw problem;
        }
    }

    private static void removeSessionFiles(Path directory) {
        if (directory == null) return;
        try (var paths = Files.walk(directory)) {
            for (Path path : paths.sorted(Comparator.reverseOrder()).toArray(Path[]::new)) {
                Files.deleteIfExists(path);
            }
        } catch (IOException e) {
            android.util.Log.w("BachataPort", "Falha ao limpar arquivos temporários do port", e);
        }
    }

    private static Path installTools(Context context, Path work, Path state) throws IOException {
        long version;
        try {
            version = context.getPackageManager().getPackageInfo(context.getPackageName(), 0).lastUpdateTime;
        } catch (android.content.pm.PackageManager.NameNotFoundException e) {
            throw new IOException("Versão do APK indisponível.", e);
        }
        Path installed = state.resolve("tools-" + version);
        if (Files.isDirectory(installed)) return installed;
        Path staged = Files.createDirectory(work.resolve("tools"));
        try (ZipInputStream archive = new ZipInputStream(context.getAssets().open("port-fex/tlou-tools.zip"))) {
            ZipEntry entry;
            while ((entry = archive.getNextEntry()) != null) {
                Path dest = staged.resolve(entry.getName()).normalize();
                if (!dest.startsWith(staged) || dest.equals(staged))
                    throw new IOException("Entrada inválida nas ferramentas do port.");
                if (entry.isDirectory()) {
                    Files.createDirectories(dest);
                } else {
                    Files.createDirectories(dest.getParent());
                    Files.copy(archive, dest);
                }
            }
        }
        return Files.move(staged, installed);
    }

    private static String prepare(Context context, Path nativeDir, Path tools, Path game, Path update,
                                  Path prepared, Path log)
            throws IOException, InterruptedException {
        File options;
        try {
            TlouLaunchOptions.initialize(context);
            options = PortSettings.patchOptions(context);
        } catch (Exception failure) {
            throw new IOException("Falha ao gravar as opções de patches do port.", failure);
        }
        List<String> args = new ArrayList<>(List.of(
                nativeDir.resolve("libbachata_tlou_python.so").toString(),
                tools.resolve("source/android/device_prepare.py").toString(),
                "--game", game.toString(), "--out", prepared.toString(),
                "--options", options.getAbsolutePath()));
        if (update != null) {
            args.add("--update");
            args.add(update.toString());
        }
        ProcessBuilder build = new ProcessBuilder(args);
        Map<String, String> env = build.environment();
        env.put("LD_LIBRARY_PATH", nativeDir.toString());
        env.put("PYTHONHOME", tools.resolve("python").toString());
        env.put("PYTHONUTF8", "1");
        env.put("PYTHONUNBUFFERED", "1");
        Process python = build.redirectErrorStream(true)
                .redirectOutput(ProcessBuilder.Redirect.appendTo(log.toFile())).start();
        try {
            if (python.waitFor() != 0)
                throw new IOException("O preparador do port rejeitou os arquivos do jogo. Veja o diagnóstico.");
        } catch (InterruptedException cancelled) {
            python.destroyForcibly();
            throw cancelled;
        }
        Path report = prepared.resolve("patch-validation.json");
        boolean hasPatches = Files.isRegularFile(prepared.resolve("patches.bin"));
        try {
            if (Files.notExists(report) && !hasPatches) {
                JSONObject requested = new JSONObject(Files.readString(options.toPath()));
                for (String cheat : PortSettings.CHEATS) {
                    if (requested.getBoolean(cheat)) throw new IOException("Cheats exigem eboot 1.11 verificado.");
                }
                return "original";
            }
            JSONObject result = new JSONObject(Files.readString(report));
            String resolution = result.getString("resolution");
            if (!hasPatches || !result.getBoolean("validated")
                    || !List.of("original", "720", "540", "360").contains(resolution))
                throw new IOException("O preparador do port retornou patches sem validação.");
            Files.writeString(log, "BACHATA_PORT_PATCHES version=" + result.getString("game_version")
                    + " requested=" + result.getString("requested_resolution") + " resolution=" + resolution
                    + " selected=" + result.getJSONArray("selected") + "\n", StandardOpenOption.APPEND);
            return resolution;
        } catch (JSONException failure) {
            throw new IOException("Relatório de validação de patches inválido.", failure);
        }
    }

    private static void configurePort(Context context, Map<String, String> env, Path output,
                                      Path driver, String resolution) throws IOException {
        PortSettings.environment(context, env, resolution);
        env.remove("TLOU_AOT_SPLIT_PRIME");
        // GameActivity's retail memory contract prevents the devkit debug arena.
        env.put("GOW3_DMEM_REPORT_MB", "4608");
        env.put("GOW3_JITTER", "0");
        env.put("GOW3_OBJECT_MOTION", "0");
        env.put("GOW3_FSR1", "0");
        env.put("GOW3_RCAS", "0");
        env.put("TLOU_FRAME_SUMMARY", "1");

        DisplayMetrics metrics = context.getResources().getDisplayMetrics();
        env.put("GOW3_SCREEN_W", Integer.toString(Math.max(metrics.widthPixels, metrics.heightPixels)));
        env.put("GOW3_SCREEN_H", Integer.toString(Math.min(metrics.widthPixels, metrics.heightPixels)));
        DisplayManager displayManager = context.getSystemService(DisplayManager.class);
        Display display = displayManager == null ? null : displayManager.getDisplay(Display.DEFAULT_DISPLAY);
        if (display != null) env.put("GOW3_DISPLAY_HZ", Integer.toString(Math.round(display.getRefreshRate())));
        String presentProfile = TlouDevicePolicy.configureCompactPresent(env);

        ActivityManager activityManager = context.getSystemService(ActivityManager.class);
        ActivityManager.MemoryInfo memory = new ActivityManager.MemoryInfo();
        if (activityManager != null) activityManager.getMemoryInfo(memory);
        String renderer;
        try {
            renderer = BuiltinDrivers.renderer();
        } catch (RuntimeException | LinkageError failure) {
            android.util.Log.w("BachataPort", "Falha ao detectar o renderizador EGL", failure);
            renderer = "";
        }
        String memoryProfile = TlouDevicePolicy.configureMemory(env, memory.totalMem, renderer);
        String compatibility = TlouDevicePolicy.configureA6xxCompatibility(env, renderer);
        String driverProfile = driver == null ? "" : driver.getParent().getFileName().toString();
        String profileId = driverProfile.toLowerCase(Locale.ROOT);
        // Bachata's stock Turnip V39 package is indexed by its archive digest.
        boolean turnipV39 = profileId.contains("bd457b30f195cf93")
                || (profileId.contains("turnip") && profileId.contains("v39"));
        // As in the port, keep V39 warm-up from racing queue submission on these GPUs.
        if (turnipV39 && (renderer.contains("750") || renderer.contains("840"))) {
            env.put("TLOU_NO_BACKGROUND_WARMUP", "1");
            if (renderer.contains("840")) env.put("TLOU_NO_SAMPLER_PUSH", "1");
        }
        TlouDevicePolicy.configureUbwcHint(env, "auto", renderer, env.get("GOW3_VULKAN_DRIVER"), driverProfile);
        Files.writeString(output, "BACHATA_PORT_PROFILE direct-memory-report-mib="
                + env.get("GOW3_DMEM_REPORT_MB") + " presentation=" + presentProfile
                + " gpu-memory=" + memoryProfile + " gpu-compatibility=" + compatibility
                + " warmup=" + (env.containsKey("TLOU_NO_BACKGROUND_WARMUP") ? "on-demand" : "default")
                + " upscaler=" + env.get("GOW3_UPSCALER") + "\n", StandardOpenOption.APPEND);
    }

    public static RuntimeProcessHandle launch(Context context, RuntimeProcessRequest request, Surface surface) {
        if (!ACTIVE.compareAndSet(false, true))
            throw new IllegalStateException("Uma sessão do port já está em execução.");
        AudioBridge audio = null;
        long control = 0;
        boolean presenting = false;
        boolean ownsBroker = false;
        TlouContentPair pair = null;
        GameChoiceBridge choices = null;
        Path work = null;
        try {
            Path nativeDir = new File(context.getApplicationInfo().nativeLibraryDir).toPath();
            Path state = Files.createDirectories(context.getFilesDir().toPath().resolve("tlou-fex"));
            work = Files.createTempDirectory(state, "s");
            Path pad = work.resolve("pad");
            Path socket = BachataControlSocket.resolve(request.getStorageRoot(), request.getSocketPath());
            for (int attempt = 0; attempt < 21; attempt++) {
                control = connectControl(socket.toString(), pad.toString());
                if (control != 0) break;
                if (attempt < 20) Thread.sleep(50);
            }
            if (control == 0) throw new IOException("Falha na conexão entre o port e o Bachata.");
            Path output = request.getOutputPath();
            Files.writeString(output, "BACHATA_PORT_CONTROL connected\n", StandardOpenOption.CREATE,
                    StandardOpenOption.APPEND);

            File override = request.getOverrideRoot().toFile();
            List<String> requested = request.getArguments();
            List<String> launchArgs = ExternalDirectRuntimeBridge.nativeArguments(requested, override);
            ownsBroker = !requested.contains(SAF_SOCKET) && launchArgs.contains(SAF_SOCKET);
            String safSocket = option(launchArgs, SAF_SOCKET);
            String safToken = option(launchArgs, SAF_TOKEN);
            if ((safSocket == null) != (safToken == null))
                throw new IOException("Conexão incompleta com a pasta autorizada do Bachata.");
            String safRoot = override.getName();
            if (safSocket != null) pair = TlouContentPair.open(context, safRoot);
            Path game = safSocket == null ? gameDirectory(launchArgs) :
                    stageGame(safSocket, safToken, safRoot, work, state, pair);
            Files.writeString(output, safSocket == null ? "BACHATA_PORT_CONTENT local\n" :
                    "BACHATA_PORT_CONTENT SAF boot-files-ready layers=" + (pair == null ? "single" : "base+update")
                            + "\n", StandardOpenOption.APPEND);
            Path prepared = state.resolve(safSocket == null ? "prepared" : "prepared-saf");
            Path present = work.resolve("p");
            Path fifo = work.resolve("pcm");
            File log = output.toFile();
            Path tools = installTools(context, work, state);
            Path update = safSocket == null ? TlouContentPair.localUpdate(game, safRoot) : null;
            String resolution = prepare(context, nativeDir, tools, game, update, prepared, output);
            Path app0 = prepared.resolve("tlou-view");
            if (safSocket == null)
                Files.writeString(output, TlouApp0Assets.ensure(app0.toFile()) + "\n", StandardOpenOption.APPEND);
            Path user = Files.createDirectories(state.resolve("user"));
            List<String> args = new ArrayList<>(List.of(
                    nativeDir.resolve("libbachata_tlou_probe.so").toString(),
                    prepared.resolve("boot-linked.bin").toString(),
                    "--low-image", "--no-game-hooks", "--timeout", "0",
                    "--content-profile", prepared.resolve("content.bin").toString(),
                    "--app0", app0.toString(), "--user", user.toString()));
            Path patches = prepared.resolve("patches.bin");
            if (Files.isRegularFile(patches)) {
                args.add("--patches");
                args.add(patches.toString());
            }

            ProcessBuilder runtime = new ProcessBuilder(args).directory(app0.toFile())
                    .redirectErrorStream(true).redirectOutput(ProcessBuilder.Redirect.appendTo(log));
            Map<String, String> env = runtime.environment();
            env.remove("BB_AOT");
            env.remove("LD_PRELOAD");
            env.put("LD_LIBRARY_PATH", nativeDir.toString());
            env.put("GOW3_ANDROID_PORT", "1");
            env.put("GOW3_ANDROID_INPUT", "1");
            env.put("GOW3_PAD_FILE", pad.toString());
            env.put("GOW3_PAD_QUIET", "1");
            env.put("GOW3_PRESENT_SOCKET", present.toString());
            env.put("GOW3_GPU_USER_DIR", state.toString());
            env.put("TMPDIR", work.toString());
            env.remove("BACHATA_PORT_SAF_SOCKET");
            env.remove("BACHATA_PORT_SAF_TOKEN");
            env.remove("BACHATA_PORT_SAF_ROOT");
            if (safSocket != null) {
                env.put("BACHATA_PORT_SAF_SOCKET", safSocket);
                env.put("BACHATA_PORT_SAF_TOKEN", safToken);
                env.put("BACHATA_PORT_SAF_ROOT", safRoot);
                if (pair != null) {
                    env.put("BACHATA_PORT_SAF_OTHER_SOCKET", pair.session.getSocketName());
                    env.put("BACHATA_PORT_SAF_OTHER_TOKEN", pair.session.getToken());
                    env.put("BACHATA_PORT_SAF_OTHER_UPDATE", pair.update ? "1" : "0");
                }
            }
            env.put("XDG_RUNTIME_DIR", work.toString());
            env.put("HOME", state.toString());
            String driverDirectory = request.getEnvironment().get("BACHATA_VULKAN_DRIVER_DIR");
            String driverName = request.getEnvironment().get("BACHATA_VULKAN_DRIVER_NAME");
            Path driver = null;
            if (driverDirectory != null && driverName != null) {
                driver = new File(driverDirectory, driverName).getCanonicalFile().toPath();
                if (!Files.isRegularFile(driver)) throw new IOException("Driver Vulkan do Bachata indisponível.");
                env.put("GOW3_VULKAN_DRIVER", driver.toString());
                env.put("LD_LIBRARY_PATH", nativeDir + File.pathSeparator + driver.getParent());
            }
            configurePort(context, env, output, driver, resolution);
            choices = startChoices(state, pad);
            audio = new AudioBridge(fifo.toFile());
            audio.start();
            if (audio.awaitReady(5000)) env.put("GOW3_AUDIO_FIFO", fifo.toString());
            else env.put("GOW3_AUDIO", "none");
            String status = Gow3Present.startForPort(surface, present.toString());
            presenting = true;
            if (!"present running".equals(status)) throw new IOException(status);
            long initialFrames = Gow3Present.framesIfLoaded();
            return new TlouPortSession(runtime.start(), control, audio, work, initialFrames, ownsBroker, pair, choices);
        } catch (IOException | RuntimeException | InterruptedException problem) {
            if (problem instanceof InterruptedException) Thread.currentThread().interrupt();
            if (control != 0) disconnectControl(control, 1);
            if (presenting) Gow3Present.stop();
            if (audio != null) audio.stop();
            if (choices != null) choices.close();
            if (pair != null) pair.close();
            if (ownsBroker) ExternalDirectRuntimeBridge.close();
            removeSessionFiles(work);
            ACTIVE.set(false);
            if (problem instanceof MissingBaseException) TlouFrontend.requestBase(((MissingBaseException) problem).title);
            throw new IllegalStateException("Falha ao iniciar o port FEX de The Last of Us. "
                    + problem.getMessage(), problem);
        }
    }

    @Override public void destroy() { child.destroy(); }
    @Override public void destroyForcibly() { child.destroyForcibly(); }
    @Override public boolean isAlive() { return stopped.getCount() != 0; }
    @Override public boolean waitFor(long time, TimeUnit unit) throws InterruptedException {
        return stopped.await(time, unit);
    }
    @Override public Integer getExitCode() {
        return child.isAlive() ? null : child.exitValue();
    }
}
