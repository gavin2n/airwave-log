#include "airwavelog/pipeline.hpp"

#include <cmath>

namespace airwavelog {

namespace {

float compute_rms(const std::vector<float>& pcm) {
    if (pcm.empty()) return 0.0f;
    double sq = 0.0;
    for (float s : pcm) {
        sq += static_cast<double>(s) * static_cast<double>(s);
    }
    return static_cast<float>(std::sqrt(sq / static_cast<double>(pcm.size())));
}

}  // namespace

VoicePipeline::VoicePipeline(const ParkWindow& window, VoicePipelineConfig config)
    : config_(config), overload_(0.98f, 0.005f) {
    const std::size_t preroll_samples =
        (static_cast<std::size_t>(config_.audio_rate_hz) * config_.pre_roll_ms) / 1000;
    slots_.reserve(window.channels.size());
    for (const auto& ch : window.channels) {
        slots_.push_back(std::make_unique<ChannelSlot>(ch, config_.audio_rate_hz, preroll_samples));
    }
}

void VoicePipeline::process_iq_block(
    const IqBlock& block,
    const std::function<void(const CapturedUtterance&)>& on_utterance) {
    if (block.samples.empty()) return;
    overload_.observe(block.samples);

    const std::size_t hangover_samples =
        (static_cast<std::size_t>(config_.audio_rate_hz) * config_.hangover_ms) / 1000;

    for (auto& slot_ptr : slots_) {
        auto& slot = *slot_ptr;
        std::vector<float> audio = slot.demod->process(block.samples, block.center_freq_hz, block.sample_rate_hz);
        slot.bandpass.process_buffer(audio);
        if (audio.empty()) continue;

        const float rms = compute_rms(audio);
        const bool carrier_open = slot.demod->last_rssi_db() >= config_.carrier_squelch_db;
        const bool active = carrier_open && (rms >= config_.squelch_rms_threshold);

        if (!slot.in_speech) {
            if (active) {
                slot.in_speech = true;
                slot.silent_samples = 0;
                slot.active_pcm = slot.preroll.drain_preroll();
                slot.preroll_len = slot.active_pcm.size();
                slot.active_pcm.insert(slot.active_pcm.end(), audio.begin(), audio.end());
            } else {
                slot.preroll.push(audio);
            }
        } else {
            slot.active_pcm.insert(slot.active_pcm.end(), audio.begin(), audio.end());
            if (active) {
                slot.silent_samples = 0;
            } else {
                slot.silent_samples += audio.size();
                if (slot.silent_samples >= hangover_samples) {
                    finalize_slot(slot, on_utterance);
                }
            }
        }
    }
}

void VoicePipeline::flush(const std::function<void(const CapturedUtterance&)>& on_utterance) {
    for (auto& slot_ptr : slots_) {
        if (slot_ptr->in_speech) {
            finalize_slot(*slot_ptr, on_utterance);
        }
    }
}

void VoicePipeline::finalize_slot(
    ChannelSlot& slot,
    const std::function<void(const CapturedUtterance&)>& on_utterance) {
    slot.in_speech = false;
    slot.silent_samples = 0;
    const std::size_t pre_len = std::min(slot.preroll_len, slot.active_pcm.size());
    slot.preroll_len = 0;

    const uint32_t duration_ms = static_cast<uint32_t>(
        (slot.active_pcm.size() * 1000ULL) / config_.audio_rate_hz);
    if (duration_ms < config_.min_utterance_ms) {
        slot.active_pcm.clear();
        return;
    }

    DigitalBuzzResult buzz;
    if (slot.active_pcm.size() - pre_len >= 256) {
        std::vector<float> active_slice(
            slot.active_pcm.begin() + static_cast<std::ptrdiff_t>(pre_len),
            slot.active_pcm.end());
        buzz = buzz_classifier_.classify(active_slice);
    } else {
        buzz = buzz_classifier_.classify(slot.active_pcm);
    }
    if (config_.skip_digital_buzz && buzz.is_digital_buzz) {
        ++skipped_buzz_count_;
        slot.active_pcm.clear();
        return;
    }

    CapturedUtterance utt;
    utt.channel_id = slot.channel.id;
    utt.label = slot.channel.label;
    utt.freq_hz = slot.channel.freq_hz;
    utt.modulation = slot.channel.modulation;
    utt.rssi_db = slot.demod->last_rssi_db();
    utt.duration_ms = duration_ms;
    utt.pcm_16k = std::move(slot.active_pcm);
    utt.skipped_digital_buzz = false;
    slot.active_pcm.clear();

    if (on_utterance) {
        on_utterance(utt);
    }
}

}  // namespace airwavelog
