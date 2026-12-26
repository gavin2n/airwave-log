#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <iostream>
#include <numbers>
#include <string>
#include <vector>

#include "airwavelog/demodulator.hpp"
#include "airwavelog/fft_engine.hpp"
#include "airwavelog/iq_source.hpp"
#include "airwavelog/scanner.hpp"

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

    if (g_failures == 0) {
        std::cout << "All 8 airwave_dsp_core tests passed.\n";
        return EXIT_SUCCESS;
    }
    std::cerr << g_failures << " test(s) failed.\n";
    return EXIT_FAILURE;
}
