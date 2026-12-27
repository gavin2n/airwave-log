#include "airwavelog/dsp_backend.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>

#ifdef AIRWAVE_HAS_LIQUID_DSP
#include <liquid/liquid.h>
#endif

#ifdef AIRWAVE_HAS_RUST_RF
#include "airwave_rf_rs.h"
#endif

namespace airwavelog {

// ---- Builtin Adapters ----

BuiltinFftAdapter::BuiltinFftAdapter(std::size_t fft_size) : engine_(fft_size) {}

SpectrumFrame BuiltinFftAdapter::compute_spectrum(const std::vector<std::complex<float>>& iq,
                                                  uint64_t center_freq_hz,
                                                  uint32_t sample_rate_hz) {
    return engine_.compute_spectrum(iq, center_freq_hz, sample_rate_hz);
}

BuiltinDemodAdapter::BuiltinDemodAdapter(uint64_t target_freq_hz,
                                         Modulation mod,
                                         uint32_t channel_bw_hz,
                                         uint32_t audio_rate_hz)
    : channel_(target_freq_hz, mod, channel_bw_hz, audio_rate_hz) {}

std::vector<float> BuiltinDemodAdapter::process(const std::vector<std::complex<float>>& iq,
                                                uint64_t center_freq_hz,
                                                uint32_t iq_sample_rate_hz) {
    return channel_.process(iq, center_freq_hz, iq_sample_rate_hz);
}

std::vector<AdsbMessage> BuiltinAdsbAdapter::decode_iq_stream(
    const std::vector<std::complex<float>>& iq,
    double ref_lat,
    double ref_lon,
    uint32_t sample_rate_hz) {
    const auto frames = AdsbDecoder::detect_preambles_iq(iq, sample_rate_hz);
    std::vector<AdsbMessage> out;
    out.reserve(frames.size());
    for (const auto& fr : frames) {
        auto msg = AdsbDecoder::decode_df17(fr, ref_lat, ref_lon);
        if (msg.has_value()) {
            out.push_back(std::move(*msg));
        }
    }
    return out;
}

// ---- Optional liquid-dsp (MIT) Shim Adapters ----
// Enabled via CMake option -DAIRWAVE_USE_LIQUID_DSP=ON when libliquid is installed.

#ifdef AIRWAVE_HAS_LIQUID_DSP

namespace {

class LiquidDspDemodAdapter final : public IDemodBackend {
public:
    LiquidDspDemodAdapter(uint64_t target_freq_hz,
                          Modulation mod,
                          uint32_t channel_bw_hz,
                          uint32_t audio_rate_hz)
        : target_freq_hz_(target_freq_hz),
          mod_(mod),
          channel_bw_hz_(channel_bw_hz),
          audio_rate_hz_(audio_rate_hz) {
        nco_ = nco_crcf_create(LIQUID_NCO);
        if (mod_ == Modulation::AM) {
            amp_dem_ = ampmodem_create(0.5f, LIQUID_AMPMODEM_DSB, 0);
        } else {
            const float kf = (mod_ == Modulation::WFM) ? 0.5f : 0.15f;
            freq_dem_ = freqdem_create(kf);
        }
    }

    ~LiquidDspDemodAdapter() override {
        if (nco_) nco_crcf_destroy(nco_);
        if (resamp_) msresamp_crcf_destroy(resamp_);
        if (freq_dem_) freqdem_destroy(freq_dem_);
        if (amp_dem_) ampmodem_destroy(amp_dem_);
    }
    LiquidDspDemodAdapter(const LiquidDspDemodAdapter&) = delete;
    LiquidDspDemodAdapter& operator=(const LiquidDspDemodAdapter&) = delete;
    LiquidDspDemodAdapter(LiquidDspDemodAdapter&&) = delete;
    LiquidDspDemodAdapter& operator=(LiquidDspDemodAdapter&&) = delete;

