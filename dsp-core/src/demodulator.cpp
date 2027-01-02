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

namespace {

std::vector<float> make_hamming_sinc_lowpass(std::size_t num_taps, float sample_rate_hz, float cutoff_hz) {
    std::vector<float> taps(num_taps, 0.0f);
    if (num_taps == 0 || sample_rate_hz <= 0.0f) return taps;
    const float fc = std::clamp(cutoff_hz / sample_rate_hz, 0.005f, 0.48f);
    const float mid = static_cast<float>(num_taps - 1) * 0.5f;
    const float pi = static_cast<float>(std::numbers::pi);
    double sum = 0.0;
    for (std::size_t n = 0; n < num_taps; ++n) {
        const float k = static_cast<float>(n) - mid;
        const float sinc = (std::fabs(k) < 1e-6f)
                               ? (2.0f * fc)
                               : (std::sin(2.0f * pi * fc * k) / (pi * k));
        const float win = (num_taps > 1)
                              ? (0.54f - 0.46f * std::cos(2.0f * pi * static_cast<float>(n) /
                                                          static_cast<float>(num_taps - 1)))
                              : 1.0f;
        const float v = sinc * win;
        taps[n] = v;
        sum += static_cast<double>(v);
    }
    if (std::fabs(sum) > 1e-12) {
        const float inv = static_cast<float>(1.0 / sum);
        for (float& t : taps) t *= inv;
    }
    return taps;
}

uint32_t choose_stage2_decim(uint32_t total_decim, uint32_t audio_rate_hz, uint32_t target_if_hz) {
    if (total_decim <= 1 || audio_rate_hz == 0) return 1;
    // Pick smallest divisor d2 of total_decim such that audio_rate_hz * d2 >= target_if_hz.
    uint32_t best = total_decim;
    for (uint32_t d = 1; d <= total_decim; ++d) {
        if ((total_decim % d) != 0) continue;
        if (static_cast<uint64_t>(audio_rate_hz) * d >= target_if_hz) {
            best = d;
            break;
        }
    }
    return best;
}

std::complex<float> eval_complex_fir(const std::vector<float>& taps,
                                     const std::vector<std::complex<float>>& delay,
                                     std::size_t pos) {
    const std::size_t n = taps.size();
    float re = 0.0f;
    float im = 0.0f;
    std::size_t idx = pos;
    for (std::size_t k = 0; k < n; ++k) {
        const auto& s = delay[idx];
        const float h = taps[k];
        re += s.real() * h;
        im += s.imag() * h;
        idx = (idx == 0) ? (n - 1) : (idx - 1);
    }
    return {re, im};
}

float eval_real_fir(const std::vector<float>& taps,
                    const std::vector<float>& delay,
                    std::size_t pos) {
    const std::size_t n = taps.size();
    float acc = 0.0f;
    std::size_t idx = pos;
    for (std::size_t k = 0; k < n; ++k) {
        acc += delay[idx] * taps[k];
        idx = (idx == 0) ? (n - 1) : (idx - 1);
    }
    return acc;
}

}  // namespace

VfoChannel::VfoChannel(uint64_t target_freq_hz,
                       Modulation mod,
                       uint32_t channel_bw_hz,
                       uint32_t audio_rate_hz)
    : target_freq_hz_(target_freq_hz),
      mod_(mod),
      channel_bw_hz_(channel_bw_hz),
      audio_rate_hz_(audio_rate_hz) {}

void VfoChannel::configure_filters(uint32_t iq_sample_rate_hz) {
    constexpr std::size_t kTaps = 31;
    const uint32_t total_decim = std::max(1u, iq_sample_rate_hz / audio_rate_hz_);
    const uint32_t target_if_hz = (mod_ == Modulation::WFM)
                                      ? 192000u
                                      : std::min(iq_sample_rate_hz,
                                                 std::max(48000u, channel_bw_hz_ * 2u));
    stage2_decim_ = choose_stage2_decim(total_decim, audio_rate_hz_, target_if_hz);
    stage1_decim_ = std::max(1u, total_decim / stage2_decim_);
    if_rate_hz_ = static_cast<float>(iq_sample_rate_hz) / static_cast<float>(stage1_decim_);
    out_rate_hz_ = if_rate_hz_ / static_cast<float>(stage2_decim_);

    const float iq_cutoff = (mod_ == Modulation::WFM)
                                ? std::min(0.45f * if_rate_hz_, 95000.0f)
                                : std::min(0.45f * out_rate_hz_,
                                           std::max(static_cast<float>(channel_bw_hz_) * 0.55f, 4000.0f));
    iq_fir_taps_ = make_hamming_sinc_lowpass(kTaps, if_rate_hz_, iq_cutoff);
    iq_fir_delay_.assign(kTaps, {0.0f, 0.0f});
    iq_fir_pos_ = 0;

    if (mod_ == Modulation::WFM) {
        const float audio_cutoff = std::min(0.45f * static_cast<float>(audio_rate_hz_), 7200.0f);
        audio_fir_taps_ = make_hamming_sinc_lowpass(kTaps, if_rate_hz_, audio_cutoff);
        audio_fir_delay_.assign(kTaps, 0.0f);
        audio_fir_pos_ = 0;
    } else {
        audio_fir_taps_.clear();
        audio_fir_delay_.clear();
        audio_fir_pos_ = 0;
    }

    accum_ = {0.0, 0.0};
    accum_count_ = 0;
    stage2_count_ = 0;
    configured_iq_rate_hz_ = iq_sample_rate_hz;
}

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
    stage2_count_ = 0;
    std::fill(iq_fir_delay_.begin(), iq_fir_delay_.end(), std::complex<float>{0.0f, 0.0f});
    iq_fir_pos_ = 0;
    std::fill(audio_fir_delay_.begin(), audio_fir_delay_.end(), 0.0f);
    audio_fir_pos_ = 0;
}

