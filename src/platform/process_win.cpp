#include "process.hpp"

#ifdef _WIN32

#include <windows.h>

#include <vector>

namespace cnl_platform {
namespace {

std::wstring utf8_to_wide(const std::string& text) {
    if (text.empty()) return std::wstring();
    UINT code_page = CP_UTF8;
    DWORD flags = MB_ERR_INVALID_CHARS;
    int size = MultiByteToWideChar(code_page, flags, text.data(),
                                   static_cast<int>(text.size()), nullptr, 0);
    if (size <= 0) {
        code_page = CP_ACP;
        flags = 0;
        size = MultiByteToWideChar(code_page, flags, text.data(),
                                   static_cast<int>(text.size()), nullptr, 0);
    }
    if (size <= 0) return std::wstring();
    std::wstring out(static_cast<size_t>(size), L'\0');
    MultiByteToWideChar(code_page, flags, text.data(),
                        static_cast<int>(text.size()), out.data(), size);
    return out;
}

// Quote every argument explicitly. Windows paths must always be quoted so
// spaces in "Program Files" / JDK roots and user directories are preserved.
std::string quote_windows_arg(const std::string& arg) {
    std::string out;
    out.reserve(arg.size() + 2);
    out.push_back('"');
    size_t backslashes = 0;
    for (char ch : arg) {
        if (ch == '\\') {
            ++backslashes;
            continue;
        }
        if (ch == '"') {
            out.append(backslashes * 2 + 1, '\\');
            out.push_back('"');
            backslashes = 0;
            continue;
        }
        out.append(backslashes, '\\');
        backslashes = 0;
        out.push_back(ch);
    }
    out.append(backslashes * 2, '\\');
    out.push_back('"');
    return out;
}

}  // namespace

int spawn_and_wait(const std::vector<std::string>& argv,
                   const std::filesystem::path& cwd,
                   const std::function<void(void*)>& on_started) {
    if (argv.empty()) return -1;
    std::string cmdline;
    for (const auto& arg : argv) {
        if (!cmdline.empty()) cmdline.push_back(' ');
        cmdline += quote_windows_arg(arg);
    }
    STARTUPINFOW si{};
    si.cb = sizeof(si);
    PROCESS_INFORMATION pi{};
    std::wstring wide_cmd = utf8_to_wide(cmdline);
    std::vector<wchar_t> buffer(wide_cmd.begin(), wide_cmd.end());
    buffer.push_back(L'\0');
    std::wstring wide_cwd;
    if (!cwd.empty()) {
        std::error_code ec;
        const std::filesystem::path absolute = std::filesystem::absolute(cwd, ec);
        wide_cwd = (ec ? cwd : absolute).wstring();
    }
    if (!CreateProcessW(nullptr, buffer.data(), nullptr, nullptr, TRUE, 0, nullptr,
                        wide_cwd.empty() ? nullptr : wide_cwd.c_str(), &si, &pi)) {
        return -1;
    }
    if (on_started) {
        try {
            on_started(&pi);
        } catch (...) {
            // Guard setup must never kill the game.
        }
    }
    WaitForSingleObject(pi.hProcess, INFINITE);
    DWORD code = 0;
    GetExitCodeProcess(pi.hProcess, &code);
    CloseHandle(pi.hProcess);
    CloseHandle(pi.hThread);
    return static_cast<int>(code);
}

}  // namespace cnl_platform

#endif  // _WIN32
