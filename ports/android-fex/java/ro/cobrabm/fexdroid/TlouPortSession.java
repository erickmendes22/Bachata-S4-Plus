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
import com.bachatas4.android.runtime.process.SafRuntimeMount;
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

/** Launches the actual TLOU port using an attached Bachata Surface. */
public final class TlouPortSession implements RuntimeProcessHandle {
    static {
        System.loadLibrary("bachata_port_control");
        System.loadLibrary("bachata_port_saf");
    }

    private static final AtomicBoolean ACTIVE = new AtomicBoolean();
    private static final String SAF_SOCKET = "--bachata-saf-socket";
    private static final String SAF_TOKEN = "--bachata-saf-token";
    private final PortProcess processes = new PortProcess();
    private final Thread worker;
    private volatile Integer exitCode;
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

    private TlouPortSession(Context context, RuntimeProcessRequest request, Surface surface) {
        worker = new Thread(() -> run(context, request, surface), "tlou-port-session");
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

    private void prepare(Path nativeDir, Path tools, Path game, Path update, Path prepared, Path log)
            throws IOException, InterruptedException {
        List<String> args = new ArrayList<>(List.of(
                nativeDir.resolve("libbachata_tlou_python.so").toString(),
                tools.resolve("source/android/device_prepare.py").toString(),
                "--game", game.toString(), "--out", prepared.toString()));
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
        Process python = processes.start(build.redirectErrorStream(true)
                .redirectOutput(ProcessBuilder.Redirect.appendTo(log.toFile())));
        if (python.waitFor() != 0) throw new IOException("O preparador do port rejeitou os arquivos do jogo.");
        processes.checkpoint();
    }

    private static void log(Path output, String message) {
        try {
            Files.writeString(output, "BACHATA_PORT " + message + "\n", StandardOpenOption.CREATE,
                    StandardOpenOption.APPEND);
        } catch (IOException failure) {
            android.util.Log.w("BachataPort", message, failure);
        }
    }

    private static void configurePort(Context context, Map<String, String> env, Path output,
                                      Path driver) throws IOException {
        PortSettings.environment(context, env, "original");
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
        env.put("BACHATA_PORT_JOB_SLEEP", TlouDevicePolicy.usePatchedJobSleep(renderer) ? "1" : "0");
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
                + " guest-job-sleep=" + env.get("BACHATA_PORT_JOB_SLEEP")
                + " readback-wake=" + env.get("GOW3_READBACK_WAKE")
                + " warmup=" + (env.containsKey("TLOU_NO_BACKGROUND_WARMUP") ? "on-demand" : "default")
                + " upscaler=" + env.get("GOW3_UPSCALER") + "\n", StandardOpenOption.APPEND);
    }

    public static RuntimeProcessHandle launch(Context context, RuntimeProcessRequest request, Surface surface) {
        if (!ACTIVE.compareAndSet(false, true))
            throw new IllegalStateException("Uma sessão do port já está em execução.");
        TlouPortSession session = new TlouPortSession(context, request, surface);
        session.worker.start();
        return session;
    }

