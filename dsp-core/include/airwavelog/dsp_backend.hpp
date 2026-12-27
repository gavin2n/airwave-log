#pragma once

#include <complex>
#include <cstddef>
#include <cstdint>
#include <memory>
#include <string>
#include <string_view>
#include <vector>

#include "airwavelog/demodulator.hpp"
#include "airwavelog/fft_engine.hpp"
#include "airwavelog/telemetry_decoders.hpp"

namespace airwavelog {

// ---- Pluggable DSP Backend Ports (Abstractions) ----

class IFftBackend {
public:
    virtual ~IFftBackend() = default;
    virtual std::string_view backend_name() const = 0;
    virtual std::size_t fft_size() const = 0;
    virtual SpectrumFrame compute_spectrum(const std::vector<std::complex<float>>& iq,
                                           uint64_t center_freq_hz,
                                           uint32_t sample_rate_hz) = 0;
};

class IDemodBackend {
public:
    virtual ~IDemodBackend() = default;
    virtual std::string_view backend_name() const = 0;
    virtual uint64_t target_freq_hz() const = 0;
    virtual Modulation modulation() const = 0;
    virtual float last_rssi_db() const = 0;
    virtual void reset() = 0;
    virtual std::vector<float> process(const std::vector<std::complex<float>>& iq,
                                       uint64_t center_freq_hz,
                                       uint32_t iq_sample_rate_hz) = 0;
};

class IAdsbDecoderBackend {
public:
    virtual ~IAdsbDecoderBackend() = default;
    virtual std::string_view backend_name() const = 0;
    virtual std::vector<AdsbMessage> decode_iq_stream(
        const std::vector<std::complex<float>>& iq,
        double ref_lat = 51.1,
        double ref_lon = 1.3,
        uint32_t sample_rate_hz = 2000000) = 0;
};

// ---- Built-in Adapters (wrap Airwave Log's zero-dep C++20 implementations) ----

class BuiltinFftAdapter final : public IFftBackend {
public:
    explicit BuiltinFftAdapter(std::size_t fft_size = 1024);
    std::string_view backend_name() const override { return "builtin"; }
    std::size_t fft_size() const override { return engine_.fft_size(); }
    SpectrumFrame compute_spectrum(const std::vector<std::complex<float>>& iq,
                                   uint64_t center_freq_hz,
                                   uint32_t sample_rate_hz) override;

private:
    FftEngine engine_;
};

class BuiltinDemodAdapter final : public IDemodBackend {
public:
    BuiltinDemodAdapter(uint64_t target_freq_hz,
                        Modulation mod,
                        uint32_t channel_bw_hz,
                        uint32_t audio_rate_hz = 16000);
    std::string_view backend_name() const override { return "builtin"; }
    uint64_t target_freq_hz() const override { return channel_.target_freq_hz(); }
    Modulation modulation() const override { return channel_.modulation(); }
    float last_rssi_db() const override { return channel_.last_rssi_db(); }
    void reset() override { channel_.reset(); }
    std::vector<float> process(const std::vector<std::complex<float>>& iq,
                               uint64_t center_freq_hz,
                               uint32_t iq_sample_rate_hz) override;

private:
    VfoChannel channel_;
};

class BuiltinAdsbAdapter final : public IAdsbDecoderBackend {
public:
    std::string_view backend_name() const override { return "builtin"; }
    std::vector<AdsbMessage> decode_iq_stream(
        const std::vector<std::complex<float>>& iq,
        double ref_lat = 51.1,
        double ref_lon = 1.3,
        uint32_t sample_rate_hz = 2000000) override;
};

// ---- Factory & Runtime Capability Inspection ----

std::vector<std::string> available_dsp_backends();

std::unique_ptr<IFftBackend> make_fft_backend(
    std::size_t fft_size = 1024,
    std::string_view preferred = "auto");

std::unique_ptr<IDemodBackend> make_demod_backend(
    uint64_t target_freq_hz,
    Modulation mod,
    uint32_t channel_bw_hz,
    uint32_t audio_rate_hz = 16000,
    std::string_view preferred = "auto");

std::unique_ptr<IAdsbDecoderBackend> make_adsb_backend(
    std::string_view preferred = "auto");

}  // namespace airwavelog
