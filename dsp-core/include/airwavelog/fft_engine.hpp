#pragma once

#include <complex>
#include <cstdint>
#include <vector>

namespace airwavelog {

struct SpectrumFrame {
    uint64_t center_freq_hz = 0;
    uint32_t sample_rate_hz = 0;
    std::vector<float> power_dbfs;  // FFT-shifted: index 0 = -fs/2, N/2 = DC, N-1 = +fs/2
};

struct MaskedBin {
    uint64_t freq_hz = 0;
    float power_db = -120.0f;
};

struct SignalHit {
    uint64_t freq_hz = 0;
    float power_db = -120.0f;
    float snr_db = 0.0f;
    uint32_t bandwidth_est_hz = 0;
};

class FftEngine {
public:
    explicit FftEngine(std::size_t fft_size = 1024);

    std::size_t fft_size() const { return fft_size_; }

    // Computes in-place iterative Cooley-Tukey Radix-2 FFT.
    void fft_inplace(std::vector<std::complex<float>>& buf) const;

    // Applies Hann window, runs FFT, shifts DC to center, returns dBFS spectrum.
    SpectrumFrame compute_spectrum(const std::vector<std::complex<float>>& samples,
                                   uint64_t center_freq_hz,
                                   uint32_t sample_rate_hz) const;

    static bool is_valid_fft_size(std::size_t n);

private:
    std::size_t fft_size_;
    std::vector<float> window_;
    std::vector<std::size_t> bit_rev_;
    std::vector<std::complex<float>> twiddles_;
};

class RfiSpurMask {
public:
    explicit RfiSpurMask(float spur_threshold_db = 8.0f);

    void reset();
    void add_calibration_frame(const SpectrumFrame& frame);
    void finalize_calibration();

    bool is_calibrated() const { return calibrated_; }
    bool is_masked(uint64_t freq_hz, uint64_t tolerance_hz = 12500) const;
    float noise_floor_db() const { return noise_floor_db_; }
    const std::vector<MaskedBin>& masked_bins() const { return masked_bins_; }
    void load_masked_bins(std::vector<MaskedBin> bins);

private:
    float spur_threshold_db_;
    bool calibrated_ = false;
    float noise_floor_db_ = -100.0f;
    uint64_t cal_center_freq_hz_ = 0;
    uint32_t cal_sample_rate_hz_ = 0;
    std::size_t frame_count_ = 0;
    std::vector<float> power_accum_;
    std::vector<MaskedBin> masked_bins_;
};

class CloseCallDetector {
public:
    explicit CloseCallDetector(float snr_threshold_db = 12.0f,
                               std::size_t merge_gap_bins = 2);

    std::vector<SignalHit> detect(const SpectrumFrame& frame,
                                  const RfiSpurMask* rfi_mask = nullptr) const;

private:
    float snr_threshold_db_;
    std::size_t merge_gap_bins_;
};

class AdcOverloadMonitor {
public:
    explicit AdcOverloadMonitor(float rail_threshold = 0.98f,
                                float alarm_fraction = 0.005f);

    void observe(const std::vector<std::complex<float>>& samples);
    void reset();

    float overload_fraction() const { return last_fraction_; }
    bool is_overloaded() const { return last_fraction_ >= alarm_fraction_; }

private:
    float rail_threshold_;
    float alarm_fraction_;
    float last_fraction_ = 0.0f;
};

}  // namespace airwavelog
