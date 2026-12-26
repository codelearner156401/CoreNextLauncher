#include "memory.hpp"

#ifdef _WIN32

#include <windows.h>

namespace cnl_platform {

std::int64_t total_physical_memory_mb() {
    MEMORYSTATUSEX status{};
    status.dwLength = sizeof(status);
    if (!GlobalMemoryStatusEx(&status)) return 0;
    return static_cast<std::int64_t>(status.ullTotalPhys / (1024ULL * 1024ULL));
}

}  // namespace cnl_platform

#endif  // _WIN32
