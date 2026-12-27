#pragma once

#include <complex>
#include <cstdint>
#include <vector>

namespace airwavelog {

enum class Modulation {
    AM,
    NFM,
    WFM
};

class BiquadFilter {
public:
    void configure_lowpass(float sample_rate, float cutoff_hz, float q = 0.7071f);
    void configure_highpass(float sample_rate, float cutoff_hz, float q = 0.7071f);
    void reset();
    float process(float x);

private:
    float b0_ = 1.0f, b1_ = 0.0f, b2_ = 0.0f;
    float a1_ = 0.0f, a2_ = 0.0f;
    float z1_ = 0.0f, z2_ = 0.0f;
};

class BandpassFilter300_3000 {
public:
    explicit BandpassFilter300_3000(float sample_rate = 16000.0f);
    void reset();
    float process(float x);
    void process_buffer(std::vector<float>& audio);

private:
    BiquadFilter hp_;
    BiquadFilter lp_;
};

class PreRollAudioBuffer {
public:
    explicit PreRollAudioBuffer(std::size_t capacity_samples = 8000);  // 500ms @ 16kHz

    void reset();
    void push(const std::vector<float>& samples);
    void push_sample(float sample);

    // Returns chronological samples currently stored (oldest to newest).
    std::vector<float> drain_preroll();
    std::size_t size() const { return count_; }
    std::size_t capacity() const { return buffer_.size(); }

private:
    std::vector<float> buffer_;
    std::size_t write_pos_ = 0;
    std::size_t count_ = 0;
};

struct DigitalBuzzResult {
    bool is_digital_buzz = false;
    float spectral_flatness = 0.0f;
    float zero_crossing_rate = 0.0f;
    float envelope_cv = 0.0f;  // coefficient of variation of amplitude envelope
};

class DigitalBuzzClassifier {
public:
    DigitalBuzzResult classify(const std::vector<float>& audio_16k) const;
};

class VfoChannel {
public:
    VfoChannel(uint64_t target_freq_hz,
               Modulation mod,
               uint32_t channel_bw_hz,
               uint32_t audio_rate_hz = 16000);

    void reset();
    uint64_t target_freq_hz() const { return target_freq_hz_; }
    Modulation modulation() const { return mod_; }
    float last_rssi_db() const { return last_rssi_db_; }

    // Down-converts, decimates, and demodulates IQ centered at center_freq_hz into 16kHz audio.
    std::vector<float> process(const std::vector<std::complex<float>>& iq,
                               uint64_t center_freq_hz,
                               uint32_t iq_sample_rate_hz);

private:
    void configure_filters(uint32_t iq_sample_rate_hz);

    uint64_t target_freq_hz_;
    Modulation mod_;
    uint32_t channel_bw_hz_;
    uint32_t audio_rate_hz_;

    uint32_t configured_iq_rate_hz_ = 0;
    uint32_t stage1_decim_ = 1;
    uint32_t stage2_decim_ = 1;
    float if_rate_hz_ = 0.0f;
    float out_rate_hz_ = 0.0f;

    double nco_phase_ = 0.0;
    std::complex<float> prev_demod_{1.0f, 0.0f};
    float dc_prev_x_ = 0.0f;
    float dc_prev_y_ = 0.0f;
    float deemph_state_ = 0.0f;
    float agc_gain_ = 1.0f;
    float last_rssi_db_ = -120.0f;

    // Two-stage decimator: stage-1 complex boxcar -> IF rate, 31-tap Hamming-sinc FIR -> stage-2 decimation.
    std::complex<double> accum_{0.0, 0.0};
    uint32_t accum_count_ = 0;
    uint32_t stage2_count_ = 0;

    std::vector<float> iq_fir_taps_;
    std::vector<std::complex<float>> iq_fir_delay_;
    std::size_t iq_fir_pos_ = 0;

    std::vector<float> audio_fir_taps_;
    std::vector<float> audio_fir_delay_;
    std::size_t audio_fir_pos_ = 0;
};

}  // namespace airwavelog
