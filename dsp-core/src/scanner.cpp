#include "airwavelog/scanner.hpp"

#include <algorithm>

namespace airwavelog {

ParkWindowPlanner::ParkWindowPlanner(uint32_t sample_rate_hz, uint32_t usable_bw_hz)
    : sample_rate_hz_(sample_rate_hz), usable_bw_hz_(usable_bw_hz) {}

std::vector<ParkWindow> ParkWindowPlanner::plan(const std::vector<ScanChannel>& channels) const {
    if (channels.empty()) return {};

    std::vector<ScanChannel> sorted = channels;
    std::sort(sorted.begin(), sorted.end(),
              [](const ScanChannel& a, const ScanChannel& b) { return a.freq_hz < b.freq_hz; });

    std::vector<ParkWindow> windows;
    std::size_t idx = 0;
    while (idx < sorted.size()) {
        const uint64_t low_freq = sorted[idx].freq_hz;
        uint64_t high_freq = low_freq;
        ParkWindow win;
        win.sample_rate_hz = sample_rate_hz_;
        win.usable_bw_hz = usable_bw_hz_;

        while (idx < sorted.size() && (sorted[idx].freq_hz - low_freq) <= usable_bw_hz_) {
            high_freq = sorted[idx].freq_hz;
            if (sorted[idx].priority) {
                win.contains_priority = true;
            }
            win.channels.push_back(sorted[idx]);
            ++idx;
        }
        win.center_freq_hz = low_freq + (high_freq - low_freq) / 2;
        windows.push_back(std::move(win));
    }
    return windows;
}

std::vector<std::size_t> ParkWindowPlanner::build_schedule(
    const std::vector<ParkWindow>& windows) const {
    std::vector<std::size_t> priority_indices;
    std::vector<std::size_t> normal_indices;

    for (std::size_t i = 0; i < windows.size(); ++i) {
        if (windows[i].contains_priority) {
            priority_indices.push_back(i);
        } else {
            normal_indices.push_back(i);
        }
    }

    if (priority_indices.empty()) return normal_indices;
    if (normal_indices.empty()) return priority_indices;

    std::vector<std::size_t> schedule;
    std::size_t p_cursor = 0;
    for (std::size_t n_idx : normal_indices) {
        schedule.push_back(priority_indices[p_cursor % priority_indices.size()]);
        ++p_cursor;
        schedule.push_back(n_idx);
    }
    return schedule;
}

}  // namespace airwavelog
