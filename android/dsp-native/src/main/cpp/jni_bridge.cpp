#include <jni.h>
#include <memory>
#include <mutex>
#include <string>
#include <vector>

#include "airwavelog/demodulator.hpp"
#include "airwavelog/dsp_backend.hpp"
#include "airwavelog/fft_engine.hpp"
#include "airwavelog/geofence.hpp"
#include "airwavelog/iq_source.hpp"
#include "airwavelog/scanner.hpp"
#include "airwavelog/telemetry_decoders.hpp"

namespace {

class UtfCharsGuard {
public:
    UtfCharsGuard(JNIEnv* env, jstring str) : env_(env), str_(str) {
        if (env_ && str_) {
            chars_ = env_->GetStringUTFChars(str_, nullptr);
        }
    }
    ~UtfCharsGuard() {
        if (env_ && str_ && chars_) {
            env_->ReleaseStringUTFChars(str_, chars_);
        }
    }
    UtfCharsGuard(const UtfCharsGuard&) = delete;
    UtfCharsGuard& operator=(const UtfCharsGuard&) = delete;

    const char* get() const { return chars_; }
    bool valid() const { return chars_ != nullptr; }

private:
    JNIEnv* env_;
    jstring str_;
    const char* chars_ = nullptr;
};

struct EngineHandle {
    std::mutex source_mu;
    std::mutex io_mu;
    std::mutex dsp_mu;

    std::unique_ptr<airwavelog::IFftBackend> fft = airwavelog::make_fft_backend(1024, "auto");
    airwavelog::RfiSpurMask rfi_mask{8.0f};
    airwavelog::CloseCallDetector close_call{12.0f, 2};
    airwavelog::AdcOverloadMonitor overload{0.98f, 0.005f};
    airwavelog::BandpassFilter300_3000 voice_bp{16000.0f};
    std::unique_ptr<airwavelog::IDemodBackend> vfo;
    uint64_t vfo_target_hz = 0;
    airwavelog::Modulation vfo_mod = airwavelog::Modulation::NFM;
    uint32_t vfo_bw_hz = 0;
    uint32_t last_sample_rate_hz = 2000000;
    std::unique_ptr<airwavelog::IAdsbDecoderBackend> adsb = airwavelog::make_adsb_backend("auto");
    std::shared_ptr<airwavelog::IqSource> source;

    std::shared_ptr<airwavelog::IqSource> get_source() {
        std::lock_guard<std::mutex> lk(source_mu);
        return source;
    }

    void reset_dsp_stream_state() {
        std::lock_guard<std::mutex> dlk(dsp_mu);
        vfo.reset();
        vfo_target_hz = 0;
        vfo_bw_hz = 0;
        voice_bp = airwavelog::BandpassFilter300_3000{16000.0f};
        overload = airwavelog::AdcOverloadMonitor{0.98f, 0.005f};
    }

    std::shared_ptr<airwavelog::IqSource> replace_source(std::shared_ptr<airwavelog::IqSource> next) {
        std::shared_ptr<airwavelog::IqSource> prev;
        {
            std::lock_guard<std::mutex> lk(source_mu);
            prev = std::move(source);
            source = std::move(next);
        }
        if (prev) prev->close();
        reset_dsp_stream_state();
        return get_source();
    }
};

}  // namespace

