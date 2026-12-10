#!/usr/bin/env python3
"""Stage Java bindings from the port and connect the Bachata Surface launcher."""

import argparse
from pathlib import Path
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
PACKAGE = Path("ro/cobrabm/fexdroid")
PROCESS = Path("com/bachatas4/android/runtime/process")
BRIDGE = Path("smali_classes8") / PROCESS / "BionicLaunchBridge.smali"
LAUNCH_DESCRIPTOR = (
    "(Landroid/content/Context;Lcom/bachatas4/android/runtime/process/RuntimeProcessRequest;"
    "Landroid/view/Surface;)Lcom/bachatas4/android/runtime/process/RuntimeProcessHandle;"
)
OLD_LAUNCH = (
    "    new-instance v1, Lcom/bachatas4/android/runtime/process/BionicLaunchBridge$launch$1;\n"
)
NEW_LAUNCH = (
    "    invoke-static {p0, p1, v0}, Lro/cobrabm/fexdroid/TlouPortSession;->launch"
    f"{LAUNCH_DESCRIPTOR}\n\n"
    "    move-result-object v0\n\n"
    "    return-object v0\n"
)
SURFACE_METHOD = """
    public static synchronized String startForPort(Surface surface, String socket) {
        String result = nativeStart(socket);
        if ("present running".equals(result)) {
            nativeSetFullscreen(false);
            nativeSetSurface(surface);
            used = true;
        }
        return result;
    }
"""
ABI_STUBS = {
    "RuntimeProcessHandle": """public interface RuntimeProcessHandle {
        void destroy();
        void destroyForcibly();
        Integer getExitCode();
        boolean isAlive();
        boolean waitFor(long time, java.util.concurrent.TimeUnit unit) throws InterruptedException;
    }""",
    "RuntimeProcessRequest": """public abstract class RuntimeProcessRequest {
        public abstract java.util.List<String> getArguments();
        public abstract java.util.Map<String, String> getEnvironment();
        public abstract java.nio.file.Path getOutputPath();
        public abstract java.nio.file.Path getOverrideRoot();
        public abstract java.nio.file.Path getStorageRoot();
        public abstract java.nio.file.Path getRuntimeRoot();
        public abstract String getSocketPath();
        public abstract String getPatchSessionPath();
        public abstract SafRuntimeMount getSafMount();
    }""",
    "SafRuntimeMount": """public abstract class SafRuntimeMount {
        public abstract String getSocketName();
        public abstract String getToken();
    }""",
}

CONTENT_ABI_STUBS = {
    "data/AndroidGameDocumentTree": """public class AndroidGameDocumentTree {
        public AndroidGameDocumentTree(android.content.ContentResolver resolver, String source) {}
        public native java.io.InputStream open(String path) throws java.io.IOException;
    }""",
    "data/ParamSfoReader": """public class ParamSfoReader {
        public static ParamSfoReader INSTANCE;
        public native ParamSfoMetadata parse(byte[] bytes);
    }""",
    "data/ParamSfoMetadata": """public class ParamSfoMetadata {
        public native String getTitleId();
    }""",
    "service/SafGameBroker": """public class SafGameBroker {
        public SafGameBroker(android.content.ContentResolver resolver) {}
        public native SafBrokerSession start(String source);
    }""",
    "service/SafBrokerSession": """public class SafBrokerSession {
        public native String getSocketName();
        public native String getToken();
        public native void close();
    }""",
}


def patch_launch(body: str) -> str:
    if body.count(OLD_LAUNCH) != 1:
        raise ValueError("Bachata 0.2.7 Bionic launch ABI changed")
    start = body.index(OLD_LAUNCH)
    end = body.index(".end method", start)
    if "Native Bionic launch failed" not in body[start:end] and "T2G native Bionic launch failed" not in body[start:end]:
        raise ValueError("Bachata Bionic launch body differs from the pinned release")
    return body[:start] + NEW_LAUNCH + body[end:]


