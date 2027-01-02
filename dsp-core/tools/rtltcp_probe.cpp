#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <string>
#include <vector>

#include "airwavelog/demodulator.hpp"
#include "airwavelog/dsp_backend.hpp"
#include "airwavelog/fft_engine.hpp"
#include "airwavelog/iq_source.hpp"
#include "airwavelog/telemetry_decoders.hpp"

using namespace airwavelog;

namespace {

std::string get_arg(int argc, char** argv, const std::string& flag, const std::string& def = "") {
    for (int i = 1; i + 1 < argc; ++i) {
        if (std::string(argv[i]) == flag) return argv[i + 1];
    }
    return def;
}

void write_wav_pcm16(const std::string& path, const std::vector<float>& pcm, uint32_t sr) {
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (!out.is_open()) return;
    const uint32_t data_bytes = static_cast<uint32_t>(pcm.size() * 2);
    const uint32_t riff_size = 36 + data_bytes;
    const uint16_t audio_fmt = 1;
    const uint16_t channels = 1;
    const uint32_t byte_rate = sr * 2;
    const uint16_t block_align = 2;
    const uint16_t bits_per_sample = 16;
    const uint32_t fmt_size = 16;

    out.write("RIFF", 4);
    out.write(reinterpret_cast<const char*>(&riff_size), 4);
    out.write("WAVEfmt ", 8);
    out.write(reinterpret_cast<const char*>(&fmt_size), 4);
    out.write(reinterpret_cast<const char*>(&audio_fmt), 2);
    out.write(reinterpret_cast<const char*>(&channels), 2);
    out.write(reinterpret_cast<const char*>(&sr), 4);
    out.write(reinterpret_cast<const char*>(&byte_rate), 4);
    out.write(reinterpret_cast<const char*>(&block_align), 2);
    out.write(reinterpret_cast<const char*>(&bits_per_sample), 2);
    out.write("data", 4);
    out.write(reinterpret_cast<const char*>(&data_bytes), 4);
    for (float s : pcm) {
        const float c = std::clamp(s, -1.0f, 1.0f);
        const int16_t v = static_cast<int16_t>(std::lround(c * 32767.0f));
        out.write(reinterpret_cast<const char*>(&v), 2);
    }
}

double tone_energy(const std::vector<float>& audio, double sr, double freq_hz) {
    double re = 0.0, im = 0.0;
    const std::size_t skip = std::min<std::size_t>(audio.size() / 4, 200);
    const std::size_t n = audio.size() > skip ? audio.size() - skip : audio.size();
    for (std::size_t i = 0; i < n; ++i) {
        const double ang = 2.0 * 3.14159265358979323846 * freq_hz * static_cast<double>(i) / sr;
        re += static_cast<double>(audio[skip + i]) * std::cos(ang);
        im -= static_cast<double>(audio[skip + i]) * std::sin(ang);
    }
    return n > 0 ? std::hypot(re, im) / static_cast<double>(n) : 0.0;
}

}  // namespace