    std::string_view backend_name() const override { return "liquid-dsp"; }
    uint64_t target_freq_hz() const override { return target_freq_hz_; }
    Modulation modulation() const override { return mod_; }
    float last_rssi_db() const override { return last_rssi_db_; }

    void reset() override {
        if (nco_) nco_crcf_reset(nco_);
        if (resamp_) msresamp_crcf_reset(resamp_);
        if (freq_dem_) freqdem_reset(freq_dem_);
        if (amp_dem_) ampmodem_reset(amp_dem_);
        last_rssi_db_ = -120.0f;
    }

    std::vector<float> process(const std::vector<std::complex<float>>& iq,
                               uint64_t center_freq_hz,
                               uint32_t iq_sample_rate_hz) override {
        if (iq.empty() || iq_sample_rate_hz == 0) return {};
        const float rate_ratio = static_cast<float>(audio_rate_hz_) /
                                 static_cast<float>(iq_sample_rate_hz);
        if (!resamp_ || last_iq_rate_ != iq_sample_rate_hz) {
            if (resamp_) msresamp_crcf_destroy(resamp_);
            resamp_ = msresamp_crcf_create(rate_ratio, 40.0f);
            last_iq_rate_ = iq_sample_rate_hz;
        }
        const double offset_hz = static_cast<double>(target_freq_hz_) -
                                 static_cast<double>(center_freq_hz);
        const float dphi = static_cast<float>(
            2.0 * 3.14159265358979323846 * (-offset_hz) /
            static_cast<double>(iq_sample_rate_hz));
        nco_crcf_set_frequency(nco_, dphi);

        double power_sum = 0.0;
        std::vector<liquid_float_complex> mixed(iq.size());
        for (std::size_t i = 0; i < iq.size(); ++i) {
            const liquid_float_complex x{iq[i].real(), iq[i].imag()};
            nco_crcf_mix_up(nco_, x, &mixed[i]);
            nco_crcf_step(nco_);
            power_sum += static_cast<double>(std::norm(iq[i]));
        }
        const double avg_pwr = power_sum / static_cast<double>(iq.size());
        last_rssi_db_ = static_cast<float>(10.0 * std::log10(std::max(1e-12, avg_pwr)));

        const unsigned int max_out = static_cast<unsigned int>(
            std::ceil(static_cast<double>(iq.size()) * rate_ratio)) + 16;
        std::vector<liquid_float_complex> dec(max_out);
        unsigned int num_written = 0;
        msresamp_crcf_execute(resamp_, mixed.data(),
                              static_cast<unsigned int>(mixed.size()),
                              dec.data(), &num_written);

        std::vector<float> audio(num_written);
        if (mod_ == Modulation::AM) {
            ampmodem_demodulate_block(amp_dem_, dec.data(), num_written, audio.data());
        } else {
            freqdem_demodulate_block(freq_dem_, dec.data(), num_written, audio.data());
        }
        return audio;
    }

private:
    uint64_t target_freq_hz_;
    Modulation mod_;
    uint32_t channel_bw_hz_;
    uint32_t audio_rate_hz_;
    uint32_t last_iq_rate_ = 0;
    float last_rssi_db_ = -120.0f;
    nco_crcf nco_ = nullptr;
    msresamp_crcf resamp_ = nullptr;
    freqdem freq_dem_ = nullptr;
    ampmodem amp_dem_ = nullptr;
};

}  // namespace

#endif  // AIRWAVE_HAS_LIQUID_DSP

#ifdef AIRWAVE_HAS_RUST_RF

static_assert(sizeof(AirwaveRsAdsbMsg) == 64, "AirwaveRsAdsbMsg ABI mismatch");
static_assert(sizeof(AirwaveRsAisReport) == 40, "AirwaveRsAisReport ABI mismatch");
static_assert(sizeof(AirwaveRsAprsPacket) == 312, "AirwaveRsAprsPacket ABI mismatch");

namespace {

class RustAdsbAdapter final : public IAdsbDecoderBackend {
public:
    std::string_view backend_name() const override { return "rust-rf"; }

