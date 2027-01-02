#include "airwavelog/fft_engine.hpp"

#include <algorithm>
#include <cmath>
#include <numbers>
#include <stdexcept>

namespace airwavelog {

bool FftEngine::is_valid_fft_size(std::size_t n) {
    return n >= 256 && n <= 16384 && (n & (n - 1)) == 0;
}

FftEngine::FftEngine(std::size_t fft_size) : fft_size_(fft_size) {
    if (!is_valid_fft_size(fft_size_)) {
        throw std::invalid_argument("FFT size must be a power of 2 in [256, 16384]");
    }

    window_.resize(fft_size_);
    double window_sum = 0.0;
    for (std::size_t i = 0; i < fft_size_; ++i) {
        const double w = 0.5 * (1.0 - std::cos(2.0 * std::numbers::pi *
                                               static_cast<double>(i) /
                                               static_cast<double>(fft_size_ - 1)));
        window_[i] = static_cast<float>(w);
        window_sum += w;
    }
    const float norm = window_sum > 0.0 ? static_cast<float>(fft_size_ / window_sum) : 1.0f;
    for (float& w : window_) {
        w *= norm;
    }

    bit_rev_.resize(fft_size_);
    std::size_t bits = 0;
    while ((std::size_t{1} << bits) < fft_size_) {
        ++bits;
    }
    for (std::size_t i = 0; i < fft_size_; ++i) {
        std::size_t rev = 0;
        std::size_t x = i;
        for (std::size_t b = 0; b < bits; ++b) {
            rev = (rev << 1) | (x & 1U);
            x >>= 1;
        }
        bit_rev_[i] = rev;
    }

    twiddles_.resize(fft_size_ / 2);
    for (std::size_t k = 0; k < fft_size_ / 2; ++k) {
        const double angle = -2.0 * std::numbers::pi * static_cast<double>(k) /
                             static_cast<double>(fft_size_);
        twiddles_[k] = {static_cast<float>(std::cos(angle)),
                        static_cast<float>(std::sin(angle))};
    }
}

void FftEngine::fft_inplace(std::vector<std::complex<float>>& buf) const {
    const std::size_t n = fft_size_;
    if (buf.size() != n) {
        throw std::invalid_argument("FFT buffer size mismatch");
    }

    for (std::size_t i = 0; i < n; ++i) {
        const std::size_t j = bit_rev_[i];
        if (i < j) {
            std::swap(buf[i], buf[j]);
        }
    }

    for (std::size_t len = 2; len <= n; len <<= 1) {
        const std::size_t half = len >> 1;
        const std::size_t step = n / len;
        for (std::size_t start = 0; start < n; start += len) {
            for (std::size_t k = 0; k < half; ++k) {
                const std::complex<float> w = twiddles_[k * step];
                const std::complex<float> u = buf[start + k];
                const std::complex<float> v = buf[start + k + half] * w;
                buf[start + k] = u + v;
                buf[start + k + half] = u - v;
            }
        }
    }
}

SpectrumFrame FftEngine::compute_spectrum(const std::vector<std::complex<float>>& samples,
                                          uint64_t center_freq_hz,
                                          uint32_t sample_rate_hz) const {
    std::vector<std::complex<float>> buf(fft_size_, {0.0f, 0.0f});
    const std::size_t count = std::min(samples.size(), fft_size_);
    for (std::size_t i = 0; i < count; ++i) {
        buf[i] = samples[i] * window_[i];
    }

    fft_inplace(buf);

    SpectrumFrame frame;
    frame.center_freq_hz = center_freq_hz;
    frame.sample_rate_hz = sample_rate_hz;
    frame.power_dbfs.resize(fft_size_);

    const std::size_t half = fft_size_ / 2;
    const float inv_n = 1.0f / static_cast<float>(fft_size_);
    constexpr float kEps = 1e-12f;

    for (std::size_t i = 0; i < fft_size_; ++i) {
        const std::size_t shifted = (i + half) % fft_size_;
        const std::complex<float> val = buf[i] * inv_n;
        const float mag_sq = std::norm(val) + kEps;
        frame.power_dbfs[shifted] = 10.0f * std::log10(mag_sq);
    }
    return frame;
}

RfiSpurMask::RfiSpurMask(float spur_threshold_db)
    : spur_threshold_db_(spur_threshold_db) {}

void RfiSpurMask::reset() {
    calibrated_ = false;
    noise_floor_db_ = -100.0f;
    cal_center_freq_hz_ = 0;
    cal_sample_rate_hz_ = 0;
    frame_count_ = 0;
    power_accum_.clear();
    masked_bins_.clear();
}

void RfiSpurMask::add_calibration_frame(const SpectrumFrame& frame) {
    if (frame.power_dbfs.empty()) return;
    if (power_accum_.empty()) {
        cal_center_freq_hz_ = frame.center_freq_hz;
        cal_sample_rate_hz_ = frame.sample_rate_hz;
        power_accum_.assign(frame.power_dbfs.size(), 0.0f);
    }
    if (frame.power_dbfs.size() != power_accum_.size()) return;
    for (std::size_t i = 0; i < power_accum_.size(); ++i) {
        power_accum_[i] += frame.power_dbfs[i];
    }
    ++frame_count_;
}

void RfiSpurMask::finalize_calibration() {
    masked_bins_.clear();
    if (frame_count_ == 0 || power_accum_.empty()) return;

    const std::size_t n = power_accum_.size();
    std::vector<float> avg(n);
    for (std::size_t i = 0; i < n; ++i) {
        avg[i] = power_accum_[i] / static_cast<float>(frame_count_);
    }

    std::vector<float> sorted = avg;
    std::nth_element(sorted.begin(), sorted.begin() + static_cast<std::ptrdiff_t>(n / 2),
                     sorted.end());
    noise_floor_db_ = sorted[n / 2];

    const double bin_hz = static_cast<double>(cal_sample_rate_hz_) / static_cast<double>(n);
    const double start_hz = static_cast<double>(cal_center_freq_hz_) -
                            static_cast<double>(cal_sample_rate_hz_) * 0.5;
    for (std::size_t i = 0; i < n; ++i) {
        if (avg[i] >= noise_floor_db_ + spur_threshold_db_) {
            const uint64_t freq = static_cast<uint64_t>(
                std::max<long long>(0LL, std::llround(start_hz + (static_cast<double>(i) + 0.5) * bin_hz)));
            masked_bins_.push_back({freq, avg[i]});
        }
    }
    calibrated_ = true;
}

bool RfiSpurMask::is_masked(uint64_t freq_hz, uint64_t tolerance_hz) const {
    for (const auto& bin : masked_bins_) {
        const uint64_t diff = freq_hz > bin.freq_hz ? (freq_hz - bin.freq_hz)
                                                    : (bin.freq_hz - freq_hz);
        if (diff <= tolerance_hz) return true;
    }
    return false;
}

void RfiSpurMask::load_masked_bins(std::vector<MaskedBin> bins) {
    masked_bins_ = std::move(bins);
    calibrated_ = true;
}

CloseCallDetector::CloseCallDetector(float snr_threshold_db, std::size_t merge_gap_bins)
    : snr_threshold_db_(snr_threshold_db), merge_gap_bins_(merge_gap_bins) {}

std::vector<SignalHit> CloseCallDetector::detect(const SpectrumFrame& frame,
                                                 const RfiSpurMask* rfi_mask) const {
    std::vector<SignalHit> hits;
    const std::size_t n = frame.power_dbfs.size();
    if (n == 0 || frame.sample_rate_hz == 0) return hits;

    std::vector<float> sorted = frame.power_dbfs;
    std::nth_element(sorted.begin(), sorted.begin() + static_cast<std::ptrdiff_t>(n / 2),
                     sorted.end());
    const float noise_floor = sorted[n / 2];

    const double bin_hz = static_cast<double>(frame.sample_rate_hz) / static_cast<double>(n);
    const double start_hz = static_cast<double>(frame.center_freq_hz) -
                            static_cast<double>(frame.sample_rate_hz) * 0.5;
    const uint64_t tol_hz = static_cast<uint64_t>(std::max(bin_hz * 1.5, 12500.0));

    std::size_t i = 0;
    while (i < n) {
        if (frame.power_dbfs[i] < noise_floor + snr_threshold_db_) {
            ++i;
            continue;
        }
        std::size_t start_bin = i;
        std::size_t end_bin = i;
        std::size_t peak_bin = i;
        float peak_power = frame.power_dbfs[i];
        std::size_t gap = 0;

        ++i;
        while (i < n) {
            if (frame.power_dbfs[i] >= noise_floor + snr_threshold_db_) {
                end_bin = i;
                gap = 0;
                if (frame.power_dbfs[i] > peak_power) {
                    peak_power = frame.power_dbfs[i];
                    peak_bin = i;
                }
            } else {
                ++gap;
                if (gap > merge_gap_bins_) break;
            }
            ++i;
        }

        const uint64_t peak_freq = static_cast<uint64_t>(
            std::max<long long>(0LL, std::llround(start_hz + static_cast<double>(peak_bin) * bin_hz)));
        if (rfi_mask && rfi_mask->is_masked(peak_freq, tol_hz)) {
            continue;
        }

        const uint32_t bw = static_cast<uint32_t>(
            std::max(1.0, static_cast<double>(end_bin - start_bin + 1) * bin_hz));
        hits.push_back({peak_freq, peak_power, peak_power - noise_floor, bw});
    }
    return hits;
}

AdcOverloadMonitor::AdcOverloadMonitor(float rail_threshold, float alarm_fraction)
    : rail_threshold_(rail_threshold), alarm_fraction_(alarm_fraction) {}

void AdcOverloadMonitor::observe(const std::vector<std::complex<float>>& samples) {
    if (samples.empty()) {
        last_fraction_ = 0.0f;
        return;
    }
    std::size_t clipped = 0;
    for (const auto& s : samples) {
        if (std::fabs(s.real()) >= rail_threshold_ || std::fabs(s.imag()) >= rail_threshold_) {
            ++clipped;
        }
    }
    last_fraction_ = static_cast<float>(clipped) / static_cast<float>(samples.size());
}

void AdcOverloadMonitor::reset() { last_fraction_ = 0.0f; }

}  // namespace airwavelog