extern "C" {

JNIEXPORT jlong JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeCreate(JNIEnv* /*env*/, jobject /*thiz*/) {
    try {
        auto* handle = new EngineHandle();
        return reinterpret_cast<jlong>(handle);
    } catch (...) {
        return 0;
    }
}

JNIEXPORT void JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeDestroy(JNIEnv* /*env*/, jobject /*thiz*/, jlong ptr) {
    try {
        auto* handle = reinterpret_cast<EngineHandle*>(ptr);
        if (!handle) return;
        handle->replace_source(nullptr);
        delete handle;
    } catch (...) {
    }
}

JNIEXPORT jboolean JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeOpenFileIq(
    JNIEnv* env, jobject /*thiz*/, jlong ptr, jstring path, jboolean loop) {
    try {
        auto* handle = reinterpret_cast<EngineHandle*>(ptr);
        if (!handle || !path) return JNI_FALSE;
        UtfCharsGuard path_guard(env, path);
        if (!path_guard.valid()) return JNI_FALSE;
        auto src = std::make_shared<airwavelog::FileIqSource>(std::string(path_guard.get()), loop == JNI_TRUE);
        if (!src->open()) return JNI_FALSE;
        handle->replace_source(std::move(src));
        return JNI_TRUE;
    } catch (...) {
        return JNI_FALSE;
    }
}

JNIEXPORT jboolean JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeOpenRtlTcp(
    JNIEnv* env, jobject /*thiz*/, jlong ptr, jstring host, jint port) {
    try {
        auto* handle = reinterpret_cast<EngineHandle*>(ptr);
        if (!handle || !host || port < 1 || port > 65535) return JNI_FALSE;
        UtfCharsGuard host_guard(env, host);
        if (!host_guard.valid()) return JNI_FALSE;
        auto src = std::make_shared<airwavelog::RtlTcpSource>(
            std::string(host_guard.get()), static_cast<uint16_t>(port));
        if (!src->open()) return JNI_FALSE;
        handle->replace_source(std::move(src));
        return JNI_TRUE;
    } catch (...) {
        return JNI_FALSE;
    }
}

JNIEXPORT jboolean JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeConfigureUsbFd(
    JNIEnv* /*env*/,
    jobject /*thiz*/,
    jlong /*ptr*/,
    jint /*fd*/,
    jint /*ppmOffset*/,
    jboolean /*isHunterRole*/) {
#ifdef HAS_LIBRTLSDR
    // Direct librtlsdr fd integration pending vendored library linkage.
    return JNI_FALSE;
#else
    return JNI_FALSE;
#endif
}

JNIEXPORT jfloatArray JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeReadSpectrumDbfs(
    JNIEnv* env, jobject /*thiz*/, jlong ptr, jlong centerFreqHz, jint sampleRateHz) {
    try {
        auto* handle = reinterpret_cast<EngineHandle*>(ptr);
        if (!handle || centerFreqHz < 0 || sampleRateHz <= 0) return nullptr;
        auto src = handle->get_source();
        if (!src || !src->is_open()) return nullptr;

        airwavelog::IqBlock block;
        std::size_t fft_n = 1024;
        {
            std::lock_guard<std::mutex> dlk(handle->dsp_mu);
            fft_n = handle->fft ? handle->fft->fft_size() : 1024;
        }
        {
            std::lock_guard<std::mutex> ilk(handle->io_mu);
            if (!src->read_block(fft_n, block)) return nullptr;
        }

        airwavelog::SpectrumFrame frame;
        {
            std::lock_guard<std::mutex> dlk(handle->dsp_mu);
            if (!handle->fft) return nullptr;
            handle->overload.observe(block.samples);
            frame = handle->fft->compute_spectrum(
                block.samples, static_cast<uint64_t>(centerFreqHz), static_cast<uint32_t>(sampleRateHz));
        }

        jfloatArray out = env->NewFloatArray(static_cast<jsize>(frame.power_dbfs.size()));
        if (!out) return nullptr;
        if (!frame.power_dbfs.empty()) {
            env->SetFloatArrayRegion(out, 0, static_cast<jsize>(frame.power_dbfs.size()), frame.power_dbfs.data());
        }
        return out;
    } catch (...) {
        return nullptr;
    }
}

JNIEXPORT jboolean JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeIsAdcOverloaded(
    JNIEnv* /*env*/, jobject /*thiz*/, jlong ptr) {
    try {
        auto* handle = reinterpret_cast<EngineHandle*>(ptr);
        if (!handle) return JNI_FALSE;
        std::lock_guard<std::mutex> dlk(handle->dsp_mu);
        return handle->overload.is_overloaded() ? JNI_TRUE : JNI_FALSE;
    } catch (...) {
        return JNI_FALSE;
    }
}

JNIEXPORT void JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeResetRfiMask(
    JNIEnv* /*env*/, jobject /*thiz*/, jlong ptr) {
    try {
        auto* handle = reinterpret_cast<EngineHandle*>(ptr);
        if (!handle) return;
        std::lock_guard<std::mutex> dlk(handle->dsp_mu);
        handle->rfi_mask.reset();
    } catch (...) {
    }
}

JNIEXPORT void JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeCalibrateRfiFrame(
    JNIEnv* env, jobject /*thiz*/, jlong ptr, jfloatArray spectrumDbfs, jlong centerFreqHz, jint sampleRateHz) {
    try {
        auto* handle = reinterpret_cast<EngineHandle*>(ptr);
        if (!handle || !spectrumDbfs || centerFreqHz < 0 || sampleRateHz <= 0) return;
        const jsize n = env->GetArrayLength(spectrumDbfs);
        if (n <= 0) return;
        airwavelog::SpectrumFrame frame;
        frame.center_freq_hz = static_cast<uint64_t>(centerFreqHz);
        frame.sample_rate_hz = static_cast<uint32_t>(sampleRateHz);
        frame.power_dbfs.resize(static_cast<std::size_t>(n));
        env->GetFloatArrayRegion(spectrumDbfs, 0, n, frame.power_dbfs.data());
        std::lock_guard<std::mutex> dlk(handle->dsp_mu);
        handle->rfi_mask.add_calibration_frame(frame);
    } catch (...) {
    }
}

JNIEXPORT jlongArray JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeFinalizeRfiMask(
    JNIEnv* env, jobject /*thiz*/, jlong ptr) {
    try {
        auto* handle = reinterpret_cast<EngineHandle*>(ptr);
        if (!handle) return env->NewLongArray(0);
        std::vector<jlong> freqs;
        {
            std::lock_guard<std::mutex> dlk(handle->dsp_mu);
            handle->rfi_mask.finalize_calibration();
            const auto& bins = handle->rfi_mask.masked_bins();
            freqs.reserve(bins.size());
            for (const auto& b : bins) freqs.push_back(static_cast<jlong>(b.freq_hz));
        }
        jlongArray out = env->NewLongArray(static_cast<jsize>(freqs.size()));
        if (!out) return nullptr;
        if (!freqs.empty()) env->SetLongArrayRegion(out, 0, static_cast<jsize>(freqs.size()), freqs.data());
        return out;
    } catch (...) {
        return nullptr;
    }
}

JNIEXPORT jlongArray JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeDetectCloseCall(
    JNIEnv* env, jobject /*thiz*/, jlong ptr, jfloatArray spectrumDbfs, jlong centerFreqHz, jint sampleRateHz) {
    try {
        auto* handle = reinterpret_cast<EngineHandle*>(ptr);
        if (!handle || !spectrumDbfs || centerFreqHz < 0 || sampleRateHz <= 0) return env->NewLongArray(0);
        const jsize n = env->GetArrayLength(spectrumDbfs);
        if (n <= 0) return env->NewLongArray(0);
        airwavelog::SpectrumFrame frame;
        frame.center_freq_hz = static_cast<uint64_t>(centerFreqHz);
        frame.sample_rate_hz = static_cast<uint32_t>(sampleRateHz);
        frame.power_dbfs.resize(static_cast<std::size_t>(n));
        env->GetFloatArrayRegion(spectrumDbfs, 0, n, frame.power_dbfs.data());
        std::vector<jlong> freqs;
        {
            std::lock_guard<std::mutex> dlk(handle->dsp_mu);
            const auto hits = handle->close_call.detect(
                frame, handle->rfi_mask.is_calibrated() ? &handle->rfi_mask : nullptr);
            freqs.reserve(hits.size());
            for (const auto& h : hits) freqs.push_back(static_cast<jlong>(h.freq_hz));
        }
        jlongArray out = env->NewLongArray(static_cast<jsize>(freqs.size()));
        if (!out) return nullptr;
        if (!freqs.empty()) env->SetLongArrayRegion(out, 0, static_cast<jsize>(freqs.size()), freqs.data());
        return out;
    } catch (...) {
        return nullptr;
    }
}

JNIEXPORT void JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeCloseSource(
    JNIEnv* /*env*/, jobject /*thiz*/, jlong ptr) {
    try {
        auto* handle = reinterpret_cast<EngineHandle*>(ptr);
        if (!handle) return;
        handle->replace_source(nullptr);
    } catch (...) {
    }
}

JNIEXPORT jboolean JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeSetCenterFreq(
    JNIEnv* /*env*/, jobject /*thiz*/, jlong ptr, jlong freqHz) {
    try {
        auto* handle = reinterpret_cast<EngineHandle*>(ptr);
        if (!handle || freqHz < 0) return JNI_FALSE;
        auto src = handle->get_source();
        return (src && src->set_center_freq(static_cast<uint64_t>(freqHz))) ? JNI_TRUE : JNI_FALSE;
    } catch (...) {
        return JNI_FALSE;
    }
}

JNIEXPORT jboolean JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeSetSampleRate(
    JNIEnv* /*env*/, jobject /*thiz*/, jlong ptr, jint rateHz) {
    try {
        auto* handle = reinterpret_cast<EngineHandle*>(ptr);
        if (!handle || rateHz <= 0) return JNI_FALSE;
        auto src = handle->get_source();
        const bool ok = src && src->set_sample_rate(static_cast<uint32_t>(rateHz));
        if (ok) {
            std::lock_guard<std::mutex> dlk(handle->dsp_mu);
            handle->last_sample_rate_hz = static_cast<uint32_t>(rateHz);
        }
        return ok ? JNI_TRUE : JNI_FALSE;
    } catch (...) {
        return JNI_FALSE;
    }
}

JNIEXPORT jboolean JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeSetGainTenthsDb(
    JNIEnv* /*env*/, jobject /*thiz*/, jlong ptr, jint gainTenthsDb) {
    try {
        auto* handle = reinterpret_cast<EngineHandle*>(ptr);
        if (!handle) return JNI_FALSE;
        auto src = handle->get_source();
        return (src && src->set_gain_tenths_db(static_cast<int32_t>(gainTenthsDb))) ? JNI_TRUE : JNI_FALSE;
    } catch (...) {
        return JNI_FALSE;
    }
}

JNIEXPORT jboolean JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeSetPpmOffset(
    JNIEnv* /*env*/, jobject /*thiz*/, jlong ptr, jint ppm) {
    try {
        auto* handle = reinterpret_cast<EngineHandle*>(ptr);
        if (!handle) return JNI_FALSE;
        auto src = handle->get_source();
        return (src && src->set_ppm_offset(static_cast<int32_t>(ppm))) ? JNI_TRUE : JNI_FALSE;
    } catch (...) {
        return JNI_FALSE;
    }
}

JNIEXPORT jstring JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeDetectAdsbCallsign(
    JNIEnv* env, jobject /*thiz*/, jlong ptr) {
    try {
        auto* handle = reinterpret_cast<EngineHandle*>(ptr);
        if (!handle) return nullptr;
        auto src = handle->get_source();
        if (!src || !src->is_open()) return nullptr;
        airwavelog::IqBlock block;
        {
            std::lock_guard<std::mutex> ilk(handle->io_mu);
            if (!src->read_block(16384, block)) return nullptr;
        }
        std::string found;
        {
            std::lock_guard<std::mutex> dlk(handle->dsp_mu);
            if (!handle->adsb) return nullptr;
            const uint32_t rate = handle->last_sample_rate_hz > 0 ? handle->last_sample_rate_hz : 2000000U;
            const auto msgs = handle->adsb->decode_iq_stream(block.samples, 51.1, 1.3, rate);
            for (const auto& msg : msgs) {
                if (!msg.callsign.empty()) {
                    found = airwavelog::AdsbDecoder::format_icao(msg.icao) + " " + msg.callsign;
                    break;
                }
            }
        }
        return found.empty() ? nullptr : env->NewStringUTF(found.c_str());
    } catch (...) {
        return nullptr;
    }
}

JNIEXPORT jfloatArray JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeDemodulateAudio(
    JNIEnv* env,
    jobject /*thiz*/,
    jlong ptr,
    jlong centerFreqHz,
    jlong targetFreqHz,
    jint sampleRateHz,
    jint modType,
    jint bandwidthHz) {
    try {
        auto* handle = reinterpret_cast<EngineHandle*>(ptr);
        if (!handle || centerFreqHz < 0 || targetFreqHz < 0 || sampleRateHz <= 0 || bandwidthHz <= 0) {
            return nullptr;
        }
        auto src = handle->get_source();
        if (!src || !src->is_open()) return nullptr;
        airwavelog::IqBlock block;
        {
            std::lock_guard<std::mutex> ilk(handle->io_mu);
            if (!src->read_block(16384, block)) return nullptr;
        }

        const auto mod = (modType == 0) ? airwavelog::Modulation::AM
                                        : (modType == 2 ? airwavelog::Modulation::WFM
                                                        : airwavelog::Modulation::NFM);
        const auto target_u64 = static_cast<uint64_t>(targetFreqHz);
        const auto bw_u32 = static_cast<uint32_t>(bandwidthHz);
        std::vector<float> pcm;
        {
            std::lock_guard<std::mutex> dlk(handle->dsp_mu);
            if (!handle->vfo || handle->vfo_target_hz != target_u64 ||
                handle->vfo_mod != mod || handle->vfo_bw_hz != bw_u32) {
                handle->vfo = airwavelog::make_demod_backend(target_u64, mod, bw_u32, 16000, "auto");
                handle->vfo_target_hz = target_u64;
                handle->vfo_mod = mod;
                handle->vfo_bw_hz = bw_u32;
                handle->voice_bp = airwavelog::BandpassFilter300_3000{16000.0f};
            }
            pcm = handle->vfo->process(
                block.samples, static_cast<uint64_t>(centerFreqHz), static_cast<uint32_t>(sampleRateHz));
            handle->voice_bp.process_buffer(pcm);
        }

        jfloatArray out = env->NewFloatArray(static_cast<jsize>(pcm.size()));
        if (!out) return nullptr;
        if (!pcm.empty()) {
            env->SetFloatArrayRegion(out, 0, static_cast<jsize>(pcm.size()), pcm.data());
        }
        return out;
    } catch (...) {
        return nullptr;
    }
}

JNIEXPORT jstring JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeClassifyGeofence(
    JNIEnv* env, jobject /*thiz*/, jdouble lat, jdouble lon) {
    try {
        const auto match = airwavelog::GeofenceSelector::classify(lat, lon);
        const std::string text = match.region_tag + " · " + match.area_label;
        return env->NewStringUTF(text.c_str());
    } catch (...) {
        return nullptr;
    }
}

}  // extern "C"
