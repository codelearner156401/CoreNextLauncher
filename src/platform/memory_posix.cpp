#include "memory.hpp"

#ifndef _WIN32

#include <cstddef>
#include <cstdint>
#include <unistd.h>

#if defined(__APPLE__)
#include <sys/sysctl.h>
#include <sys/types.h>
#endif

namespace cnl_platform {

std::int64_t total_physical_memory_mb() {
#if defined(__APPLE__)
    std::uint64_t bytes = 0;
    std::size_t size = sizeof(bytes);
    if (sysctlbyname("hw.memsize", &bytes, &size, nullptr, 0) != 0) return 0;
    return static_cast<std::int64_t>(bytes / (1024ULL * 1024ULL));
#else
    const long pages = sysconf(_SC_PHYS_PAGES);
    const long page_size = sysconf(_SC_PAGESIZE);
    if (pages <= 0 || page_size <= 0) return 0;
    return static_cast<std::int64_t>(
        (static_cast<std::uint64_t>(pages) * static_cast<std::uint64_t>(page_size)) /
        (1024ULL * 1024ULL));
#endif
}

}  // namespace cnl_platform

#endif  // !_WIN32