def build_java(port: Path, android_jar: Path, d8: Path, output: Path) -> None:
    original = port / "android-launcher/app/src/main/java" / PACKAGE
    with tempfile.TemporaryDirectory(prefix="bachata-port-java-") as temp:
        work = Path(temp)
        api = work / "api" / PROCESS
        api.mkdir(parents=True)
        for name, stub in ABI_STUBS.items():
            (api / (name + ".java")).write_text(
                "package com.bachatas4.android.runtime.process;\n" + stub + "\n", encoding="utf-8"
            )
        bridge = api.parent.parent / "bridge" / "ExternalDirectRuntimeBridge.java"
        bridge.parent.mkdir()
        bridge.write_text("""package com.bachatas4.android.bridge;
public final class ExternalDirectRuntimeBridge {
    public static native java.util.List<String> nativeArguments(
            java.util.List<String> args, java.io.File root);
    public static native void close();
}
""", encoding="utf-8")
        for name, stub in CONTENT_ABI_STUBS.items():
            path = api.parent.parent / (name + ".java")
            path.parent.mkdir(parents=True, exist_ok=True)
            package = name.rsplit("/", 1)[0].replace("/", ".")
            path.write_text(f"package com.bachatas4.android.{package};\n{stub}\n", encoding="utf-8")
        api_classes = work / "api-classes"
        subprocess.run(["javac", "--release", "11", "-classpath", str(android_jar),
                        "-d", str(api_classes), *map(str, (work / "api").rglob("*.java"))], check=True)
        presenter = (original / "Gow3Present.java").read_text(encoding="utf-8")
        marker = "    private static SurfaceHolder.Callback callback;"
        if presenter.count(marker) != 1:
            raise ValueError("TLOU AHardwareBuffer presenter source drift")
        adapted = work / "Gow3Present.java"
        adapted.write_text(presenter.replace(marker, SURFACE_METHOD + "\n" + marker), encoding="utf-8")
        dialogs = (original / "GameChoiceBridge.java").read_text(encoding="utf-8")
        for old, new in (
            ("private final File request,response;", "private final File request,response,saveRoot;"),
            ('this.response=new File(state,"choice.reply");',
             'this.response=new File(state,"choice.reply");this.saveRoot=new File(state,"user/savedata");'),
            ('new File(activity.getFilesDir(),"tlou/user/savedata").getCanonicalPath()', 'saveRoot.getCanonicalPath()'),
            ('RunLog.failure(activity,"Resposta do seletor de saves",e);',
             'android.util.Log.e("BachataPort","Resposta do seletor de saves",e);'),
            ('private final Activity activity;', 'private volatile Activity activity;'),
            ('if(closed || activity.isFinishing() || activity.isDestroyed())return;',
             'Activity currentHost=TlouFrontend.activity();\n'
             '            if(closed || currentHost==null)return;\n'
             '            if(currentHost!=activity){if(dialog!=null)dialog.dismiss();'
             'dialog=null;activity=currentHost;}'),
        ):
            if dialogs.count(old) != 1:
                raise ValueError("TLOU save dialog source drift")
            dialogs = dialogs.replace(old, new)
        dialog_bridge = work / "GameChoiceBridge.java"
        dialog_bridge.write_text(dialogs, encoding="utf-8")
        language = (original / "TlouLanguage.java").read_text(encoding="utf-8")
        language_asset = 'open("ui-translations.tsv")'
        if language.count(language_asset) != 1:
            raise ValueError("TLOU language assets source drift")
        adapted_language = work / "TlouLanguage.java"
        adapted_language.write_text(language.replace(language_asset, 'open("port-fex/ui-translations.tsv")'),
                                    encoding="utf-8")
        classes = work / "classes"
        port_classes = ("AudioBridge", "TlouApp0Assets", "PortSettings", "TlouDevicePolicy",
                        "BuiltinDrivers", "DriverArchive",
                        "GameChoiceProtocol", "SaveChoicePanel", "TlouDialogs")
        subprocess.run(["javac", "--release", "11", "-classpath", f"{android_jar}:{api_classes}",
                        "-d", str(classes), str(adapted), str(dialog_bridge), str(adapted_language),
                        *(str(original / f"{name}.java") for name in port_classes),
                        *map(str, sorted((HERE / "java" / PACKAGE).glob("*.java")))], check=True)
        jar = work / "bachata-port.jar"
        subprocess.run(["jar", "cf", str(jar), "-C", str(classes), "."], check=True)
        output.mkdir(parents=True, exist_ok=True)
        subprocess.run([str(d8), "--min-api", "31", "--lib", str(android_jar),
                        "--classpath", str(api_classes), "--output", str(output), str(jar)], check=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    patch = sub.add_parser("patch")
    patch.add_argument("decoded", type=Path)
    build = sub.add_parser("compile")
    build.add_argument("--port", type=Path, required=True)
    build.add_argument("--android-jar", type=Path, required=True)
    build.add_argument("--d8", type=Path, required=True)
    build.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.action == "patch":
        bridge = args.decoded / BRIDGE
        bridge.write_text(patch_launch(bridge.read_text(encoding="utf-8")), encoding="utf-8")
    else:
        build_java(args.port, args.android_jar, args.d8, args.out)


if __name__ == "__main__":
    main()
