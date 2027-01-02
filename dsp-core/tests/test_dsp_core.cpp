#include <arpa/inet.h>
#include <array>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <iostream>
#include <netinet/in.h>
#include <numbers>
#include <random>
#include <string>
#include <sys/socket.h>
#include <thread>
#include <unistd.h>
#include <vector>

#include "airwavelog/demodulator.hpp"
#include "airwavelog/dsp_backend.hpp"
#include "airwavelog/fft_engine.hpp"
#include "airwavelog/geofence.hpp"
#include "airwavelog/iq_source.hpp"
#include "airwavelog/pipeline.hpp"
#include "airwavelog/scanner.hpp"
#include "airwavelog/telemetry_decoders.hpp"

using namespace airwavelog;

namespace {

int g_failures = 0;

#define CHECK(cond, msg)                                                                   \
    do {                                                                                   \
        if (!(cond)) {                                                                     \
            std::cerr << "[FAIL] " << __func__ << ": " << (msg) << " (" #cond ")\n";       \
            ++g_failures;                                                                  \
            return;                                                                        \
        }                                                                                  \
    } while (0)

double measure_tone_energy(const std::vector<float>& audio, double sample_rate, double tone_hz) {
    // Goertzel-style single-frequency DFT magnitude normalized by length.
    double re = 0.0;
    double im = 0.0;
    const std::size_t skip = std::min<std::size_t>(audio.size() / 4, 200);
    const std::size_t n = audio.size() > skip ? audio.size() - skip : audio.size();
    for (std::size_t i = 0; i < n; ++i) {
        const double ang = 2.0 * std::numbers::pi * tone_hz * static_cast<double>(i) / sample_rate;
        re += static_cast<double>(audio[skip + i]) * std::cos(ang);
        im -= static_cast<double>(audio[skip + i]) * std::sin(ang);
    }
    return n > 0 ? std::hypot(re, im) / static_cast<double>(n) : 0.0;
}

void test_fft_frequency_bin_accuracy() {
    constexpr std::size_t kN = 1024;
    constexpr uint32_t kRate = 1024000;
    constexpr uint64_t kCenter = 145000000;
    constexpr double kOffsetHz = 128000.0;

    std::vector<std::complex<float>> samples(kN);
    for (std::size_t i = 0; i < kN; ++i) {
        const double ang = 2.0 * std::numbers::pi * kOffsetHz * static_cast<double>(i) / kRate;
        samples[i] = {0.5f * static_cast<float>(std::cos(ang)),
                      0.5f * static_cast<float>(std::sin(ang))};
    }

    FftEngine fft(kN);
    const SpectrumFrame frame = fft.compute_spectrum(samples, kCenter, kRate);
    std::size_t peak_bin = 0;
    float peak_val = -999.0f;
    for (std::size_t i = 0; i < frame.power_dbfs.size(); ++i) {
        if (frame.power_dbfs[i] > peak_val) {
            peak_val = frame.power_dbfs[i];
            peak_bin = i;
        }
    }
    // Bin width = 1000 Hz; DC at 512, +128 kHz at 640.
    CHECK(peak_bin == 640, "Expected peak bin at 640 for +128 kHz tone");
    CHECK(peak_val > -10.0f, "Expected strong peak power in dBFS");
}

void test_rfi_mask_and_close_call_detector() {
    SpectrumFrame baseline;
    baseline.center_freq_hz = 446100000;
    baseline.sample_rate_hz = 2048000;
    baseline.power_dbfs.assign(1024, -90.0f);
    // Vehicle inverter spur at bin 200.
    baseline.power_dbfs[200] = -55.0f;
    baseline.power_dbfs[201] = -56.0f;

    RfiSpurMask mask(10.0f);
    for (int i = 0; i < 4; ++i) {
        mask.add_calibration_frame(baseline);
    }
    mask.finalize_calibration();
    CHECK(mask.is_calibrated(), "Mask should be calibrated");
    CHECK(!mask.masked_bins().empty(), "Expected inverter spur to be masked");

    // Live frame has the same inverter spur + a real desert signal at bin 750.
    SpectrumFrame live = baseline;
    live.power_dbfs[750] = -48.0f;
    live.power_dbfs[751] = -50.0f;

    CloseCallDetector detector(12.0f, 2);
    const auto hits = detector.detect(live, &mask);
    CHECK(hits.size() == 1, "Expected exactly 1 unmasked Close Call hit");
    const uint64_t expected_freq = 446100000ULL - 1024000ULL + 750ULL * 2000ULL;
    const uint64_t diff = hits[0].freq_hz > expected_freq ? (hits[0].freq_hz - expected_freq)
                                                          : (expected_freq - hits[0].freq_hz);
    CHECK(diff <= 4000, "Detected Close Call frequency should match bin 750");
}

void test_adc_overload_monitor() {
    AdcOverloadMonitor mon(0.98f, 0.01f);
    std::vector<std::complex<float>> clean(1000, {0.2f, -0.2f});
    mon.observe(clean);
    CHECK(!mon.is_overloaded(), "Clean signal should not trigger overload");

    std::vector<std::complex<float>> clipped(1000, {0.2f, 0.1f});
    for (std::size_t i = 0; i < 20; ++i) {
        clipped[i] = {0.99f, 0.1f};
    }
    mon.observe(clipped);
    CHECK(mon.is_overloaded(), "2% rail clipping should trigger overload");
}

void test_vfo_am_demodulation() {
    constexpr uint32_t kIqRate = 1024000;
    constexpr uint32_t kAudioRate = 16000;
    constexpr uint64_t kCenter = 124000000;
    constexpr uint64_t kTarget = 124250000;  // +250 kHz offset
    constexpr double kOffset = 250000.0;
    constexpr double kToneHz = 1000.0;
    constexpr std::size_t kSamples = 102400;  // 100 ms

    std::vector<std::complex<float>> iq(kSamples);
    for (std::size_t i = 0; i < kSamples; ++i) {
        const double t = static_cast<double>(i) / kIqRate;
        const double mod = 0.5 * (1.0 + 0.8 * std::sin(2.0 * std::numbers::pi * kToneHz * t));
        const double ang = 2.0 * std::numbers::pi * kOffset * t;
        iq[i] = {static_cast<float>(mod * std::cos(ang)),
                 static_cast<float>(mod * std::sin(ang))};
    }

    VfoChannel vfo(kTarget, Modulation::AM, 25000, kAudioRate);
    std::vector<float> audio = vfo.process(iq, kCenter, kIqRate);
    BandpassFilter300_3000 bp(static_cast<float>(kAudioRate));
    bp.process_buffer(audio);

    const double e_1k = measure_tone_energy(audio, kAudioRate, 1000.0);
    const double e_2k = measure_tone_energy(audio, kAudioRate, 2000.0);
    CHECK(audio.size() >= 1500, "Expected ~1600 audio samples");
    CHECK(e_1k > e_2k * 4.0, "Recovered AM audio should dominate at 1 kHz");
}

void test_vfo_nfm_demodulation() {
    constexpr uint32_t kIqRate = 1024000;
    constexpr uint32_t kAudioRate = 16000;
    constexpr uint64_t kCenter = 156800000;
    constexpr uint64_t kTarget = 156620000;  // -180 kHz offset
    constexpr double kOffset = -180000.0;
    constexpr double kToneHz = 1000.0;
    constexpr double kDevHz = 3000.0;
    constexpr std::size_t kSamples = 102400;  // 100 ms

    std::vector<std::complex<float>> iq(kSamples);
    double fm_phase = 0.0;
    for (std::size_t i = 0; i < kSamples; ++i) {
        const double t = static_cast<double>(i) / kIqRate;
        const double inst_freq = kOffset + kDevHz * std::sin(2.0 * std::numbers::pi * kToneHz * t);
        fm_phase += 2.0 * std::numbers::pi * inst_freq / kIqRate;
        iq[i] = {0.6f * static_cast<float>(std::cos(fm_phase)),
                 0.6f * static_cast<float>(std::sin(fm_phase))};
    }

    VfoChannel vfo(kTarget, Modulation::NFM, 12500, kAudioRate);
    std::vector<float> audio = vfo.process(iq, kCenter, kIqRate);
    BandpassFilter300_3000 bp(static_cast<float>(kAudioRate));
    bp.process_buffer(audio);

    const double e_1k = measure_tone_energy(audio, kAudioRate, 1000.0);
    const double e_3k = measure_tone_energy(audio, kAudioRate, 3000.0);
    CHECK(audio.size() >= 1500, "Expected ~1600 audio samples");
    CHECK(e_1k > e_3k * 4.0, "Recovered NFM audio should dominate at 1 kHz");
}

void test_preroll_audio_buffer() {
    PreRollAudioBuffer pre(8000);  // 500 ms @ 16 kHz
    std::vector<float> chunk(10000);
    for (std::size_t i = 0; i < chunk.size(); ++i) {
        chunk[i] = static_cast<float>(i);
    }
    pre.push(chunk);
    CHECK(pre.size() == 8000, "Buffer should cap at 8000 samples");
    const auto drained = pre.drain_preroll();
    CHECK(drained.size() == 8000, "Drained size should be 8000");
    CHECK(drained.front() == 2000.0f, "Oldest retained sample should be 2000");
    CHECK(drained.back() == 9999.0f, "Newest retained sample should be 9999");
    CHECK(pre.size() == 0, "Buffer should be empty after drain");
}

void test_park_window_planner() {
    std::vector<ScanChannel> channels = {
        {"mar-16", 156800000, Modulation::NFM, 16000, true, "Marine Ch 16"},
        {"mar-06", 156300000, Modulation::NFM, 16000, false, "Marine Ch 06"},
        {"mar-67", 156375000, Modulation::NFM, 16000, true, "Marine Ch 67"},
        {"mar-72", 156625000, Modulation::NFM, 16000, false, "Marine Ch 72"},
        {"air-118", 118500000, Modulation::AM, 25000, false, "Heathrow TWR"},
        {"air-119", 119700000, Modulation::AM, 25000, false, "Approach"},
        {"air-124", 124600000, Modulation::AM, 25000, false, "London Info"},
        {"pmr-08", 446093750, Modulation::NFM, 12500, false, "PMR446 Ch 8"},
    };
    ParkWindowPlanner planner(2048000, 2000000);
    const auto windows = planner.plan(channels);
    CHECK(windows.size() == 4, "Expected 4 windows: 2 airband, 1 marine, 1 PMR446");
    CHECK(windows[2].channels.size() == 4 && windows[2].contains_priority,
          "All 4 marine channels should pack into 1 priority window");
    const auto sched = planner.build_schedule(windows);
    CHECK(sched.size() >= 6, "Schedule should interleave priority peeks");
    CHECK(windows[sched[0]].contains_priority, "Schedule should start with priority window");
}

void test_file_iq_source_cu8_roundtrip() {
    const std::string path = (std::filesystem::temp_directory_path() / "airwave_test.cu8").string();
    std::vector<std::complex<float>> samples = {
        {0.0f, 0.0f}, {0.5f, -0.5f}, {-1.0f, 1.0f}, {0.25f, 0.75f}};
    FileIqSource::write_cu8_file(path, samples);

    FileIqSource src(path, false);
    CHECK(src.open(), "Should open written .cu8 file");
    src.set_center_freq(446093750);
    src.set_sample_rate(2048000);
    IqBlock block;
    CHECK(src.read_block(4, block), "Should read 4 IQ samples");
    CHECK(block.samples.size() == 4, "Sample count mismatch");
    CHECK(std::fabs(block.samples[1].real() - 0.5f) < 0.02f, "I quantization error too high");
    CHECK(std::fabs(block.samples[1].imag() - (-0.5f)) < 0.02f, "Q quantization error too high");
    CHECK(std::fabs(block.samples[2].real() - (-1.0f)) < 0.02f, "Min rail mismatch");
    src.close();
    std::filesystem::remove(path);
}

void write_bits_be(std::vector<uint8_t>& bits, std::size_t start, std::size_t len, uint64_t value) {
    for (std::size_t i = 0; i < len; ++i) {
        bits[start + len - 1 - i] = static_cast<uint8_t>((value >> i) & 1U);
    }
}

void test_adsb_df17_decoders() {
    // Real standard Mode-S DF17 callsign frame: ICAO 4840D6, callsign KLM1023
    std::array<uint8_t, 14> id_frame = {
        0x8D, 0x48, 0x40, 0xD6, 0x20, 0x2C, 0xC3, 0x71, 0xC3, 0x2C, 0xE0, 0x57, 0x60, 0x98};
    CHECK(AdsbDecoder::verify_crc24(id_frame), "KLM1023 frame CRC-24 should pass");
    const auto id_msg = AdsbDecoder::decode_df17(id_frame);
    CHECK(id_msg.has_value(), "Should decode DF17 callsign message");
    CHECK(AdsbDecoder::format_icao(id_msg->icao) == "4840D6", "ICAO should be 4840D6");
    CHECK(id_msg->callsign == "KLM1023", "Callsign should be KLM1023");

    // Standard DF17 airborne position frame (TC=11, even): ICAO 40621D, 38000 ft near UK
    std::array<uint8_t, 14> pos_frame = {
        0x8D, 0x40, 0x62, 0x1D, 0x58, 0xC3, 0x82, 0xD6, 0x90, 0xC8, 0xAC, 0x28, 0x63, 0xA7};
    CHECK(AdsbDecoder::verify_crc24(pos_frame), "Position frame CRC-24 should pass");
    const auto pos_msg = AdsbDecoder::decode_df17(pos_frame, 52.25, 3.9);
    CHECK(pos_msg.has_value() && pos_msg->altitude_ft.has_value(), "Should decode altitude");
    CHECK(*pos_msg->altitude_ft == 38000, "Expected altitude 38000 ft");
    CHECK(pos_msg->lat.has_value() && std::fabs(*pos_msg->lat - 52.257) < 0.1,
          "Local CPR lat should be near 52.257");
    CHECK(pos_msg->lon.has_value() && std::fabs(*pos_msg->lon - 3.919) < 0.1,
          "Local CPR lon should be near 3.919");

    // Construct DF17 TC=19 velocity frame and verify CRC + groundspeed/heading
    std::array<uint8_t, 14> vel_frame{};
    vel_frame[0] = 0x8D;
    vel_frame[1] = 0x40;
    vel_frame[2] = 0x09;
    vel_frame[3] = 0x3E;
    vel_frame[4] = (19U << 3) | 1U;  // TC 19 subtype 1
    // EW: West (1), vel = 101 => -100 kt; NS: North (0), vel = 101 => +100 kt
    vel_frame[5] = static_cast<uint8_t>((1U << 2) | (101U >> 8));
    vel_frame[6] = static_cast<uint8_t>(101U & 0xFFU);
    vel_frame[7] = static_cast<uint8_t>(101U >> 3);
    vel_frame[8] = static_cast<uint8_t>(((101U & 0x07U) << 5) | (0U << 3));
    const uint32_t crc = AdsbDecoder::crc24(vel_frame.data(), 11);
    vel_frame[11] = static_cast<uint8_t>((crc >> 16) & 0xFFU);
    vel_frame[12] = static_cast<uint8_t>((crc >> 8) & 0xFFU);
    vel_frame[13] = static_cast<uint8_t>(crc & 0xFFU);
    const auto vel_msg = AdsbDecoder::decode_df17(vel_frame);
    CHECK(vel_msg.has_value() && vel_msg->groundspeed_kt.has_value(), "Should decode velocity");
    CHECK(std::fabs(*vel_msg->groundspeed_kt - 141.42) < 1.0, "Expected ~141 kt groundspeed");
    CHECK(std::fabs(*vel_msg->heading_deg - 315.0) < 1.0, "Expected 315 deg heading (NW)");
}

void test_aprs_ax25_decoder() {
    auto encode_addr = [](std::vector<uint8_t>& out, const std::string& call, int ssid, bool last) {
        std::string padded = call;
        while (padded.size() < 6) padded.push_back(' ');
        for (int i = 0; i < 6; ++i) out.push_back(static_cast<uint8_t>(padded[i] << 1));
        out.push_back(static_cast<uint8_t>(((ssid & 0x0F) << 1) | 0x60 | (last ? 1 : 0)));
    };

    std::vector<uint8_t> body;
    encode_addr(body, "APRS", 0, false);
    encode_addr(body, "CN8XX", 9, true);
    body.push_back(0x03);  // UI Control
    body.push_back(0xF0);  // No layer 3 PID
    const std::string info = "!3106.14N/00400.71W>Overland Land Cruiser";
    body.insert(body.end(), info.begin(), info.end());
    const auto frame = AprsDecoder::append_fcs(body);

    const auto pkt = AprsDecoder::decode_ax25_frame(frame);
    CHECK(pkt.has_value(), "Valid AX.25 APRS frame should decode");
    CHECK(pkt->source_callsign == "CN8XX-9", "Expected source CN8XX-9");
    CHECK(pkt->dest_callsign == "APRS", "Expected dest APRS");
    CHECK(pkt->lat.has_value() && std::fabs(*pkt->lat - 31.1023) < 0.01, "Expected Merzouga lat");
    CHECK(pkt->lon.has_value() && std::fabs(*pkt->lon - (-4.0118)) < 0.01, "Expected Merzouga lon");
    CHECK(pkt->comment == "Overland Land Cruiser", "Comment should match");

    // Corrupt a byte and verify FCS rejects it.
    auto bad = frame;
    bad[5] ^= 0xFF;
    CHECK(!AprsDecoder::decode_ax25_frame(bad).has_value(), "Corrupted frame must fail FCS");
}

void test_ais_6bit_class_a_decoder() {
    std::vector<uint8_t> bits(168, 0);
    write_bits_be(bits, 0, 6, 1);            // Msg type 1 (Class A)
    write_bits_be(bits, 8, 30, 235009812);   // MMSI
    write_bits_be(bits, 38, 4, 0);           // Under way using engine
    write_bits_be(bits, 50, 10, 145);        // 14.5 knots
    // lon = +1.3850 deg -> 831000 (1/10000 min)
    write_bits_be(bits, 61, 28, static_cast<uint64_t>(831000));
    // lat = +51.0920 deg -> 30655200 (1/10000 min)
    write_bits_be(bits, 89, 27, static_cast<uint64_t>(30655200));
    write_bits_be(bits, 116, 12, 2150);      // 215.0 deg COG

    const std::string payload = AisDecoder::encode_6bit_payload(bits);
    const auto rep = AisDecoder::decode_6bit_payload(payload, 0);
    CHECK(rep.has_value(), "AIS Class A payload should decode");
    CHECK(rep->message_type == 1, "Expected msg type 1");
    CHECK(rep->mmsi == 235009812, "MMSI mismatch");
    CHECK(std::fabs(rep->sog_knots - 14.5) < 0.05, "SOG mismatch");
    CHECK(std::fabs(rep->cog_deg - 215.0) < 0.1, "COG mismatch");
    CHECK(rep->lon.has_value() && std::fabs(*rep->lon - 1.3850) < 0.001, "Lon mismatch");
    CHECK(rep->lat.has_value() && std::fabs(*rep->lat - 51.0920) < 0.001, "Lat mismatch");
    CHECK(!AisDecoder::decode_6bit_payload(payload, 6).has_value(), "AIS fill_bits > 5 must fail");
    std::string bad_x = payload;
    bad_x[4] = 'X';
    CHECK(!AisDecoder::decode_6bit_payload(bad_x, 0).has_value(), "AIS 'X' armor char must fail");
    std::string bad_u = payload;
    bad_u[4] = '_';
    CHECK(!AisDecoder::decode_6bit_payload(bad_u, 0).has_value(), "AIS '_' armor char must fail");
}

void test_digital_buzz_classifier() {
    DigitalBuzzClassifier clf;
    // Flat broadband white noise (simulating encrypted TETRA/digital buzz)
    std::mt19937 rng(42);
    std::uniform_real_distribution<float> dist(-0.6f, 0.6f);
    std::vector<float> buzz(8000);
    for (float& s : buzz) s = dist(rng);
    const auto buzz_res = clf.classify(buzz);
    CHECK(buzz_res.is_digital_buzz, "Flat broadband constant-envelope noise should be flagged as buzz");

    // Modulated human-voice-like signal (low-frequency amplitude envelope + pitch)
    std::vector<float> voice(8000);
    for (std::size_t i = 0; i < voice.size(); ++i) {
        const double t = static_cast<double>(i) / 16000.0;
        const double env = 0.5 + 0.48 * std::sin(2.0 * std::numbers::pi * 4.0 * t);
        voice[i] = static_cast<float>(env * std::sin(2.0 * std::numbers::pi * 420.0 * t));
    }
    const auto voice_res = clf.classify(voice);
    CHECK(!voice_res.is_digital_buzz, "Modulated voice-like signal must not be skipped as buzz");
}

void test_multi_vfo_voice_pipeline() {
    ParkWindow win;
    win.center_freq_hz = 156500000;
    win.sample_rate_hz = 1024000;
    win.usable_bw_hz = 900000;
    win.channels = {
        {"am-ch", 156700000, Modulation::AM, 25000, false, "AM Test"},
        {"fm-ch", 156300000, Modulation::NFM, 16000, true, "FM Test"},
    };
    VoicePipelineConfig cfg;
    cfg.audio_rate_hz = 16000;
    cfg.squelch_rms_threshold = 0.04f;
    cfg.pre_roll_ms = 250;
    cfg.hangover_ms = 100;
    cfg.min_utterance_ms = 150;
    cfg.skip_digital_buzz = true;

    VoicePipeline pipe(win, cfg);
    CHECK(pipe.channel_count() == 2, "Expected 2 parallel VFO channels");

    // Build 3 blocks: silence -> active dual carriers -> silence
    constexpr std::size_t kBlockSamples = 204800;  // 200 ms @ 1.024 MSPS
    IqBlock silence;
    silence.center_freq_hz = win.center_freq_hz;
    silence.sample_rate_hz = win.sample_rate_hz;
    silence.samples.assign(kBlockSamples, {0.0f, 0.0f});

    IqBlock active;
    active.center_freq_hz = win.center_freq_hz;
    active.sample_rate_hz = win.sample_rate_hz;
    active.samples.resize(kBlockSamples);
    double fm_phase = 0.0;
    for (std::size_t i = 0; i < kBlockSamples; ++i) {
        const double t = static_cast<double>(i) / win.sample_rate_hz;
        const double env = 0.5 + 0.45 * std::sin(2.0 * std::numbers::pi * 6.0 * t);
        const double am_mod = 0.4 * (1.0 + 0.8 * env * std::sin(2.0 * std::numbers::pi * 700.0 * t));
        const double am_ang = 2.0 * std::numbers::pi * 200000.0 * t;
        const std::complex<double> am_sig{am_mod * std::cos(am_ang), am_mod * std::sin(am_ang)};

        const double fm_freq = -200000.0 + 3000.0 * env * std::sin(2.0 * std::numbers::pi * 800.0 * t);
        fm_phase += 2.0 * std::numbers::pi * fm_freq / win.sample_rate_hz;
        const std::complex<double> fm_sig{0.4 * std::cos(fm_phase), 0.4 * std::sin(fm_phase)};
        active.samples[i] = {static_cast<float>(am_sig.real() + fm_sig.real()),
                             static_cast<float>(am_sig.imag() + fm_sig.imag())};
    }

    std::vector<CapturedUtterance> captured;
    auto cb = [&](const CapturedUtterance& u) { captured.push_back(u); };
    pipe.process_iq_block(silence, cb);
    pipe.process_iq_block(active, cb);
    pipe.process_iq_block(active, cb);
    pipe.process_iq_block(silence, cb);
    pipe.flush(cb);

    CHECK(captured.size() >= 1, "Expected at least 1 utterance captured from simultaneous VFOs");
    CHECK(captured[0].duration_ms >= 350, "Utterance should include pre-roll lookback audio");
}

void test_rtl_tcp_source_loopback() {
    int srv_fd = ::socket(AF_INET, SOCK_STREAM, 0);
    CHECK(srv_fd >= 0, "Failed to create loopback socket");
    int opt = 1;
    ::setsockopt(srv_fd, SOL_SOCKET, SO_REUSEADDR, &opt, sizeof(opt));

    sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    addr.sin_port = 0;
    CHECK(::bind(srv_fd, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) == 0, "bind failed");
    socklen_t len = sizeof(addr);
    CHECK(::getsockname(srv_fd, reinterpret_cast<sockaddr*>(&addr), &len) == 0, "getsockname failed");
    const uint16_t port = ntohs(addr.sin_port);
    CHECK(::listen(srv_fd, 1) == 0, "listen failed");

    bool server_ok = false;
    uint32_t received_freq = 0;
    std::thread server([&]() {
        int cli = ::accept(srv_fd, nullptr, nullptr);
        if (cli < 0) return;
        // Send 12-byte RTL0 header (tuner_type=5 R820T, gain_count=29)
        uint8_t hdr[12] = {'R', 'T', 'L', '0', 0, 0, 0, 5, 0, 0, 0, 29};
        if (::send(cli, hdr, sizeof(hdr), 0) != 12) {
            ::close(cli);
            return;
        }
        // Receive 5-byte set_center_freq command
        uint8_t cmd[5]{};
        if (::recv(cli, cmd, sizeof(cmd), MSG_WAITALL) == 5 && cmd[0] == 0x01) {
            uint32_t be = 0;
            std::memcpy(&be, cmd + 1, 4);
            received_freq = ntohl(be);
        }
        // Send 8 IQ samples (16 bytes)
        uint8_t iq[16];
        for (int i = 0; i < 8; ++i) {
            iq[i * 2] = 191;      // ~ +0.5
            iq[i * 2 + 1] = 64;   // ~ -0.5
        }
        server_ok = (::send(cli, iq, sizeof(iq), 0) == 16);
        ::close(cli);
    });

    RtlTcpSource src("127.0.0.1", port);
    CHECK(src.open(), "RtlTcpSource should connect and parse RTL0 header");
    CHECK(src.header().tuner_type == 5 && src.header().gain_count == 29, "RTL0 header mismatch");
    CHECK(src.set_center_freq(156800000), "set_center_freq should send 5-byte frame");
    IqBlock block;
    CHECK(src.read_block(8, block), "read_block should read 8 IQ samples");
    src.close();
    server.join();
    ::close(srv_fd);

    CHECK(server_ok, "Mock rtl_tcp server send failed");
    CHECK(received_freq == 156800000, "Mock server should receive 156.800 MHz command");
    CHECK(block.samples.size() == 8, "Expected 8 samples");
    CHECK(std::fabs(block.samples[0].real() - 0.5f) < 0.03f, "I sample mismatch");
    CHECK(std::fabs(block.samples[0].imag() - (-0.5f)) < 0.03f, "Q sample mismatch");
}

void test_geofence_selector_regions() {
    const auto lon = GeofenceSelector::classify(51.5074, -0.1278);
    CHECK(lon.region == RegionCode::UK && lon.hint == OperatingProfileHint::CITY,
          "London should classify as UK / CITY");
    const auto dover = GeofenceSelector::classify(51.1279, 1.3134);
    CHECK(dover.region == RegionCode::UK && dover.hint == OperatingProfileHint::COASTAL,
          "Dover should classify as UK / COASTAL");
    const auto gib = GeofenceSelector::classify(36.1408, -5.3536);
    CHECK(gib.region == RegionCode::GIBRALTAR_STRAIT && gib.region_tag == "EU",
          "Gibraltar should classify as GIBRALTAR_STRAIT");
    const auto merz = GeofenceSelector::classify(31.1024, -4.0118);
    CHECK(merz.region == RegionCode::NAFRICA && merz.hint == OperatingProfileHint::DESERT,
          "Merzouga should classify as NAFRICA / DESERT");
}

void test_ctcss_goertzel_detector() {
    // Mix 88.5 Hz CTCSS tone under 1 kHz voice tone @ 16 kHz.
    std::vector<float> audio(8000);  // 500 ms
    for (std::size_t i = 0; i < audio.size(); ++i) {
        const double t = static_cast<double>(i) / 16000.0;
        audio[i] = static_cast<float>(0.25 * std::sin(2.0 * std::numbers::pi * 88.5 * t) +
                                      0.55 * std::sin(2.0 * std::numbers::pi * 1000.0 * t));
    }
    const auto res = CtcssDetector::detect(audio, 16000.0f, 4.0f);
    CHECK(res.detected, "Should detect 88.5 Hz CTCSS tone under speech");
    CHECK(std::fabs(res.tone_hz - 88.5f) < 0.2f, "Expected 88.5 Hz tone lock");

    // Speech only without sub-audible tone should not lock.
    std::vector<float> no_pl(8000);
    for (std::size_t i = 0; i < no_pl.size(); ++i) {
        const double t = static_cast<double>(i) / 16000.0;
        no_pl[i] = static_cast<float>(0.55 * std::sin(2.0 * std::numbers::pi * 1000.0 * t));
    }
    const auto miss = CtcssDetector::detect(no_pl, 16000.0f, 4.0f);
    CHECK(!miss.detected, "Pure 1 kHz audio without CTCSS must not falsely lock");
}

void test_tpms_ook_burst_detector() {
    std::vector<float> env(400, 0.02f);
    // Emit a short Manchester-like OOK burst between samples 80..159
    for (std::size_t i = 80; i < 160; ++i) {
        env[i] = ((i / 4) % 2 == 0) ? 0.72f : 0.05f;
    }
    const auto bursts = TpmsBurstDetector::detect_bursts(env, 0.25f, 32, 12);
    CHECK(bursts.size() == 1, "Expected 1 TPMS OOK burst");
    CHECK(bursts[0].sample_offset == 80, "Burst should start at sample 80");
    CHECK(bursts[0].length_samples >= 60, "Burst length should capture entire packet");
    CHECK(bursts[0].sensor_fingerprint.size() == 8, "Fingerprint should be 8 hex chars");
}

void test_file_iq_source_looping() {
    std::vector<std::complex<float>> samples = {{0.1f, 0.2f}, {0.3f, 0.4f}, {0.5f, 0.6f}};
    FileIqSource src(samples, 156800000, 2048000, /*loop=*/true);
    CHECK(src.open(), "Synthetic FileIqSource should open");
    IqBlock block;
    CHECK(src.read_block(7, block), "Looped read should fill 7 samples");
    CHECK(block.samples.size() == 7, "Expected 7 looped samples");
    CHECK(std::fabs(block.samples[3].real() - 0.1f) < 1e-5f, "Sample 3 should wrap to 0");
    CHECK(std::fabs(block.samples[6].real() - 0.1f) < 1e-5f, "Sample 6 should wrap to 0");
}

void test_dsp_backend_abstractions() {
    const auto backends = available_dsp_backends();
    CHECK(!backends.empty(), "At least one DSP backend must be available");
    bool has_builtin = false;
    for (const auto& b : backends) {
        if (b == "builtin") has_builtin = true;
    }
    CHECK(has_builtin, "Built-in fallback DSP backend must always be listed");

    // Fallback cleanly when requesting an unavailable backend name.
    auto fft = make_fft_backend(1024, "nonexistent-backend");
    CHECK(fft && fft->backend_name() == "builtin" && fft->fft_size() == 1024,
          "FFT factory should fall back cleanly to builtin");
    std::vector<std::complex<float>> iq(1024, {0.2f, 0.0f});
    const auto frame = fft->compute_spectrum(iq, 156800000, 2048000);
    CHECK(frame.power_dbfs.size() == 1024, "FFT backend output size mismatch");

    auto demod = make_demod_backend(156800000, Modulation::NFM, 12500, 16000, "auto");
    CHECK(demod && demod->target_freq_hz() == 156800000 && demod->modulation() == Modulation::NFM,
          "Demod backend factory metadata mismatch");
    const auto pcm = demod->process(iq, 156800000, 2048000);
    CHECK(!pcm.empty(), "Demod backend should produce audio samples");

    auto adsb_builtin = make_adsb_backend("builtin");
    CHECK(adsb_builtin && adsb_builtin->backend_name() == "builtin",
          "Explicit builtin ADS-B backend mismatch");

    auto adsb = make_adsb_backend("auto");
    CHECK(adsb && (adsb->backend_name() == "rust-rf" || adsb->backend_name() == "builtin"),
          "ADS-B backend factory mismatch");
    const auto msgs = adsb->decode_iq_stream(iq);
    CHECK(msgs.empty(), "DC signal should not produce false ADS-B frames");

    // Feed real KLM1023 Mode-S DF17 frame through active IAdsbDecoderBackend (rust-rf when linked).
    const std::array<uint8_t, 14> klm = {
        0x8D, 0x48, 0x40, 0xD6, 0x20, 0x2C, 0xC3, 0x71, 0xC3, 0x2C, 0xE0, 0x57, 0x60, 0x98};
    std::vector<std::complex<float>> adsb_iq(1024, {0.0f, 0.0f});
    const std::size_t off = 100;
    for (std::size_t p : {std::size_t{0}, std::size_t{2}, std::size_t{7}, std::size_t{9}}) {
        adsb_iq[off + p] = {0.85f, 0.0f};
    }
    for (std::size_t b = 0; b < 112; ++b) {
        const uint8_t bit = (klm[b / 8] >> (7 - (b % 8))) & 1;
        adsb_iq[off + 16 + b * 2 + (bit ? 0 : 1)] = {0.85f, 0.0f};
    }
    const auto decoded = adsb->decode_iq_stream(adsb_iq);
    CHECK(decoded.size() == 1 && decoded[0].icao == 0x4840D6 && decoded[0].callsign == "KLM1023",
          "Active ADS-B backend failed to decode KLM1023");
}

void test_vfo_wfm_and_adjacent_rejection() {
    constexpr uint32_t kIqRate = 1024000;
    constexpr uint32_t kAudioRate = 16000;
    constexpr uint64_t kCenter = 98000000;
    constexpr double kDevHz = 50000.0;
    constexpr double kToneHz = 1000.0;
    constexpr std::size_t kSamples = 102400;  // 100 ms

    std::vector<std::complex<float>> iq(kSamples);
    double fm_phase = 0.0;
    for (std::size_t i = 0; i < kSamples; ++i) {
        const double t = static_cast<double>(i) / kIqRate;
        const double inst_freq = kDevHz * std::sin(2.0 * std::numbers::pi * kToneHz * t);
        fm_phase += 2.0 * std::numbers::pi * inst_freq / kIqRate;
        iq[i] = {0.5f * static_cast<float>(std::cos(fm_phase)),
                 0.5f * static_cast<float>(std::sin(fm_phase))};
    }

    VfoChannel wfm(kCenter, Modulation::WFM, 200000, kAudioRate);
    auto audio = wfm.process(iq, kCenter, kIqRate);
    CHECK(audio.size() >= 1500, "Expected ~1600 WFM audio samples");
    const double e_1k = measure_tone_energy(audio, kAudioRate, 1000.0);
    const double e_3k = measure_tone_energy(audio, kAudioRate, 3000.0);
    CHECK(e_1k > e_3k * 4.0, "WFM demod should recover 1 kHz modulation cleanly");

    // Adjacent-channel interferer at +25 kHz outside a 12.5 kHz NFM channel must be strongly attenuated.
    std::vector<std::complex<float>> adj(kSamples);
    for (std::size_t i = 0; i < kSamples; ++i) {
        const double t = static_cast<double>(i) / kIqRate;
        const double ang = 2.0 * std::numbers::pi * 25000.0 * t;
        adj[i] = {0.5f * static_cast<float>(std::cos(ang)),
                  0.5f * static_cast<float>(std::sin(ang))};
    }
    VfoChannel nfm_on(156800000, Modulation::NFM, 12500, kAudioRate);
    (void)nfm_on.process(adj, 156800000, kIqRate);
    CHECK(nfm_on.last_rssi_db() < -20.0f, "FIR channel filter should reject +25 kHz adjacent carrier");
}

void test_adsb_resample_from_2048k() {
    const std::array<uint8_t, 14> klm = {
        0x8D, 0x48, 0x40, 0xD6, 0x20, 0x2C, 0xC3, 0x71, 0xC3, 0x2C, 0xE0, 0x57, 0x60, 0x98};
    // Synthesize frame directly at 2.048 MSPS using zero-order pulse shaping.
    constexpr double kSrcRate = 2048000.0;
    constexpr std::size_t kLen = 1024;
    std::vector<std::complex<float>> iq(kLen, {0.0f, 0.0f});
    const double t0 = 50.0e-6;
    auto pulse = [&](double start_us, double dur_us) {
        const double t_start = t0 + start_us * 1e-6;
        const double t_end = t_start + dur_us * 1e-6;
        for (std::size_t i = 0; i < kLen; ++i) {
            const double t = (static_cast<double>(i) + 0.5) / kSrcRate;
            if (t >= t_start && t < t_end) {
                iq[i] = {0.85f, 0.0f};
            }
        }
    };
    pulse(0.0, 0.5);
    pulse(1.0, 0.5);
    pulse(3.5, 0.5);
    pulse(4.5, 0.5);
    for (std::size_t b = 0; b < 112; ++b) {
        const uint8_t bit = (klm[b / 8] >> (7 - (b % 8))) & 1;
        pulse(8.0 + static_cast<double>(b) + (bit ? 0.0 : 0.5), 0.5);
    }

    auto adsb = make_adsb_backend("auto");
    const auto msgs = adsb->decode_iq_stream(iq, 52.25, 3.9, 2048000);
    CHECK(msgs.size() == 1 && msgs[0].icao == 0x4840D6 && msgs[0].callsign == "KLM1023",
          "Resampled 2.048 MSPS ADS-B decode should recover KLM1023");
}

void test_pipeline_carrier_squelch_and_buzz_slice() {
    ParkWindow win;
    win.center_freq_hz = 156500000;
    win.sample_rate_hz = 1024000;
    win.usable_bw_hz = 900000;
    win.channels = {{"fm-ch", 156500000, Modulation::NFM, 12500, true, "FM Ch"}};

    VoicePipelineConfig cfg;
    cfg.audio_rate_hz = 16000;
    cfg.squelch_rms_threshold = 0.01f;
    cfg.carrier_squelch_db = -30.0f;
    cfg.pre_roll_ms = 200;
    cfg.hangover_ms = 100;
    cfg.min_utterance_ms = 150;
    cfg.skip_digital_buzz = true;

    VoicePipeline pipe(win, cfg);
    IqBlock weak;
    weak.center_freq_hz = win.center_freq_hz;
    weak.sample_rate_hz = win.sample_rate_hz;
    weak.samples.assign(204800, {0.005f, -0.005f});  // ~ -43 dBFS < -30 dB carrier squelch
    std::vector<CapturedUtterance> captured;
    auto cb = [&](const CapturedUtterance& u) { captured.push_back(u); };
    pipe.process_iq_block(weak, cb);
    pipe.flush(cb);
    CHECK(captured.empty(), "Weak signal below carrier_squelch_db must not open squelch");
}

}  // namespace

int main() {
    test_fft_frequency_bin_accuracy();
    test_rfi_mask_and_close_call_detector();
    test_adc_overload_monitor();
    test_vfo_am_demodulation();
    test_vfo_nfm_demodulation();
    test_preroll_audio_buffer();
    test_park_window_planner();
    test_file_iq_source_cu8_roundtrip();
    test_adsb_df17_decoders();
    test_aprs_ax25_decoder();
    test_ais_6bit_class_a_decoder();
    test_digital_buzz_classifier();
    test_multi_vfo_voice_pipeline();
    test_rtl_tcp_source_loopback();
    test_geofence_selector_regions();
    test_ctcss_goertzel_detector();
    test_tpms_ook_burst_detector();
    test_file_iq_source_looping();
    test_dsp_backend_abstractions();
    test_vfo_wfm_and_adjacent_rejection();
    test_adsb_resample_from_2048k();
    test_pipeline_carrier_squelch_and_buzz_slice();

    if (g_failures == 0) {
        std::cout << "All 22 airwave_dsp_core tests passed.\n";
        return EXIT_SUCCESS;
    }
    std::cerr << g_failures << " test(s) failed.\n";
    return EXIT_FAILURE;
}
