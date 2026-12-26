#pragma once
// Process-spawn abstraction for the CoreNextLauncher C++ core.
//
// Windows keeps the existing CreateProcessW behaviour (including the
// PROCESS_INFORMATION pointer passed to on_started for the guard/job setup).
// Linux/macOS build argv as an array and use posix_spawnp() with a working
// directory action; no shell command string is ever constructed there.

#include <filesystem>
#include <functional>
#include <string>
#include <vector>

namespace cnl_platform {

// Runs *argv* to completion in *cwd* (when non-empty) and returns:
//   - the process exit code on normal exit,
//   - 128 + signal on POSIX signal termination,
//   - -1 if the process could not be started / waited for.
// on_started is called immediately after the process exists and before the
// blocking wait.  On Windows *raw* is a PROCESS_INFORMATION*; on POSIX it is a
// pid_t* (present for future platform hooks, currently ignored by the core).
int spawn_and_wait(const std::vector<std::string>& argv,
                   const std::filesystem::path& cwd = {},
                   const std::function<void(void*)>& on_started = {});

}  // namespace cnl_platform
