#pragma once
#include <cstdint>

namespace cnl_platform {

// Installed physical memory in MiB, or 0 when the platform probe fails.
// Windows: GlobalMemoryStatusEx; Linux: sysconf; macOS: sysctlbyname.
std::int64_t total_physical_memory_mb();

}  // namespace cnl_platform