std::vector<float> VfoChannel::process(const std::vector<std::complex<float>>& iq,
                                       uint64_t center_freq_hz,
                                       uint32_t iq_sample_rate_hz) {
    std::vector<float> audio;
    if (iq.empty() || iq_sample_rate_hz == 0 || audio_rate_hz_ == 0) return audio;

    if (configured_iq_rate_hz_ != iq_sample_rate_hz || iq_fir_taps_.empty()) {
        configure_filters(iq_sample_rate_hz);
    }

    const uint32_t total_decim = stage1_decim_ * stage2_decim_;
    audio.reserve(iq.size() / std::max(1u, total_decim) + 2);

    const double freq_offset_hz =
        static_cast<double>(static_cast<int64_t>(target_freq_hz_) -
                            static_cast<int64_t>(center_freq_hz));
    const double phase_inc = -2.0 * std::numbers::pi * freq_offset_hz /
                             static_cast<double>(iq_sample_rate_hz);

    // 50 us UK/EU FM de-emphasis time constant.
    const float fm_rate = (mod_ == Modulation::WFM) ? if_rate_hz_ : out_rate_hz_;
    const float deemph_alpha = (mod_ == Modulation::WFM)
                                   ? std::clamp(1.0f / (1.0f + fm_rate * 50e-6f), 0.02f, 0.95f)
                                   : std::clamp(1.0f / (1.0f + fm_rate * 50e-6f), 0.05f, 0.95f);

    double power_sum = 0.0;
    std::size_t rssi_samples = 0;

    auto emit_audio = [&](float out_sample) {
        // Gentle AGC clamped to avoid blasting static.
        const float abs_s = std::fabs(out_sample);
        if (abs_s * agc_gain_ > 0.8f) {
            agc_gain_ *= 0.98f;
        } else if (abs_s > 0.002f && abs_s * agc_gain_ < 0.25f) {
            agc_gain_ = std::min(agc_gain_ * 1.001f, 8.0f);
        }
        audio.push_back(std::clamp(out_sample * agc_gain_, -1.0f, 1.0f));
    };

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
        if (accum_count_ < stage1_decim_) continue;

        const std::complex<float> if_sample{
            static_cast<float>(accum_.real() / static_cast<double>(accum_count_)),
            static_cast<float>(accum_.imag() / static_cast<double>(accum_count_))};
        accum_ = {0.0, 0.0};
        accum_count_ = 0;

        iq_fir_pos_ = (iq_fir_pos_ + 1) % iq_fir_delay_.size();
        iq_fir_delay_[iq_fir_pos_] = if_sample;

        if (mod_ == Modulation::WFM) {
            const std::complex<float> filt = eval_complex_fir(iq_fir_taps_, iq_fir_delay_, iq_fir_pos_);
            power_sum += static_cast<double>(std::norm(filt));
            ++rssi_samples;

            const std::complex<float> prod = filt * std::conj(prev_demod_);
            prev_demod_ = filt;
            const float phase_diff = std::atan2(prod.imag(), prod.real());
            const float gain = if_rate_hz_ / (2.0f * static_cast<float>(std::numbers::pi) * 75000.0f);
            const float raw_fm = phase_diff * gain;
            deemph_state_ = deemph_state_ + deemph_alpha * (raw_fm - deemph_state_);

            audio_fir_pos_ = (audio_fir_pos_ + 1) % audio_fir_delay_.size();
            audio_fir_delay_[audio_fir_pos_] = deemph_state_;
            ++stage2_count_;
            if (stage2_count_ >= stage2_decim_) {
                stage2_count_ = 0;
                emit_audio(eval_real_fir(audio_fir_taps_, audio_fir_delay_, audio_fir_pos_));
            }
        } else {
            ++stage2_count_;
            if (stage2_count_ < stage2_decim_) continue;
            stage2_count_ = 0;

            const std::complex<float> filt = eval_complex_fir(iq_fir_taps_, iq_fir_delay_, iq_fir_pos_);
            power_sum += static_cast<double>(std::norm(filt));
            ++rssi_samples;

            float out_sample = 0.0f;
            if (mod_ == Modulation::AM) {
                const float env = std::abs(filt);
                const float hp = env - dc_prev_x_ + 0.995f * dc_prev_y_;
                dc_prev_x_ = env;
                dc_prev_y_ = hp;
                out_sample = hp;
            } else {
                const std::complex<float> prod = filt * std::conj(prev_demod_);
                prev_demod_ = filt;
                const float phase_diff = std::atan2(prod.imag(), prod.real());
                const float max_dev_hz = std::max(2500.0f, static_cast<float>(channel_bw_hz_) * 0.4f);
                const float gain = out_rate_hz_ / (2.0f * static_cast<float>(std::numbers::pi) * max_dev_hz);
                const float raw_fm = phase_diff * gain;
                deemph_state_ = deemph_state_ + deemph_alpha * (raw_fm - deemph_state_);
                out_sample = deemph_state_;
            }
            emit_audio(out_sample);
        }
    }

    if (rssi_samples > 0) {
        const double mean_p = std::max(1e-12, power_sum / static_cast<double>(rssi_samples));
        last_rssi_db_ = static_cast<float>(10.0 * std::log10(mean_p));
    }

    return audio;
}

}  // namespace airwavelog
