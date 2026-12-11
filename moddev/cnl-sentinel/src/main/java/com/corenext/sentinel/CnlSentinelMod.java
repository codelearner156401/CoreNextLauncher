package com.corenext.sentinel;

import net.fabricmc.api.ModInitializer;
import net.fabricmc.fabric.api.entity.event.v1.ServerLivingEntityEvents;

public class CnlSentinelMod implements ModInitializer {
    public static final String MOD_ID = "cnl_sentinel";

    @Override
    public void onInitialize() {
        String token = CnlConfig.readToken();
        Integer listenPort = CnlConfig.readPort("cnl_port");
        Integer deathPort = CnlConfig.readPort("cnl_death_port");

        if (listenPort != null && token != null) {
            CnlUdpListener.start(listenPort, token);
        }
        if (deathPort != null && token != null) {
            final int port = deathPort;
            final String sharedToken = token;
            ServerLivingEntityEvents.AFTER_DEATH.register((entity, source) -> CnlDeathNotifier.onPlayerDeath(entity, port, sharedToken));
        }
    }
}
