package ro.cobrabm.fexdroid;

import java.util.concurrent.TimeUnit;

public final class PortProcessTest {
    public static void main(String[] args) throws Exception {
        for (String phase : new String[]{"preparation", "guest before first frame"}) {
            PortProcess launch = new PortProcess();
            if (phase.startsWith("guest")) {
                Process prepare = launch.start(new ProcessBuilder("/bin/true"));
                if (prepare.waitFor() != 0) throw new AssertionError("Preparation fixture failed");
            }
            Process stalled = launch.start(new ProcessBuilder("/bin/sleep", "120"));
            if (!stalled.isAlive()) throw new AssertionError(phase);
            launch.stop();
            if (!stalled.waitFor(2, TimeUnit.SECONDS)) throw new AssertionError("Did not stop " + phase);
            try {
                launch.start(new ProcessBuilder("/bin/false"));
                throw new AssertionError("Started a process after cancellation");
            } catch (InterruptedException expected) {
                if (!launch.cancelled()) throw new AssertionError("Cancellation lost");
            }
        }
        System.out.println("Cancellation released both the stalled preparer and guest, and prevented late spawn");
    }
}