int main(int argc, char** argv) {
    const std::string host = get_arg(argc, argv, "--host", "127.0.0.1");
    const uint16_t port = static_cast<uint16_t>(std::stoi(get_arg(argc, argv, "--port", "1234")));
    const uint64_t freq_hz = std::stoull(get_arg(argc, argv, "--freq", "156800000"));
    const uint32_t rate_hz = static_cast<uint32_t>(std::stoul(get_arg(argc, argv, "--rate", "2048000")));
    const uint64_t target_hz = std::stoull(get_arg(argc, argv, "--target", std::to_string(freq_hz)));
    const std::string mode = get_arg(argc, argv, "--mode", "spectrum");
    const std::string cal_port_str = get_arg(argc, argv, "--cal-port", "");
    const std::string wav_out = get_arg(argc, argv, "--wav-out", "");

    RtlTcpSource src(host, port);
    if (!src.open()) {
        std::cerr << "Failed to connect to rtl_tcp at " << host << ":" << port << "\n";
        return 2;
    }
    src.set_sample_rate(rate_hz);
    src.set_center_freq(freq_hz);

    // Discard first block to ensure stream reflects updated frequency/rate command.
    IqBlock discard;
    if (!src.read_block(16384, discard)) {
        std::cerr << "Failed to read initial IQ block\n";
        return 3;
    }

    if (mode == "spectrum") {
        IqBlock block;
        if (!src.read_block(4096, block)) return 4;
        auto fft = make_fft_backend(4096, "auto");
        const auto frame = fft->compute_spectrum(block.samples, freq_hz, rate_hz);
        std::size_t peak_bin = 0;
        float peak_db = -999.0f;
        for (std::size_t i = 0; i < frame.power_dbfs.size(); ++i) {
            if (frame.power_dbfs[i] > peak_db) {
                peak_db = frame.power_dbfs[i];
                peak_bin = i;
            }
        }
        const double bin_hz = static_cast<double>(rate_hz) / 4096.0;
        const double start_hz = static_cast<double>(freq_hz) - static_cast<double>(rate_hz) * 0.5;
        const uint64_t peak_freq = static_cast<uint64_t>(start_hz + static_cast<double>(peak_bin) * bin_hz);
        std::cout << "PEAK freq_hz=" << peak_freq << " power_db=" << peak_db << "\n";
        return 0;
    }

    if (mode == "nfm") {
        IqBlock block;
        if (!src.read_block(16384 * 6, block)) return 4;
        auto demod = make_demod_backend(target_hz, Modulation::NFM, 16000, 16000, "auto");
        auto audio = demod->process(block.samples, freq_hz, rate_hz);
        BandpassFilter300_3000 bp(16000.0f);
        bp.process_buffer(audio);
        if (!wav_out.empty()) {
            write_wav_pcm16(wav_out, audio, 16000);
        }
        const double e_900 = tone_energy(audio, 16000.0, 900.0);
        const double e_2500 = tone_energy(audio, 16000.0, 2500.0);
        std::cout << "NFM samples=" << audio.size() << " e900=" << e_900 << " e2500=" << e_2500 << "\n";
        return (e_900 > e_2500 * 3.0) ? 0 : 5;
    }

    if (mode == "closecall") {
        auto fft = make_fft_backend(1024, "auto");
        RfiSpurMask mask(10.0f);
        if (!cal_port_str.empty()) {
            const uint16_t cal_port = static_cast<uint16_t>(std::stoi(cal_port_str));
            RtlTcpSource cal_src(host, cal_port);
            if (!cal_src.open()) return 6;
            cal_src.set_sample_rate(rate_hz);
            cal_src.set_center_freq(freq_hz);
            IqBlock cal_discard;
            cal_src.read_block(16384, cal_discard);
            for (int k = 0; k < 4; ++k) {
                IqBlock cb;
                if (!cal_src.read_block(1024, cb)) break;
                mask.add_calibration_frame(fft->compute_spectrum(cb.samples, freq_hz, rate_hz));
            }
            mask.finalize_calibration();
        }
        std::cout << "MASKED count=" << mask.masked_bins().size();
        for (const auto& b : mask.masked_bins()) std::cout << " " << b.freq_hz;
        std::cout << "\n";

        IqBlock live;
        if (!src.read_block(1024, live)) return 4;
        const auto frame = fft->compute_spectrum(live.samples, freq_hz, rate_hz);
        CloseCallDetector cc(12.0f, 3);
        const auto hits = cc.detect(frame, mask.is_calibrated() ? &mask : nullptr);
        std::cout << "HITS count=" << hits.size();
        for (const auto& h : hits) std::cout << " " << h.freq_hz;
        std::cout << "\n";
        return 0;
    }

    if (mode == "adsb") {
        IqBlock block;
        if (!src.read_block(16384, block)) return 4;
        auto adsb = make_adsb_backend("auto");
        const auto msgs = adsb->decode_iq_stream(block.samples, 52.25, 3.9, rate_hz);
        std::size_t printed = 0;
        for (const auto& msg : msgs) {
            std::cout << "ADSB icao=" << AdsbDecoder::format_icao(msg.icao)
                      << " tc=" << static_cast<int>(msg.type_code);
            if (!msg.callsign.empty()) std::cout << " callsign=" << msg.callsign;
            if (msg.altitude_ft.has_value()) std::cout << " alt_ft=" << *msg.altitude_ft;
            std::cout << "\n";
            ++printed;
        }
        return printed > 0 ? 0 : 7;
    }

    std::cerr << "Unknown mode: " << mode << "\n";
    return 1;
}
