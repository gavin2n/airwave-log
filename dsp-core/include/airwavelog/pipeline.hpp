#pragma once

#include <cstdint>
#include <functional>
#include <memory>
#include <string>
#include <vector>

#include "airwavelog/demodulator.hpp"
#include "airwavelog/dsp_backend.hpp"
#include "airwavelog/fft_engine.hpp"
#include "airwavelog/iq_source.hpp"
#include "airwavelog/scanner.hpp"

namespace airwavelog {

struct CapturedUtterance {
    std::string channel_id;
    std::string label;
    uint64_t freq_hz = 0;
    Modulation modulation = Modulation::NFM;
    float rssi_db = -120.0f;
    std::vector<float> pcm_16k;
    uint32_t duration_ms = 0;
    bool skipped_digital_buzz = false;
};

struct VoicePipelineConfig {
    uint32_t audio_rate_hz = 16000;
    float squelch_rms_threshold = 0.03f;
    float carrier_squelch_db = -95.0f;
    uint32_t pre_roll_ms = 500;
    uint32_t hangover_ms = 350;
    uint32_t min_utterance_ms = 200;
    bool skip_digital_buzz = true;
};

class VoicePipeline {
public:
    VoicePipeline(const ParkWindow& window, VoicePipelineConfig config = {});

    void process_iq_block(const IqBlock& block,
                          const std::function<void(const CapturedUtterance&)>& on_utterance);

    void flush(const std::function<void(const CapturedUtterance&)>& on_utterance);

    bool is_adc_overloaded() const { return overload_.is_overloaded(); }
    float adc_overload_fraction() const { return overload_.overload_fraction(); }
    std::size_t channel_count() const { return slots_.size(); }
    uint64_t digital_buzz_skipped_count() const { return skipped_buzz_count_; }

private:
    struct ChannelSlot {
        ScanChannel channel;
        std::unique_ptr<IDemodBackend> demod;
        BandpassFilter300_3000 bandpass;
        PreRollAudioBuffer preroll;
        std::vector<float> active_pcm;
        std::size_t preroll_len = 0;
        bool in_speech = false;
        std::size_t silent_samples = 0;

        ChannelSlot(const ScanChannel& ch, uint32_t audio_rate_hz, std::size_t preroll_samples)
            : channel(ch),
              demod(make_demod_backend(ch.freq_hz, ch.modulation, ch.bandwidth_hz, audio_rate_hz, "auto")),
              bandpass(static_cast<float>(audio_rate_hz)),
              preroll(preroll_samples) {}
    };

    void finalize_slot(ChannelSlot& slot,
                       const std::function<void(const CapturedUtterance&)>& on_utterance);

    VoicePipelineConfig config_;
    AdcOverloadMonitor overload_;
    DigitalBuzzClassifier buzz_classifier_;
    std::vector<std::unique_ptr<ChannelSlot>> slots_;
    uint64_t skipped_buzz_count_ = 0;
};

}  // namespace airwavelog
