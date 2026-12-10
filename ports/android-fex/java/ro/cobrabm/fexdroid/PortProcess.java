// SPDX-License-Identifier: GPL-2.0-or-later
package ro.cobrabm.fexdroid;

import java.io.IOException;

/** Serializes process creation and cancellation across both stages of a launch. */
final class PortProcess {
    private Process current;
    private volatile boolean cancelled;

    synchronized Process start(ProcessBuilder builder) throws IOException, InterruptedException {
        checkpoint();
        if (current != null && current.isAlive()) throw new IllegalStateException("A process is already running");
        current = builder.start();
        return current;
    }

    void checkpoint() throws InterruptedException {
        if (cancelled || Thread.currentThread().isInterrupted()) throw new InterruptedException("Launch stopped");
    }

    synchronized void stop() {
        cancelled = true;
        terminate();
    }

    synchronized void terminate() {
        if (current != null && current.isAlive()) current.destroyForcibly();
    }

    boolean cancelled() { return cancelled; }
}
