package com.corenext.sentinel;

import java.util.regex.Pattern;

public final class CnlConfig {
    private static final Pattern TOKEN_PATTERN = Pattern.compile("^[0-9a-fA-F]{16}$");

    private CnlConfig() {
    }

    public static String readToken() {
        String raw = System.getProperty("cnl_token");
        if (raw == null || !TOKEN_PATTERN.matcher(raw).matches()) {
            return null;
        }
        return raw;
    }

    public static Integer readPort(String propertyName) {
        String raw = System.getProperty(propertyName);
        if (raw == null || raw.trim().isEmpty()) {
            return null;
        }
        try {
            int port = Integer.parseInt(raw.trim());
            return (port >= 1 && port <= 65535) ? port : null;
        } catch (NumberFormatException e) {
            return null;
        }
    }
}
