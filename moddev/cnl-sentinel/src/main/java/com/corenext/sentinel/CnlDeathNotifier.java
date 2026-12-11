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
import java.util.concurrent.atomic.AtomicBoolean;

public final class CnlDeathNotifier {
    private static final Logger LOGGER = LoggerFactory.getLogger("CNL Sentinel");
    private static final AtomicBoolean DEATH_SENT = new AtomicBoolean(false);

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
        if (!DEATH_SENT.compareAndSet(false, true)) {
            return;
        }
        String json = "{\"action\":\"death\",\"token\":\"" + token + "\"}";
        try (DatagramSocket socket = new DatagramSocket()) {
            byte[] data = json.getBytes(StandardCharsets.UTF_8);
            socket.send(new DatagramPacket(data, data.length, InetAddress.getByName("127.0.0.1"), deathPort));
            LOGGER.info("[CNL Sentinel] death detected in singleplayer hardcore, notification sent");
        } catch (Exception ignored) {
        }
    }
}
