#include "airwavelog/demodulator.hpp"

#include <algorithm>
#include <cmath>
#include <numbers>

#include "airwavelog/fft_engine.hpp"

namespace airwavelog {

void BiquadFilter::configure_lowpass(float sample_rate, float cutoff_hz, float q) {
    const float w0 = 2.0f * static_cast<float>(std::numbers::pi) * cutoff_hz / sample_rate;
    const float cos_w0 = std::cos(w0);
    const float sin_w0 = std::sin(w0);
    const float alpha = sin_w0 / (2.0f * q);
    const float a0 = 1.0f + alpha;
    b0_ = ((1.0f - cos_w0) * 0.5f) / a0;
    b1_ = (1.0f - cos_w0) / a0;
    b2_ = b0_;
    a1_ = (-2.0f * cos_w0) / a0;
    a2_ = (1.0f - alpha) / a0;
    reset();
}

void BiquadFilter::configure_highpass(float sample_rate, float cutoff_hz, float q) {
    const float w0 = 2.0f * static_cast<float>(std::numbers::pi) * cutoff_hz / sample_rate;
    const float cos_w0 = std::cos(w0);
    const float sin_w0 = std::sin(w0);
    const float alpha = sin_w0 / (2.0f * q);
    const float a0 = 1.0f + alpha;
    b0_ = ((1.0f + cos_w0) * 0.5f) / a0;
    b1_ = -(1.0f + cos_w0) / a0;
    b2_ = b0_;
    a1_ = (-2.0f * cos_w0) / a0;
    a2_ = (1.0f - alpha) / a0;
    reset();
}

void BiquadFilter::reset() {
    z1_ = 0.0f;
    z2_ = 0.0f;
}

float BiquadFilter::process(float x) {
    const float y = b0_ * x + z1_;
    z1_ = b1_ * x - a1_ * y + z2_;
    z2_ = b2_ * x - a2_ * y;
    return y;
}

BandpassFilter300_3000::BandpassFilter300_3000(float sample_rate) {
    hp_.configure_highpass(sample_rate, 300.0f, 0.7071f);
    lp_.configure_lowpass(sample_rate, 3000.0f, 0.7071f);
}

void BandpassFilter300_3000::reset() {
    hp_.reset();
    lp_.reset();
}

float BandpassFilter300_3000::process(float x) { return lp_.process(hp_.process(x)); }

void BandpassFilter300_3000::process_buffer(std::vector<float>& audio) {
    for (float& s : audio) {
        s = process(s);
    }
}

PreRollAudioBuffer::PreRollAudioBuffer(std::size_t capacity_samples)
    : buffer_(std::max<std::size_t>(1, capacity_samples), 0.0f) {}

void PreRollAudioBuffer::reset() {
    std::fill(buffer_.begin(), buffer_.end(), 0.0f);
    write_pos_ = 0;
    count_ = 0;
}

void PreRollAudioBuffer::push_sample(float sample) {
    buffer_[write_pos_] = sample;
    write_pos_ = (write_pos_ + 1) % buffer_.size();
    if (count_ < buffer_.size()) {
        ++count_;
    }
}

void PreRollAudioBuffer::push(const std::vector<float>& samples) {
    for (float s : samples) {
        push_sample(s);
    }
}

std::vector<float> PreRollAudioBuffer::drain_preroll() {
    std::vector<float> out(count_);
    if (count_ == 0) return out;
    const std::size_t start = (write_pos_ + buffer_.size() - count_) % buffer_.size();
    for (std::size_t i = 0; i < count_; ++i) {
        out[i] = buffer_[(start + i) % buffer_.size()];
    }
    reset();
    return out;
}

DigitalBuzzResult DigitalBuzzClassifier::classify(const std::vector<float>& audio_16k) const {
    DigitalBuzzResult res;
    if (audio_16k.size() < 256) return res;

    // Zero-crossing rate.
    std::size_t zc = 0;
    for (std::size_t i = 1; i < audio_16k.size(); ++i) {
        if ((audio_16k[i - 1] < 0.0f && audio_16k[i] >= 0.0f) ||
            (audio_16k[i - 1] >= 0.0f && audio_16k[i] < 0.0f)) {
            ++zc;
        }
    }
    res.zero_crossing_rate = static_cast<float>(zc) / static_cast<float>(audio_16k.size());

    // Envelope coefficient of variation (digital buzz has very steady amplitude; speech modulates).
    constexpr std::size_t kWin = 64;
    std::vector<float> env;
    env.reserve(audio_16k.size() / kWin);
    double sum_env = 0.0;
    for (std::size_t i = 0; i + kWin <= audio_16k.size(); i += kWin) {
        double sq = 0.0;
        for (std::size_t j = 0; j < kWin; ++j) {
            sq += static_cast<double>(audio_16k[i + j]) * audio_16k[i + j];
        }
        const float rms = static_cast<float>(std::sqrt(sq / static_cast<double>(kWin)));
        env.push_back(rms);
        sum_env += rms;
    }
    const double mean_env = env.empty() ? 0.0 : sum_env / static_cast<double>(env.size());
    double var_env = 0.0;
    for (float e : env) {
        const double d = e - mean_env;
        var_env += d * d;
    }
    const double std_env = env.empty() ? 0.0 : std::sqrt(var_env / static_cast<double>(env.size()));
    res.envelope_cv = mean_env > 1e-6 ? static_cast<float>(std_env / mean_env) : 0.0f;

    // Spectral flatness using 256-pt FFT on first 256 samples.
    FftEngine fft(256);
    std::vector<std::complex<float>> spec(256);
    for (std::size_t i = 0; i < 256; ++i) {
        spec[i] = {audio_16k[i], 0.0f};
    }
    fft.fft_inplace(spec);
    double log_sum = 0.0;
    double lin_sum = 0.0;
    constexpr std::size_t kBins = 128;
    for (std::size_t k = 1; k < kBins; ++k) {
        const double p = std::max(1e-12, static_cast<double>(std::norm(spec[k])));
        log_sum += std::log(p);
        lin_sum += p;
    }
    const double geom = std::exp(log_sum / static_cast<double>(kBins - 1));
    const double arith = lin_sum / static_cast<double>(kBins - 1);
    res.spectral_flatness = arith > 1e-12 ? static_cast<float>(geom / arith) : 0.0f;

    // Digital/encrypted bursts (TETRA/DMR/P25/POCSAG) tend to be spectrally flat, high ZCR, low CV.
    res.is_digital_buzz = (res.spectral_flatness > 0.45f && res.envelope_cv < 0.25f) ||
                          (res.zero_crossing_rate > 0.35f && res.envelope_cv < 0.18f);
    return res;
}

VfoChannel::VfoChannel(uint64_t target_freq_hz,
                       Modulation mod,
                       uint32_t channel_bw_hz,
                       uint32_t audio_rate_hz)
    : target_freq_hz_(target_freq_hz),
      mod_(mod),
      channel_bw_hz_(channel_bw_hz),
      audio_rate_hz_(audio_rate_hz) {}

void VfoChannel::reset() {
    nco_phase_ = 0.0;
    prev_demod_ = {1.0f, 0.0f};
    dc_prev_x_ = 0.0f;
    dc_prev_y_ = 0.0f;
    deemph_state_ = 0.0f;
    agc_gain_ = 1.0f;
    last_rssi_db_ = -120.0f;
    accum_ = {0.0, 0.0};
    accum_count_ = 0;
}

std::vector<float> VfoChannel::process(const std::vector<std::complex<float>>& iq,
                                       uint64_t center_freq_hz,
                                       uint32_t iq_sample_rate_hz) {
    std::vector<float> audio;
    if (iq.empty() || iq_sample_rate_hz == 0 || audio_rate_hz_ == 0) return audio;

    // Decimate to an intermediate channel rate or directly to audio_rate_hz_.
    const uint32_t decim = std::max(1u, iq_sample_rate_hz / audio_rate_hz_);
    audio.reserve(iq.size() / decim + 2);

    const double freq_offset_hz =
        static_cast<double>(static_cast<int64_t>(target_freq_hz_) -
                            static_cast<int64_t>(center_freq_hz));
    const double phase_inc = -2.0 * std::numbers::pi * freq_offset_hz /
                             static_cast<double>(iq_sample_rate_hz);

    // Effective intermediate sample rate after boxcar decimation.
    const float out_rate = static_cast<float>(iq_sample_rate_hz) / static_cast<float>(decim);
    // De-emphasis ~75us for NFM/WFM.
    const float deemph_alpha =
        std::clamp(1.0f / (1.0f + out_rate * 75e-6f), 0.05f, 0.95f);

    double power_sum = 0.0;
    std::size_t decimated_samples = 0;

    for (const auto& s : iq) {
        const float c = static_cast<float>(std::cos(nco_phase_));
        const float sn = static_cast<float>(std::sin(nco_phase_));
        nco_phase_ += phase_inc;
        if (nco_phase_ > std::numbers::pi) nco_phase_ -= 2.0 * std::numbers::pi;
        if (nco_phase_ < -std::numbers::pi) nco_phase_ += 2.0 * std::numbers::pi;

        const std::complex<float> mixed{s.real() * c - s.imag() * sn,
                                        s.real() * sn + s.imag() * c};
        accum_ += std::complex<double>{mixed.real(), mixed.imag()};
        ++accum_count_;

        if (accum_count_ < decim) continue;

        const std::complex<float> dec{
            static_cast<float>(accum_.real() / static_cast<double>(accum_count_)),
            static_cast<float>(accum_.imag() / static_cast<double>(accum_count_))};
        accum_ = {0.0, 0.0};
        accum_count_ = 0;

        power_sum += static_cast<double>(std::norm(dec));
        ++decimated_samples;

        float out_sample = 0.0f;
        if (mod_ == Modulation::AM) {
            const float env = std::abs(dec);
            // High-pass DC blocker to remove carrier offset.
            const float hp = env - dc_prev_x_ + 0.995f * dc_prev_y_;
            dc_prev_x_ = env;
            dc_prev_y_ = hp;
            out_sample = hp;
        } else {
            // Polar quadrature discriminator for NFM / WFM.
            const std::complex<float> prod = dec * std::conj(prev_demod_);
            prev_demod_ = dec;
            const float phase_diff = std::atan2(prod.imag(), prod.real());
            const float max_dev_hz = mod_ == Modulation::WFM ? 75000.0f
                                                           : std::max(2500.0f, channel_bw_hz_ * 0.4f);
            const float gain = out_rate / (2.0f * static_cast<float>(std::numbers::pi) * max_dev_hz);
            const float raw_fm = phase_diff * gain;
            deemph_state_ = deemph_state_ + deemph_alpha * (raw_fm - deemph_state_);
            out_sample = deemph_state_;
        }

        // Gentle AGC clamped to avoid blasting static.
        const float abs_s = std::fabs(out_sample);
        if (abs_s * agc_gain_ > 0.8f) {
            agc_gain_ *= 0.98f;
        } else if (abs_s > 0.002f && abs_s * agc_gain_ < 0.25f) {
            agc_gain_ = std::min(agc_gain_ * 1.001f, 8.0f);
        }
        audio.push_back(std::clamp(out_sample * agc_gain_, -1.0f, 1.0f));
    }

    if (decimated_samples > 0) {
        const double mean_p = std::max(1e-12, power_sum / static_cast<double>(decimated_samples));
        last_rssi_db_ = static_cast<float>(10.0 * std::log10(mean_p));
    }

    return audio;
}

}  // namespace airwavelog
