#include "airwavelog/geofence.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <numbers>

namespace airwavelog {

std::string GeofenceSelector::to_string(RegionCode code) {
    switch (code) {
        case RegionCode::UK:
            return "UK";
        case RegionCode::EU:
            return "EU";
        case RegionCode::GIBRALTAR_STRAIT:
            return "GIBRALTAR_STRAIT";
        case RegionCode::NAFRICA:
            return "NAFRICA";
        default:
            return "UNKNOWN";
    }
}

GeofenceMatch GeofenceSelector::classify(double lat, double lon) {
    // Strait of Gibraltar (high density ferry / VTS / aviation corridor)
    if (lat >= 35.5 && lat <= 36.4 && lon >= -6.2 && lon <= -4.9) {
        return {RegionCode::GIBRALTAR_STRAIT, "EU", OperatingProfileHint::COASTAL,
                "Strait of Gibraltar"};
    }
    // UK & English Channel approaches
    if (lat >= 49.8 && lat <= 59.5 && lon >= -8.6 && lon <= 2.2) {
        const bool is_london = (lat >= 51.25 && lat <= 51.72 && lon >= -0.60 && lon <= 0.35);
        const bool is_channel = (lat >= 50.6 && lat <= 51.3 && lon >= 0.4 && lon <= 2.1);
        const auto hint = is_london ? OperatingProfileHint::CITY
                                    : (is_channel ? OperatingProfileHint::COASTAL
                                                  : OperatingProfileHint::HOME);
        return {RegionCode::UK, "UK", hint,
                is_london ? "Greater London" : (is_channel ? "English Channel" : "United Kingdom")};
    }
    // North Africa (Morocco, Algeria, Tunisia)
    if (lat >= 20.5 && lat <= 37.2 && lon >= -13.5 && lon <= 12.0) {
        const bool is_marrakech = (lat >= 31.45 && lat <= 31.80 && lon >= -8.20 && lon <= -7.85);
        const bool is_casa = (lat >= 33.40 && lat <= 33.75 && lon >= -7.80 && lon <= -7.40);
        const bool is_desert = lat < 31.5 && lon > -7.5;
        const auto hint = (is_marrakech || is_casa)
                              ? OperatingProfileHint::CITY
                              : (is_desert ? OperatingProfileHint::DESERT
                                           : OperatingProfileHint::DESERT);
        return {RegionCode::NAFRICA, "NAFRICA", hint,
                is_marrakech ? "Marrakech"
                             : (is_casa ? "Casablanca"
                                        : (is_desert ? "Sahara / Pre-Sahara" : "North Africa"))};
    }
    // Western & Central Europe
    if (lat >= 35.8 && lat <= 71.0 && lon >= -10.5 && lon <= 32.0) {
        return {RegionCode::EU, "EU", OperatingProfileHint::HOME, "Europe"};
    }
    return {RegionCode::UNKNOWN, "EU", OperatingProfileHint::DESERT, "International"};
}

const std::vector<float>& CtcssDetector::standard_tones_hz() {
    static const std::vector<float> kTones = {
        67.0f,  71.9f,  74.4f,  77.0f,  79.7f,  82.5f,  85.4f,  88.5f,  91.5f,  94.8f,
        97.4f,  100.0f, 103.5f, 107.2f, 110.9f, 114.8f, 118.8f, 123.0f, 127.3f, 131.8f,
        136.5f, 141.3f, 146.2f, 151.4f, 156.7f, 162.2f, 167.9f, 173.8f, 179.9f, 186.2f,
        192.8f, 203.5f, 210.7f, 218.1f, 225.7f, 233.6f, 241.8f, 250.3f};
    return kTones;
}

namespace {

float goertzel_power(const std::vector<float>& samples, float sample_rate_hz, float target_hz) {
    const double omega = 2.0 * std::numbers::pi * static_cast<double>(target_hz) /
                         static_cast<double>(sample_rate_hz);
    const double coeff = 2.0 * std::cos(omega);
    double s_prev = 0.0;
    double s_prev2 = 0.0;
    for (float x : samples) {
        const double s = static_cast<double>(x) + coeff * s_prev - s_prev2;
        s_prev2 = s_prev;
        s_prev = s;
    }
    return static_cast<float>(s_prev2 * s_prev2 + s_prev * s_prev - coeff * s_prev * s_prev2);
}

}  // namespace

CtcssResult CtcssDetector::detect(const std::vector<float>& raw_fm_audio,
                                  float sample_rate_hz,
                                  float min_snr_ratio) {
    CtcssResult res;
    if (raw_fm_audio.size() < 400 || sample_rate_hz <= 0.0f) return res;

    const auto& tones = standard_tones_hz();
    std::vector<float> powers;
    powers.reserve(tones.size());

    float best_power = 0.0f;
    float best_tone = 0.0f;
    double sum_power = 0.0;
    for (float f : tones) {
        const float p = goertzel_power(raw_fm_audio, sample_rate_hz, f);
        powers.push_back(p);
        sum_power += static_cast<double>(p);
        if (p > best_power) {
            best_power = p;
            best_tone = f;
        }
    }

    const double mean_other = (sum_power - static_cast<double>(best_power)) /
                              static_cast<double>(std::max<std::size_t>(1, tones.size() - 1));
    const float snr = mean_other > 1e-6 ? static_cast<float>(best_power / mean_other) : 0.0f;
    res.tone_hz = best_tone;
    res.snr_ratio = snr;
    res.detected = (snr >= min_snr_ratio && best_power > 1.0f);
    return res;
}

std::vector<TpmsBurst> TpmsBurstDetector::detect_bursts(const std::vector<float>& mag_envelope,
                                                        float threshold,
                                                        std::size_t min_samples,
                                                        std::size_t max_gap) {
    std::vector<TpmsBurst> bursts;
    std::size_t i = 0;
    const std::size_t n = mag_envelope.size();

    while (i < n) {
        if (mag_envelope[i] < threshold) {
            ++i;
            continue;
        }
        const std::size_t start = i;
        std::size_t end = i;
        std::size_t gap = 0;
        float peak = mag_envelope[i];
        uint32_t fp = 0x811C9DC5U;  // FNV-1a envelope fingerprint

        ++i;
        while (i < n) {
            const uint8_t bit = mag_envelope[i] >= threshold ? 1U : 0U;
            if (bit) {
                end = i;
                gap = 0;
                peak = std::max(peak, mag_envelope[i]);
            } else {
                ++gap;
                if (gap > max_gap) break;
            }
            fp ^= bit;
            fp *= 16777619U;
            ++i;
        }

        const std::size_t len = end - start + 1;
        if (len >= min_samples) {
            char hex[12];
            std::snprintf(hex, sizeof(hex), "%08X", fp);
            bursts.push_back({static_cast<uint64_t>(start), len, peak, std::string(hex)});
        }
    }
    return bursts;
}

}  // namespace airwavelog
