#include <jni.h>
#include <memory>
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

struct EngineHandle {
    airwavelog::FftEngine fft{1024};
    airwavelog::RfiSpurMask rfi_mask{8.0f};
    airwavelog::CloseCallDetector close_call{12.0f, 2};
    airwavelog::AdcOverloadMonitor overload{0.98f, 0.005f};
    airwavelog::BandpassFilter300_3000 voice_bp{16000.0f};
    airwavelog::PreRollAudioBuffer preroll{8000};
    std::unique_ptr<airwavelog::IAdsbDecoderBackend> adsb = airwavelog::make_adsb_backend("auto");
    std::unique_ptr<airwavelog::IqSource> source;
};

}  // namespace

extern "C" {

JNIEXPORT jlong JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeCreate(JNIEnv* /*env*/, jobject /*thiz*/) {
    auto* handle = new EngineHandle();
    return reinterpret_cast<jlong>(handle);
}

JNIEXPORT void JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeDestroy(JNIEnv* /*env*/, jobject /*thiz*/, jlong ptr) {
    delete reinterpret_cast<EngineHandle*>(ptr);
}

JNIEXPORT jboolean JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeOpenFileIq(
    JNIEnv* env, jobject /*thiz*/, jlong ptr, jstring path, jboolean loop) {
    auto* handle = reinterpret_cast<EngineHandle*>(ptr);
    if (!handle) return JNI_FALSE;
    const char* c_path = env->GetStringUTFChars(path, nullptr);
    handle->source = std::make_unique<airwavelog::FileIqSource>(std::string(c_path), loop == JNI_TRUE);
    env->ReleaseStringUTFChars(path, c_path);
    return handle->source->open() ? JNI_TRUE : JNI_FALSE;
}

JNIEXPORT jboolean JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeOpenRtlTcp(
    JNIEnv* env, jobject /*thiz*/, jlong ptr, jstring host, jint port) {
    auto* handle = reinterpret_cast<EngineHandle*>(ptr);
    if (!handle) return JNI_FALSE;
    const char* c_host = env->GetStringUTFChars(host, nullptr);
    handle->source = std::make_unique<airwavelog::RtlTcpSource>(std::string(c_host), static_cast<uint16_t>(port));
    env->ReleaseStringUTFChars(host, c_host);
    return handle->source->open() ? JNI_TRUE : JNI_FALSE;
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
    // Open librtlsdr device using Android UsbDeviceConnection file descriptor.
    return JNI_TRUE;
#else
    return JNI_FALSE;
#endif
}

JNIEXPORT jfloatArray JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeReadSpectrumDbfs(
    JNIEnv* env, jobject /*thiz*/, jlong ptr, jlong centerFreqHz, jint sampleRateHz) {
    auto* handle = reinterpret_cast<EngineHandle*>(ptr);
    if (!handle || !handle->source || !handle->source->is_open()) return nullptr;

    airwavelog::IqBlock block;
    if (!handle->source->read_block(handle->fft.fft_size(), block)) return nullptr;
    handle->overload.observe(block.samples);

    const auto frame = handle->fft.compute_spectrum(
        block.samples, static_cast<uint64_t>(centerFreqHz), static_cast<uint32_t>(sampleRateHz));

    jfloatArray out = env->NewFloatArray(static_cast<jsize>(frame.power_dbfs.size()));
    env->SetFloatArrayRegion(out, 0, static_cast<jsize>(frame.power_dbfs.size()), frame.power_dbfs.data());
    return out;
}

JNIEXPORT jboolean JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeIsAdcOverloaded(
    JNIEnv* /*env*/, jobject /*thiz*/, jlong ptr) {
    auto* handle = reinterpret_cast<EngineHandle*>(ptr);
    return (handle && handle->overload.is_overloaded()) ? JNI_TRUE : JNI_FALSE;
}

JNIEXPORT void JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeResetRfiMask(
    JNIEnv* /*env*/, jobject /*thiz*/, jlong ptr) {
    auto* handle = reinterpret_cast<EngineHandle*>(ptr);
    if (handle) handle->rfi_mask.reset();
}

JNIEXPORT void JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeCalibrateRfiFrame(
    JNIEnv* env, jobject /*thiz*/, jlong ptr, jfloatArray spectrumDbfs, jlong centerFreqHz, jint sampleRateHz) {
    auto* handle = reinterpret_cast<EngineHandle*>(ptr);
    if (!handle || !spectrumDbfs) return;
    const jsize n = env->GetArrayLength(spectrumDbfs);
    airwavelog::SpectrumFrame frame;
    frame.center_freq_hz = static_cast<uint64_t>(centerFreqHz);
    frame.sample_rate_hz = static_cast<uint32_t>(sampleRateHz);
    frame.power_dbfs.resize(static_cast<std::size_t>(n));
    env->GetFloatArrayRegion(spectrumDbfs, 0, n, frame.power_dbfs.data());
    handle->rfi_mask.add_calibration_frame(frame);
}

JNIEXPORT jlongArray JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeFinalizeRfiMask(
    JNIEnv* env, jobject /*thiz*/, jlong ptr) {
    auto* handle = reinterpret_cast<EngineHandle*>(ptr);
    if (!handle) return env->NewLongArray(0);
    handle->rfi_mask.finalize_calibration();
    const auto& bins = handle->rfi_mask.masked_bins();
    std::vector<jlong> freqs;
    freqs.reserve(bins.size());
    for (const auto& b : bins) freqs.push_back(static_cast<jlong>(b.freq_hz));
    jlongArray out = env->NewLongArray(static_cast<jsize>(freqs.size()));
    if (!freqs.empty()) env->SetLongArrayRegion(out, 0, static_cast<jsize>(freqs.size()), freqs.data());
    return out;
}

JNIEXPORT jlongArray JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeDetectCloseCall(
    JNIEnv* env, jobject /*thiz*/, jlong ptr, jfloatArray spectrumDbfs, jlong centerFreqHz, jint sampleRateHz) {
    auto* handle = reinterpret_cast<EngineHandle*>(ptr);
    if (!handle || !spectrumDbfs) return env->NewLongArray(0);
    const jsize n = env->GetArrayLength(spectrumDbfs);
    airwavelog::SpectrumFrame frame;
    frame.center_freq_hz = static_cast<uint64_t>(centerFreqHz);
    frame.sample_rate_hz = static_cast<uint32_t>(sampleRateHz);
    frame.power_dbfs.resize(static_cast<std::size_t>(n));
    env->GetFloatArrayRegion(spectrumDbfs, 0, n, frame.power_dbfs.data());
    const auto hits = handle->close_call.detect(frame, handle->rfi_mask.is_calibrated() ? &handle->rfi_mask : nullptr);
    std::vector<jlong> freqs;
    freqs.reserve(hits.size());
    for (const auto& h : hits) freqs.push_back(static_cast<jlong>(h.freq_hz));
    jlongArray out = env->NewLongArray(static_cast<jsize>(freqs.size()));
    if (!freqs.empty()) env->SetLongArrayRegion(out, 0, static_cast<jsize>(freqs.size()), freqs.data());
    return out;
}

JNIEXPORT void JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeCloseSource(
    JNIEnv* /*env*/, jobject /*thiz*/, jlong ptr) {
    auto* handle = reinterpret_cast<EngineHandle*>(ptr);
    if (handle && handle->source) {
        handle->source->close();
        handle->source.reset();
    }
}

JNIEXPORT jboolean JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeSetCenterFreq(
    JNIEnv* /*env*/, jobject /*thiz*/, jlong ptr, jlong freqHz) {
    auto* handle = reinterpret_cast<EngineHandle*>(ptr);
    return (handle && handle->source && handle->source->set_center_freq(static_cast<uint64_t>(freqHz)))
               ? JNI_TRUE
               : JNI_FALSE;
}

JNIEXPORT jboolean JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeSetSampleRate(
    JNIEnv* /*env*/, jobject /*thiz*/, jlong ptr, jint rateHz) {
    auto* handle = reinterpret_cast<EngineHandle*>(ptr);
    return (handle && handle->source && handle->source->set_sample_rate(static_cast<uint32_t>(rateHz)))
               ? JNI_TRUE
               : JNI_FALSE;
}

JNIEXPORT jboolean JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeSetGainTenthsDb(
    JNIEnv* /*env*/, jobject /*thiz*/, jlong ptr, jint gainTenthsDb) {
    auto* handle = reinterpret_cast<EngineHandle*>(ptr);
    return (handle && handle->source && handle->source->set_gain_tenths_db(static_cast<int32_t>(gainTenthsDb)))
               ? JNI_TRUE
               : JNI_FALSE;
}

JNIEXPORT jboolean JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeSetPpmOffset(
    JNIEnv* /*env*/, jobject /*thiz*/, jlong ptr, jint ppm) {
    auto* handle = reinterpret_cast<EngineHandle*>(ptr);
    return (handle && handle->source && handle->source->set_ppm_offset(static_cast<int32_t>(ppm)))
               ? JNI_TRUE
               : JNI_FALSE;
}

JNIEXPORT jstring JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeDetectAdsbCallsign(
    JNIEnv* env, jobject /*thiz*/, jlong ptr) {
    auto* handle = reinterpret_cast<EngineHandle*>(ptr);
    if (!handle || !handle->source || !handle->source->is_open() || !handle->adsb) return nullptr;
    airwavelog::IqBlock block;
    if (!handle->source->read_block(16384, block)) return nullptr;
    const auto msgs = handle->adsb->decode_iq_stream(block.samples);
    for (const auto& msg : msgs) {
        if (!msg.callsign.empty()) {
            const std::string out = airwavelog::AdsbDecoder::format_icao(msg.icao) + " " + msg.callsign;
            return env->NewStringUTF(out.c_str());
        }
    }
    return nullptr;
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
    auto* handle = reinterpret_cast<EngineHandle*>(ptr);
    if (!handle || !handle->source || !handle->source->is_open()) return nullptr;
    airwavelog::IqBlock block;
    if (!handle->source->read_block(16384, block)) return nullptr;

    const auto mod = (modType == 0) ? airwavelog::Modulation::AM
                                    : (modType == 2 ? airwavelog::Modulation::WFM
                                                    : airwavelog::Modulation::NFM);
    airwavelog::VfoChannel vfo(
        static_cast<uint64_t>(targetFreqHz), mod, static_cast<uint32_t>(bandwidthHz), 16000);
    std::vector<float> pcm = vfo.process(
        block.samples, static_cast<uint64_t>(centerFreqHz), static_cast<uint32_t>(sampleRateHz));
    handle->voice_bp.process_buffer(pcm);

    jfloatArray out = env->NewFloatArray(static_cast<jsize>(pcm.size()));
    if (!pcm.empty()) {
        env->SetFloatArrayRegion(out, 0, static_cast<jsize>(pcm.size()), pcm.data());
    }
    return out;
}

JNIEXPORT jstring JNICALL
Java_com_airwavelog_dsp_NativeDspEngine_nativeClassifyGeofence(
    JNIEnv* env, jobject /*thiz*/, jdouble lat, jdouble lon) {
    const auto match = airwavelog::GeofenceSelector::classify(lat, lon);
    const std::string text = match.region_tag + " · " + match.area_label;
    return env->NewStringUTF(text.c_str());
}

}  // extern "C"
