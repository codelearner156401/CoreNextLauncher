package com.corenext.sentinel;

import net.minecraft.entity.LivingEntity;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.network.ServerPlayerEntity;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.atomic.AtomicLong;

public final class CnlDeathNotifier {
    private static final Logger LOGGER = LoggerFactory.getLogger("CNL Sentinel");
    // A hardcore world can be rolled back and re-entered in the same session,
    // so the notification must be allowed to fire again.  A short cooldown
    // keeps one death from producing duplicate packets.
    private static final long COOLDOWN_MILLIS = 5000L;
    private static final AtomicLong LAST_SENT_AT = new AtomicLong(0L);

    private CnlDeathNotifier() {
    }

    public static void onPlayerDeath(LivingEntity entity, int deathPort, String token) {
        if (!(entity instanceof ServerPlayerEntity player)) {
            return;
        }
        MinecraftServer server = player.getServer();
        if (server == null || !server.isHardcore() || server.isDedicated()) {
            return;
        }
        long now = System.currentTimeMillis();
        long previous = LAST_SENT_AT.get();
        if (now - previous < COOLDOWN_MILLIS) {
            return;
        }
        if (!LAST_SENT_AT.compareAndSet(previous, now)) {
            return;
        }
        String json = "{\"action\":\"death\",\"token\":\"" + token + "\"}";
        try (DatagramSocket socket = new DatagramSocket()) {
            byte[] data = json.getBytes(StandardCharsets.UTF_8);
            socket.send(new DatagramPacket(data, data.length, InetAddress.getByName("127.0.0.1"), deathPort));
            LOGGER.info("[CNL Sentinel] death detected in singleplayer hardcore, notification sent");
        } catch (Exception exc) {
            LOGGER.warn("[CNL Sentinel] could not send death notification: {}", exc.toString());
        }
    }
}
