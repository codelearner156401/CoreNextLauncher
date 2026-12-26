#pragma once
#include <filesystem>
#include <functional>
#include <map>
#include <sstream>
#include <string>
#include <vector>
#include "jvm_opts.hpp"
#include "natives.hpp"
#include "platform/process.hpp"
#include "version.hpp"

namespace fs = std::filesystem;

inline std::vector<std::string> flatten_args(const json& items, const std::string& osn) {
    std::vector<std::string> out;
    for (auto& item : items) {
        if (item.is_string()) {
            out.push_back(item.get<std::string>());
        } else if (item.is_object() && (!item.contains("rules") || check_rules(item["rules"]))) {
            if (item.contains("value")) {
                if (item["value"].is_string()) out.push_back(item["value"]);
                else if (item["value"].is_array()) for (auto& x : item["value"]) out.push_back(x);
            }
        }
    }
    return out;
}

inline std::vector<std::string> build_launch_command(const json& vjson, const fs::path& mc_dir,
                                                     const std::string& vid, const json& account,
                                                     const std::string& java_path,
                                                     const std::string& max_mem,
                                                     const std::string& min_mem, bool optimize,
                                                     bool offline,
                                                     const std::vector<std::string>& extra_game_args = {},
                                                     const std::vector<std::string>& extra_jvm_args = {},
                                                     const fs::path& game_dir = {},
                                                     const std::vector<std::string>& extra_jvm_props = {}) {
    const fs::path game_root = game_dir.empty() ? mc_dir : game_dir;
    const std::string osn = os_name();
    const std::string path_sep = (osn == "windows") ? ";" : ":";
    std::vector<std::string> cp;
    for (auto& lib : vjson.value("libraries", json::array())) {
        if (lib.contains("rules") && !check_rules(lib["rules"])) continue;
        fs::path p = lib.contains("downloads") && lib["downloads"].contains("artifact")
                         ? mc_dir / "libraries" / lib["downloads"]["artifact"]["path"].get<std::string>()
                         : mc_dir / "libraries" / maven_path(lib.value("name", ""));
        if (!p.empty()) cp.push_back(fs::absolute(p).u8string());
    }
    cp.push_back(vjson.value("_client_jar", ""));
    std::string classpath;
    for (size_t i = 0; i < cp.size(); ++i) {
        if (i) classpath += path_sep;
        classpath += cp[i];
    }
    std::map<std::string, std::string> ph = {
        {"${auth_player_name}", account.value("name", "Steve")},
        {"${version_name}", vid},
        {"${game_directory}", fs::absolute(game_root).u8string()},
        {"${assets_root}", fs::absolute(mc_dir / "assets").u8string()},
        {"${assets_index_name}", vjson.value("assetIndex", json::object()).value("id", "legacy")},
        {"${auth_uuid}", account.value("uuid", "00000000-0000-0000-0000-000000000000")},
        {"${auth_access_token}", account.value("access_token", "0")},
        {"${auth_xuid}", account.value("xuid", "0")},
        {"${clientid}", account.value("clientid", "0")},
        {"${user_type}", account.value("user_type", "legacy")},
        {"${user_properties}", "{}"},
        {"${game_assets}", fs::absolute(mc_dir / "assets").u8string()},
        {"${auth_session}", "token:" + account.value("access_token", "0") + ":" + account.value("uuid", "0")},
        {"${version_type}", vjson.value("type", "release")},
        {"${natives_directory}", fs::absolute(mc_dir / "versions" / vid / "natives").u8string()},
        {"${launcher_name}", "CoreNextLauncher"},
        {"${launcher_version}", "2.1.14"},
        {"${classpath}", classpath}};
    auto replace = [&](std::string s) {
        for (auto& [key, value] : ph) {
            size_t pos = 0;
            while ((pos = s.find(key, pos)) != std::string::npos) {
                s.replace(pos, key.size(), value);
                pos += value.size();
            }
        }
        return s;
    };

    // A JDK root / bin directory is normalised here as well, so direct CLI use
    // of mc_core.exe gets the same behaviour as the Python UI.
    std::vector<std::string> cmd = {normalize_java_path(java_path)};
    if (offline) cmd.push_back("-Dminecraft.launcher.brand=CoreNextLauncher-Offline");
    // Modern manifests declare arguments.jvm, including -Djava.class.path.
    // Legacy versions (<= 1.12.2) only have minecraftArguments and need an
    // explicit -cp, otherwise the main class cannot be found.
    const bool modern_arguments = vjson.contains("arguments") && vjson["arguments"].is_object();
    if (modern_arguments) {
        for (auto& a : flatten_args(vjson["arguments"].value("jvm", json::array()), osn)) {
            cmd.push_back(replace(a));
        }
    } else {
        // Legacy manifests do not declare -Djava.library.path; without it the
        // extracted LWJGL DLLs are invisible and the game fails with
        // UnsatisfiedLinkError.
        cmd.push_back(
            "-Djava.library.path=" +
            fs::absolute(mc_dir / "versions" / vid / "natives").u8string());
        cmd.push_back("-cp");
        cmd.push_back(classpath);
    }
    for (auto& a : build_jvm_opt_args(vid, max_mem, min_mem, optimize, extra_jvm_args.empty())) {
        cmd.push_back(a);
    }
    // User supplied JVM flags (visual editor) come after the managed memory
    // bounds, replacing the default G1 flags when present.
    for (const auto& extra : extra_jvm_args) {
        cmd.push_back(extra);
    }
    // v2.0.11: CNL 守护的系统属性 (-Dcnl_port / -Dcnl_token ...) 必须在
    // mainClass 之前, 否则会被当成游戏参数传给 Minecraft。
    for (const auto& prop : extra_jvm_props) {
        cmd.push_back(prop);
    }
    cmd.push_back(vjson["mainClass"]);
    if (modern_arguments) {
        for (auto& a : flatten_args(vjson["arguments"].value("game", json::array()), osn)) {
            cmd.push_back(replace(a));
        }
    } else if (vjson.contains("minecraftArguments") &&
               vjson["minecraftArguments"].is_string()) {
        std::istringstream legacy_args(vjson["minecraftArguments"].get<std::string>());
        std::string token;
        while (legacy_args >> token) {
            cmd.push_back(replace(token));
        }
    }
    // Launcher-supplied game arguments (for example --server/--port from the
    // server monitor's one-click join) come after the version's own arguments.
    for (const auto& extra : extra_game_args) {
        cmd.push_back(extra);
    }
    return cmd;
}

using cnl_platform::spawn_and_wait;