    private void run(Context context, RuntimeProcessRequest request, Surface surface) {
        AudioBridge audio = null;
        long control = 0;
        boolean presenting = false;
        boolean ownsBroker = false;
        TlouContentPair pair = null;
        GameChoiceBridge choices = null;
        Path work = null;
        Path output = request.getOutputPath();
        String phase = "open-session";
        int status = 1;
        try {
            processes.checkpoint();
            log(output, "phase=" + phase);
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
            phase = "game-storage";
            log(output, "phase=" + phase);

            File override = request.getOverrideRoot().toFile();
            List<String> requested = request.getArguments();
            SafRuntimeMount mount = request.getSafMount();
            List<String> launchArgs = mount == null ?
                    ExternalDirectRuntimeBridge.nativeArguments(requested, override) : requested;
            ownsBroker = mount == null && !requested.contains(SAF_SOCKET) && launchArgs.contains(SAF_SOCKET);
            String safSocket = mount == null ? option(launchArgs, SAF_SOCKET) : mount.getSocketName();
            String safToken = mount == null ? option(launchArgs, SAF_TOKEN) : mount.getToken();
            if ((safSocket == null) != (safToken == null))
                throw new IOException("Conexão incompleta com a pasta autorizada do Bachata.");
            String safRoot = override.getName();
            if (safSocket != null) pair = TlouContentPair.open(context, safRoot);
            processes.checkpoint();
            Path game = safSocket == null ? gameDirectory(launchArgs) :
                    stageGame(safSocket, safToken, safRoot, work, state, pair);
            processes.checkpoint();
            Files.writeString(output, safSocket == null ? "BACHATA_PORT_CONTENT local\n" :
                    "BACHATA_PORT_CONTENT SAF boot-files-ready layers=" + (pair == null ? "single" : "base+update")
                            + "\n", StandardOpenOption.APPEND);
            Path prepared = state.resolve(safSocket == null ? "prepared" : "prepared-saf");
            Path present = work.resolve("p");
            Path fifo = work.resolve("pcm");
            File log = output.toFile();
            Path tools = installTools(context, work, state);
            Path update = safSocket == null ? TlouContentPair.localUpdate(game, safRoot) : null;
            phase = "link-game";
            log(output, "phase=" + phase);
            prepare(nativeDir, tools, game, update, prepared, output);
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
            env.put("BACHATA_PATCH_STORAGE", context.getFilesDir().getAbsolutePath());
            env.put("BACHATA_PATCH_RUNTIME", request.getRuntimeRoot().toString());
            env.put("BACHATA_PORT_STABILITY", tools.resolve("stability").toString());
            env.remove("BACHATA_MANAGED_PATCH_SESSION");
            String managed = request.getPatchSessionPath();
            if (managed != null && !managed.isEmpty()) {
                Path storage = context.getFilesDir().toPath().toRealPath();
                Path session = storage.resolve(managed).normalize();
                if (session.startsWith(storage) && Files.isRegularFile(session) && session.toRealPath().startsWith(storage))
                    env.put("BACHATA_MANAGED_PATCH_SESSION", session.toString());
                else env.put("BACHATA_MANAGED_PATCH_SESSION", work.resolve("missing-patch-session").toString());
            }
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
            configurePort(context, env, output, driver);
            processes.checkpoint();
            phase = "start-fex";
            log(output, "phase=" + phase);
            choices = startChoices(state, pad);
            audio = new AudioBridge(fifo.toFile());
            audio.start();
            if (audio.awaitReady(5000)) env.put("GOW3_AUDIO_FIFO", fifo.toString());
            else env.put("GOW3_AUDIO", "none");
            String presenter = Gow3Present.startForPort(surface, present.toString());
            presenting = true;
            if (!"present running".equals(presenter)) throw new IOException(presenter);
            long previousFrames = Gow3Present.framesIfLoaded();
            boolean firstFrame = true;
            Process child = processes.start(runtime);
            phase = "wait-first-frame";
            log(output, "phase=" + phase);
            while (!child.waitFor(20, TimeUnit.MILLISECONDS)) {
                processes.checkpoint();
                long frames = Gow3Present.framesIfLoaded();
                if (frames > previousFrames) {
                    reportFrames(control, firstFrame, frames - previousFrames);
                    if (firstFrame) log(output, "phase=running");
                    firstFrame = false;
                    phase = "running";
                    previousFrames = frames;
                }
            }
            status = child.exitValue();
        } catch (InterruptedException cancelled) {
            status = 143;
        } catch (IOException | RuntimeException | LinkageError failure) {
            log(output, "error phase=" + phase + " " + android.util.Log.getStackTraceString(failure));
            if (!processes.cancelled() && failure instanceof MissingBaseException)
                TlouFrontend.requestBase(((MissingBaseException) failure).title);
        } finally {
            Thread.interrupted();
            if (processes.cancelled()) status = 143;
            int result = status;
            log(output, "stopped phase=" + phase + " exit=" + result + " cancelled=" + processes.cancelled());
            exitCode = status;
            try {
                cleanup(processes::terminate);
                // Send Stopped before detaching the renderer or closing a folder provider.
                final long sessionControl = control;
                if (sessionControl != 0) cleanup(() -> disconnectControl(sessionControl, result));
                stopped.countDown();
                if (audio != null) cleanup(audio::stop);
                if (choices != null) cleanup(choices::close);
                if (presenting) cleanup(Gow3Present::stop);
                if (pair != null) cleanup(pair::close);
                if (ownsBroker) cleanup(ExternalDirectRuntimeBridge::close);
                removeSessionFiles(work);
            } finally {
                ACTIVE.set(false);
                stopped.countDown();
            }
        }
    }

    private static void cleanup(Runnable action) {
        try {
            action.run();
        } catch (RuntimeException | LinkageError failure) {
            android.util.Log.w("BachataPort", "Falha ao encerrar etapa da sessão", failure);
        }
    }

    @Override public void destroy() {
        processes.stop();
        worker.interrupt();
    }
    @Override public void destroyForcibly() { destroy(); }
    @Override public boolean isAlive() { return exitCode == null; }
    @Override public boolean waitFor(long time, TimeUnit unit) throws InterruptedException {
        return stopped.await(time, unit);
    }
    @Override public Integer getExitCode() { return exitCode; }

}
