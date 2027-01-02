#pragma once

#include <complex>
#include <cstdint>
#include <fstream>
#include <mutex>
#include <string>
#include <vector>

namespace airwavelog {

struct IqSample {
    float i = 0.0f;
    float q = 0.0f;
};

struct IqBlock {
    uint64_t center_freq_hz = 0;
    uint32_t sample_rate_hz = 0;
    uint64_t timestamp_ns = 0;
    std::vector<std::complex<float>> samples;
};

enum class TunerRole {
    VOICE,
    HUNTER_TELEMETRY
};

struct RtlSdrUsbDescriptor {
    int fd = -1;
    std::string serial;
    std::string usb_port_path;
    int32_t ppm_offset = 0;
    TunerRole role = TunerRole::VOICE;
};

class IqSource {
public:
    virtual ~IqSource() = default;
    virtual bool open() = 0;
    virtual void close() = 0;
    virtual bool is_open() const = 0;
    virtual bool set_center_freq(uint64_t freq_hz) = 0;
    virtual bool set_sample_rate(uint32_t rate_hz) = 0;
    virtual bool set_gain_tenths_db(int32_t gain_tenths_db) = 0;
    virtual bool set_ppm_offset(int32_t ppm) = 0;
    virtual bool read_block(std::size_t num_samples, IqBlock& out) = 0;
};

class FileIqSource final : public IqSource {
public:
    explicit FileIqSource(std::string file_path, bool loop = false);
    explicit FileIqSource(std::vector<std::complex<float>> synthetic_samples,
                          uint64_t center_freq_hz = 0,
                          uint32_t sample_rate_hz = 2048000,
                          bool loop = false);

    bool open() override;
    void close() override;
    bool is_open() const override;
    bool set_center_freq(uint64_t freq_hz) override;
    bool set_sample_rate(uint32_t rate_hz) override;
    bool set_gain_tenths_db(int32_t gain_tenths_db) override;
    bool set_ppm_offset(int32_t ppm) override;
    bool read_block(std::size_t num_samples, IqBlock& out) override;

    static void write_cu8_file(const std::string& path,
                               const std::vector<std::complex<float>>& samples);

private:
    std::string file_path_;
    std::ifstream file_;
    std::vector<std::complex<float>> memory_samples_;
    std::size_t memory_cursor_ = 0;
    bool use_memory_ = false;
    bool loop_ = false;
    bool opened_ = false;
    uint64_t center_freq_hz_ = 0;
    uint32_t sample_rate_hz_ = 2048000;
    int32_t gain_tenths_db_ = 0;
    int32_t ppm_offset_ = 0;
    uint64_t sample_counter_ = 0;
};

struct RtlTcpHeader {
    char magic[4]{};
    uint32_t tuner_type = 0;
    uint32_t gain_count = 0;
};

class RtlTcpSource final : public IqSource {
public:
    RtlTcpSource(std::string host, uint16_t port = 1234);
    ~RtlTcpSource() override;
    RtlTcpSource(const RtlTcpSource&) = delete;
    RtlTcpSource& operator=(const RtlTcpSource&) = delete;
    RtlTcpSource(RtlTcpSource&&) = delete;
    RtlTcpSource& operator=(RtlTcpSource&&) = delete;

    bool open() override;
    void close() override;
    bool is_open() const override;
    bool set_center_freq(uint64_t freq_hz) override;
    bool set_sample_rate(uint32_t rate_hz) override;
    bool set_gain_tenths_db(int32_t gain_tenths_db) override;
    bool set_ppm_offset(int32_t ppm) override;
    bool set_agc_mode(bool enabled);
    bool set_gain_mode(bool manual);
    bool read_block(std::size_t num_samples, IqBlock& out) override;

    const RtlTcpHeader& header() const { return header_; }

private:
    bool send_command(uint8_t cmd, uint32_t param);
    bool recv_exact(void* buf, std::size_t bytes);

    std::string host_;
    uint16_t port_;
    mutable std::mutex fd_mu_;
    std::mutex send_mu_;
    int sock_fd_ = -1;
    RtlTcpHeader header_{};
    uint64_t center_freq_hz_ = 100000000;
    uint32_t sample_rate_hz_ = 2048000;
    int32_t gain_tenths_db_ = 0;
    int32_t ppm_offset_ = 0;
    uint64_t sample_counter_ = 0;
    std::vector<uint8_t> raw_buf_;
};

}  // namespace airwavelog
