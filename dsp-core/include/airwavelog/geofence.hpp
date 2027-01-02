#pragma once

#include <cstdint>
#include <optional>
#include <string>
#include <vector>

namespace airwavelog {

enum class RegionCode {
    UK,
    EU,
    GIBRALTAR_STRAIT,
    NAFRICA,
    UNKNOWN
};

enum class OperatingProfileHint {
    HOME,
    CITY,
    DESERT,
    COASTAL
};

struct GeofenceMatch {
    RegionCode region = RegionCode::UNKNOWN;
    std::string region_tag;        // "UK", "EU", "NAFRICA"
    OperatingProfileHint hint = OperatingProfileHint::DESERT;
    std::string area_label;
};

class GeofenceSelector {
public:
    static GeofenceMatch classify(double lat, double lon);
    static std::string to_string(RegionCode code);
};

struct CtcssResult {
    bool detected = false;
    float tone_hz = 0.0f;
    float snr_ratio = 0.0f;
};

class CtcssDetector {
public:
    // Standard 38-tone EIA CTCSS table (67.0 Hz to 250.3 Hz).
    static const std::vector<float>& standard_tones_hz();

    // Detects the strongest sub-audible CTCSS tone using Goertzel DFT filters
    // on pre-bandpass discriminator audio (typically 16 kHz NFM audio).
    static CtcssResult detect(const std::vector<float>& raw_fm_audio,
                              float sample_rate_hz = 16000.0f,
                              float min_snr_ratio = 4.0f);
};

struct TpmsBurst {
    uint64_t sample_offset = 0;
    std::size_t length_samples = 0;
    float peak_amplitude = 0.0f;
    std::string sensor_fingerprint;  // Hex hash/summary of burst envelope for proximity tracking
};

class TpmsBurstDetector {
public:
    // Detects short OOK/ASK RF bursts typical of EU/UK/North Africa 433.92 MHz TPMS sensors.
    static std::vector<TpmsBurst> detect_bursts(const std::vector<float>& mag_envelope,
                                                float threshold = 0.25f,
                                                std::size_t min_samples = 32,
                                                std::size_t max_gap = 12);
};

}  // namespace airwavelog
