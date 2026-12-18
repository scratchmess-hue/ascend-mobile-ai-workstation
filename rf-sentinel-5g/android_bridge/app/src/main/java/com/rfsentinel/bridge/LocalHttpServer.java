package com.rfsentinel.bridge;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * Lightweight loopback-only (127.0.0.1:8799) HTTP JSON server exposing real hardware telemetry
 * to local VSCodroid Python processes and the RF Sentinel web console.
 */
public class LocalHttpServer {
    public static final int PORT = 8799;
    private final TelemetryCollector collector;
    private final ExecutorService pool = Executors.newCachedThreadPool();
    private volatile boolean running = false;
    private ServerSocket serverSocket = null;
    private Thread acceptThread = null;

    public LocalHttpServer(TelemetryCollector collector) {
        this.collector = collector;
    }

    public synchronized void start() throws Exception {
        if (running) return;
        serverSocket = new ServerSocket(PORT, 32, InetAddress.getByName("127.0.0.1"));
        running = true;
        acceptThread = new Thread(() -> {
            while (running && serverSocket != null && !serverSocket.isClosed()) {
                try {
                    Socket sock = serverSocket.accept();
                    pool.submit(() -> handleClient(sock));
                } catch (Throwable ignored) {
                    if (!running) break;
                }
            }
        }, "rf-bridge-http");
        acceptThread.setDaemon(true);
        acceptThread.start();
    }

    public synchronized void stop() {
        running = false;
        if (serverSocket != null) {
            try { serverSocket.close(); } catch (Throwable ignored) {}
            serverSocket = null;
        }
    }

    public boolean isRunning() {
        return running && serverSocket != null && !serverSocket.isClosed();
    }

    private void handleClient(Socket sock) {
        try (Socket s = sock) {
            s.setSoTimeout(3000);
            BufferedReader reader = new BufferedReader(new InputStreamReader(s.getInputStream(), StandardCharsets.UTF_8));
            String reqLine = reader.readLine();
            if (reqLine == null || reqLine.isEmpty()) return;
            String[] parts = reqLine.split(" ");
            String method = parts.length > 0 ? parts[0] : "GET";
            String rawPath = parts.length > 1 ? parts[1] : "/";
            String path = rawPath;
            String query = "";
            int qIdx = rawPath.indexOf('?');
            if (qIdx >= 0) {
                path = rawPath.substring(0, qIdx);
                query = rawPath.substring(qIdx + 1);
            }
            // Drain headers safely
            String line;
            int headerCount = 0;
            while ((line = reader.readLine()) != null && !line.isEmpty() && headerCount++ < 64) {}

            if ("OPTIONS".equalsIgnoreCase(method)) {
                writeResponse(s.getOutputStream(), 204, "text/plain", "");
                return;
            }

            if ("/health".equals(path)) {
                writeResponse(s.getOutputStream(), 200, "application/json",
                        "{\"ok\":true,\"service\":\"rf-sentinel-bridge\",\"version\":\"1.0.0\",\"port\":" + PORT + "}");
            } else if ("/telemetry".equals(path) || "/cellinfo".equals(path) || "/".equals(path)) {
                String json = collector.getLatestSnapshotJson();
                writeResponse(s.getOutputStream(), 200, "application/json", json);
            } else if ("/refresh".equals(path)) {
                String json = collector.refreshNow();
                writeResponse(s.getOutputStream(), 200, "application/json", json);
            } else if ("/history".equals(path)) {
                int limit = parseQueryInt(query, "limit", 120);
                String json = collector.getHistoryJson(limit);
                writeResponse(s.getOutputStream(), 200, "application/json", json);
            } else {
                writeResponse(s.getOutputStream(), 404, "application/json", "{\"ok\":false,\"error\":\"not_found\"}");
            }
        } catch (Throwable ignored) {}
    }

    private static int parseQueryInt(String query, String key, int defVal) {
        if (query == null || query.isEmpty()) return defVal;
        for (String kv : query.split("&")) {
            int eq = kv.indexOf('=');
            if (eq > 0 && kv.substring(0, eq).equals(key)) {
                try { return Integer.parseInt(kv.substring(eq + 1)); } catch (Throwable ignored) {}
            }
        }
        return defVal;
    }

    private static void writeResponse(OutputStream out, int code, String ctype, String body) throws Exception {
        byte[] payload = body.getBytes(StandardCharsets.UTF_8);
        String reason = code == 200 ? "OK" : (code == 204 ? "No Content" : "Not Found");
        String hdr = "HTTP/1.1 " + code + " " + reason + "\r\n"
                + "Content-Type: " + ctype + "; charset=utf-8\r\n"
                + "Content-Length: " + payload.length + "\r\n"
                + "Access-Control-Allow-Origin: http://127.0.0.1:8798\r\n"
                + "Access-Control-Allow-Methods: GET, POST, OPTIONS\r\n"
                + "Cache-Control: no-store\r\n"
                + "Connection: close\r\n\r\n";
        out.write(hdr.getBytes(StandardCharsets.US_ASCII));
        if (payload.length > 0) out.write(payload);
        out.flush();
    }
}
