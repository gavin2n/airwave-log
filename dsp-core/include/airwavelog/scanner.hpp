#pragma once

#include <cstdint>
#include <string>
#include <vector>

#include "airwavelog/demodulator.hpp"

namespace airwavelog {

struct ScanChannel {
    std::string id;
    uint64_t freq_hz = 0;
    Modulation modulation = Modulation::NFM;
    uint32_t bandwidth_hz = 12500;
    bool priority = false;
    std::string label;
};

struct ParkWindow {
    uint64_t center_freq_hz = 0;
    uint32_t sample_rate_hz = 2048000;
    uint32_t usable_bw_hz = 2000000;
    std::vector<ScanChannel> channels;
    bool contains_priority = false;
};

class ParkWindowPlanner {
public:
    explicit ParkWindowPlanner(uint32_t sample_rate_hz = 2048000,
                               uint32_t usable_bw_hz = 2000000);

    // Greedily groups channels within usable_bw_hz into minimal simultaneous park windows.
    std::vector<ParkWindow> plan(const std::vector<ScanChannel>& channels) const;

    // Returns interleaved schedule where priority windows are peeked after each non-priority stop.
    std::vector<std::size_t> build_schedule(const std::vector<ParkWindow>& windows) const;

private:
    uint32_t sample_rate_hz_;
    uint32_t usable_bw_hz_;
};

}  // namespace airwavelog