    std::vector<AdsbMessage> decode_iq_stream(
        const std::vector<std::complex<float>>& iq,
        double ref_lat,
        double ref_lon,
        uint32_t sample_rate_hz) override {
        if (iq.empty()) return {};
        std::vector<std::complex<float>> resampled;
        const std::vector<std::complex<float>>* src = &iq;
        if (sample_rate_hz != 0 && sample_rate_hz != 2000000) {
            resampled = AdsbDecoder::resample_iq_to_2msps(iq, sample_rate_hz);
            src = &resampled;
        }
        if (src->empty()) return {};
        std::vector<float> interleaved(src->size() * 2);
        for (std::size_t i = 0; i < src->size(); ++i) {
            interleaved[i * 2] = (*src)[i].real();
            interleaved[i * 2 + 1] = (*src)[i].imag();
        }
        constexpr std::size_t kMaxMsgs = 64;
        std::vector<AirwaveRsAdsbMsg> raw(kMaxMsgs);
        const std::size_t count = airwave_rs_decode_adsb_iq(
            interleaved.data(), src->size(), ref_lat, ref_lon, raw.data(), kMaxMsgs);
        std::vector<AdsbMessage> out;
        out.reserve(count);
        for (std::size_t i = 0; i < count; ++i) {
            AdsbMessage m;
            m.icao = raw[i].icao;
            m.type_code = raw[i].type_code;
            m.callsign.assign(raw[i].callsign, strnlen(raw[i].callsign, sizeof(raw[i].callsign)));
            if (raw[i].has_altitude) m.altitude_ft = raw[i].altitude_ft;
            if (raw[i].has_position) {
                m.lat = raw[i].lat;
                m.lon = raw[i].lon;
            }
            if (raw[i].has_velocity) {
                m.groundspeed_kt = raw[i].groundspeed_kt;
                m.heading_deg = raw[i].heading_deg;
                if (raw[i].vertical_rate_fpm != 0) {
                    m.vertical_rate_fpm = raw[i].vertical_rate_fpm;
                }
            }
            out.push_back(std::move(m));
        }
        return out;
    }
};

}  // namespace

#endif  // AIRWAVE_HAS_RUST_RF

// ---- Factory Functions ----

std::vector<std::string> available_dsp_backends() {
    std::vector<std::string> backends;
#ifdef AIRWAVE_HAS_LIQUID_DSP
    backends.emplace_back("liquid-dsp");
#endif
#ifdef AIRWAVE_HAS_RUST_RF
    backends.emplace_back("rust-rf");
#endif
    backends.emplace_back("builtin");
    return backends;
}

std::unique_ptr<IFftBackend> make_fft_backend(std::size_t fft_size,
                                              std::string_view preferred) {
    (void)preferred;
    return std::make_unique<BuiltinFftAdapter>(fft_size);
}

std::unique_ptr<IDemodBackend> make_demod_backend(uint64_t target_freq_hz,
                                                  Modulation mod,
                                                  uint32_t channel_bw_hz,
                                                  uint32_t audio_rate_hz,
                                                  std::string_view preferred) {
#ifdef AIRWAVE_HAS_LIQUID_DSP
    if (preferred == "auto" || preferred == "liquid-dsp") {
        return std::make_unique<LiquidDspDemodAdapter>(
            target_freq_hz, mod, channel_bw_hz, audio_rate_hz);
    }
#else
    (void)preferred;
#endif
    return std::make_unique<BuiltinDemodAdapter>(
        target_freq_hz, mod, channel_bw_hz, audio_rate_hz);
}

std::unique_ptr<IAdsbDecoderBackend> make_adsb_backend(std::string_view preferred) {
#ifdef AIRWAVE_HAS_RUST_RF
    if (preferred == "auto" || preferred == "rust-rf") {
        return std::make_unique<RustAdsbAdapter>();
    }
#else
    (void)preferred;
#endif
    return std::make_unique<BuiltinAdsbAdapter>();
}

}  // namespace airwavelog
