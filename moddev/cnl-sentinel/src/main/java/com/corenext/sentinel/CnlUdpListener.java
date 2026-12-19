package com.corenext.sentinel;

import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.net.SocketTimeoutException;
import java.nio.charset.StandardCharsets;

public final class CnlUdpListener {
    private static final Logger LOGGER = LoggerFactory.getLogger("CNL Sentinel");
    private static final int SOCKET_TIMEOUT_MILLIS = 1000;
    private static final int BUFFER_SIZE = 2048;

    private CnlUdpListener() {
    }

    public static void start(int port, String token) {
        final DatagramSocket socket;
        try {
            socket = new DatagramSocket(port, InetAddress.getByName("127.0.0.1"));
            socket.setSoTimeout(SOCKET_TIMEOUT_MILLIS);
        } catch (Exception e) {
            LOGGER.warn("[CNL Sentinel] could not bind UDP port {}: {}", port, e.toString());
            return;
        }

        Thread listener = new Thread(() -> receiveLoop(socket, token), "CNL Sentinel UDP Listener");
        listener.setDaemon(true);
        listener.start();
        LOGGER.info("[CNL Sentinel] UDP listener started on 127.0.0.1:{}", port);
    }

    private static void receiveLoop(DatagramSocket socket, String token) {
        byte[] buffer = new byte[BUFFER_SIZE];
        while (!socket.isClosed()) {
            DatagramPacket packet = new DatagramPacket(buffer, buffer.length);
            try {
                socket.receive(packet);
                String line = new String(packet.getData(), packet.getOffset(), packet.getLength(), StandardCharsets.UTF_8).trim();
                handleCommand(line, token);
            } catch (SocketTimeoutException ignored) {
            } catch (Exception e) {
                if (socket.isClosed()) {
                    return;
                }
                LOGGER.warn("[CNL Sentinel] UDP receive failed: {}", e.toString());
                try {
                    Thread.sleep(200L);
                } catch (InterruptedException interrupted) {
                    Thread.currentThread().interrupt();
                    return;
                }
            }
        }
    }

    private static void handleCommand(String line, String token) {
        try {
            JsonElement element = JsonParser.parseString(line);
            if (!element.isJsonObject()) {
                return;
            }
            JsonObject object = element.getAsJsonObject();
            JsonElement actionElement = object.get("action");
            JsonElement tokenElement = object.get("token");
            if (actionElement == null || tokenElement == null || !actionElement.isJsonPrimitive() || !tokenElement.isJsonPrimitive()) {
                return;
            }
            if ("optimize".equals(actionElement.getAsString()) && token.equals(tokenElement.getAsString())) {
                System.gc();
                LOGGER.info("[CNL Sentinel] optimize command received, gc triggered");
            }
        } catch (Exception ignored) {
        }
    }
}
