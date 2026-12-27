#include "airwavelog/iq_source.hpp"

#include <arpa/inet.h>
#include <netdb.h>
#include <sys/socket.h>
#include <unistd.h>

#include <algorithm>
#include <cerrno>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <limits>
#include <utility>

namespace airwavelog {

FileIqSource::FileIqSource(std::string file_path, bool loop)
    : file_path_(std::move(file_path)), use_memory_(false), loop_(loop) {}

FileIqSource::FileIqSource(std::vector<std::complex<float>> synthetic_samples,
                           uint64_t center_freq_hz,
                           uint32_t sample_rate_hz,
                           bool loop)
    : memory_samples_(std::move(synthetic_samples)),
      use_memory_(true),
      loop_(loop),
      center_freq_hz_(center_freq_hz),
      sample_rate_hz_(sample_rate_hz) {}

bool FileIqSource::open() {
    close();
    sample_counter_ = 0;
    memory_cursor_ = 0;
    if (use_memory_) {
        opened_ = !memory_samples_.empty();
        return opened_;
    }
    file_.open(file_path_, std::ios::binary);
    opened_ = file_.is_open();
    return opened_;
}

void FileIqSource::close() {
    if (file_.is_open()) {
        file_.close();
    }
    opened_ = false;
}

bool FileIqSource::is_open() const { return opened_; }

bool FileIqSource::set_center_freq(uint64_t freq_hz) {
    center_freq_hz_ = freq_hz;
    return true;
}

bool FileIqSource::set_sample_rate(uint32_t rate_hz) {
    if (rate_hz == 0) return false;
    sample_rate_hz_ = rate_hz;
    return true;
}

bool FileIqSource::set_gain_tenths_db(int32_t gain_tenths_db) {
    gain_tenths_db_ = gain_tenths_db;
    return true;
}

bool FileIqSource::set_ppm_offset(int32_t ppm) {
    ppm_offset_ = ppm;
    return true;
}

bool FileIqSource::read_block(std::size_t num_samples, IqBlock& out) {
    if (!opened_ || num_samples == 0 ||
        num_samples > std::numeric_limits<std::size_t>::max() / 2) {
        return false;
    }

    out.center_freq_hz = center_freq_hz_;
    out.sample_rate_hz = sample_rate_hz_;
    out.timestamp_ns = sample_rate_hz_ > 0
                           ? static_cast<uint64_t>((static_cast<double>(sample_counter_) /
                                                    static_cast<double>(sample_rate_hz_)) *
                                                   1e9)
                           : 0;
    out.samples.clear();
    out.samples.reserve(num_samples);

    if (use_memory_) {
        if (memory_samples_.empty()) return false;
        for (std::size_t i = 0; i < num_samples; ++i) {
            if (memory_cursor_ >= memory_samples_.size()) {
                if (loop_) {
                    memory_cursor_ = 0;
                } else {
                    break;
                }
            }
            out.samples.push_back(memory_samples_[memory_cursor_++]);
        }
        sample_counter_ += out.samples.size();
        return !out.samples.empty();
    }

    std::vector<uint8_t> raw(num_samples * 2);
    std::size_t bytes_read_total = 0;
    while (bytes_read_total < raw.size()) {
        file_.read(reinterpret_cast<char*>(raw.data() + bytes_read_total),
                   static_cast<std::streamsize>(raw.size() - bytes_read_total));
        const std::streamsize got = file_.gcount();
        if (got > 0) {
            bytes_read_total += static_cast<std::size_t>(got);
        }
        if (bytes_read_total < raw.size()) {
            if (loop_ && file_.eof()) {
                file_.clear();
                file_.seekg(0, std::ios::beg);
                if (bytes_read_total == 0 && file_.peek() == EOF) {
                    return false;
                }
            } else {
                break;
            }
        }
    }

    const std::size_t samples_read = bytes_read_total / 2;
    if (samples_read == 0) return false;

    out.samples.resize(samples_read);
    constexpr float kScale = 1.0f / 127.5f;
    for (std::size_t i = 0; i < samples_read; ++i) {
        const float re = (static_cast<float>(raw[i * 2]) - 127.5f) * kScale;
        const float im = (static_cast<float>(raw[i * 2 + 1]) - 127.5f) * kScale;
        out.samples[i] = {re, im};
    }
    sample_counter_ += samples_read;
    return true;
}

void FileIqSource::write_cu8_file(const std::string& path,
                                  const std::vector<std::complex<float>>& samples) {
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (!out.is_open()) return;
    std::vector<uint8_t> raw(samples.size() * 2);
    for (std::size_t i = 0; i < samples.size(); ++i) {
        const float re = std::clamp(samples[i].real(), -1.0f, 1.0f);
        const float im = std::clamp(samples[i].imag(), -1.0f, 1.0f);
        raw[i * 2] = static_cast<uint8_t>(std::lround(re * 127.5f + 127.5f));
        raw[i * 2 + 1] = static_cast<uint8_t>(std::lround(im * 127.5f + 127.5f));
    }
    out.write(reinterpret_cast<const char*>(raw.data()),
              static_cast<std::streamsize>(raw.size()));
}

RtlTcpSource::RtlTcpSource(std::string host, uint16_t port)
    : host_(std::move(host)), port_(port) {}

RtlTcpSource::~RtlTcpSource() { close(); }

bool RtlTcpSource::open() {
    close();
    addrinfo hints{};
    hints.ai_family = AF_UNSPEC;
    hints.ai_socktype = SOCK_STREAM;

    addrinfo* result = nullptr;
    const std::string port_str = std::to_string(port_);
    if (getaddrinfo(host_.c_str(), port_str.c_str(), &hints, &result) != 0) {
        return false;
    }

    int fd = -1;
    for (addrinfo* rp = result; rp != nullptr; rp = rp->ai_next) {
        fd = ::socket(rp->ai_family, rp->ai_socktype, rp->ai_protocol);
        if (fd < 0) continue;
        if (::connect(fd, rp->ai_addr, rp->ai_addrlen) == 0) {
            break;
        }
        ::close(fd);
        fd = -1;
    }
    freeaddrinfo(result);

    if (fd < 0) return false;
    timeval tv{};
    tv.tv_sec = 5;
    tv.tv_usec = 0;
    ::setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    ::setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
    {
        std::lock_guard<std::mutex> lk(fd_mu_);
        sock_fd_ = fd;
    }

    // Read 12-byte RTL0 dongle info header: 4-byte magic + 2 uint32 big-endian fields.
    uint8_t hdr[12]{};
    if (!recv_exact(hdr, sizeof(hdr)) || std::memcmp(hdr, "RTL0", 4) != 0) {
        close();
        return false;
    }
    std::memcpy(header_.magic, hdr, 4);
    uint32_t tuner_be = 0;
    uint32_t gains_be = 0;
    std::memcpy(&tuner_be, hdr + 4, 4);
    std::memcpy(&gains_be, hdr + 8, 4);
    header_.tuner_type = ntohl(tuner_be);
    header_.gain_count = ntohl(gains_be);
    sample_counter_ = 0;
    return true;
}

void RtlTcpSource::close() {
    int fd = -1;
    {
        std::lock_guard<std::mutex> lk(fd_mu_);
        fd = sock_fd_;
        sock_fd_ = -1;
    }
    if (fd >= 0) {
        ::shutdown(fd, SHUT_RDWR);
        ::close(fd);
    }
}

bool RtlTcpSource::is_open() const {
    std::lock_guard<std::mutex> lk(fd_mu_);
    return sock_fd_ >= 0;
}

bool RtlTcpSource::send_command(uint8_t cmd, uint32_t param) {
    std::lock_guard<std::mutex> slk(send_mu_);
    int fd = -1;
    {
        std::lock_guard<std::mutex> lk(fd_mu_);
        fd = sock_fd_;
    }
    if (fd < 0) return false;
    uint8_t pkt[5];
    pkt[0] = cmd;
    const uint32_t be = htonl(param);
    std::memcpy(pkt + 1, &be, 4);
    std::size_t sent = 0;
    while (sent < sizeof(pkt)) {
        const ssize_t n = ::send(fd, pkt + sent, sizeof(pkt) - sent, MSG_NOSIGNAL);
        if (n < 0) {
            if (errno == EINTR) continue;
            return false;
        }
        if (n == 0) return false;
        sent += static_cast<std::size_t>(n);
    }
    return true;
}

bool RtlTcpSource::recv_exact(void* buf, std::size_t bytes) {
    int fd = -1;
    {
        std::lock_guard<std::mutex> lk(fd_mu_);
        fd = sock_fd_;
    }
    if (fd < 0) return false;
    auto* ptr = static_cast<uint8_t*>(buf);
    std::size_t got = 0;
    while (got < bytes) {
        const ssize_t n = ::recv(fd, ptr + got, bytes - got, 0);
        if (n < 0) {
            if (errno == EINTR) continue;
            return false;
        }
        if (n == 0) return false;
        got += static_cast<std::size_t>(n);
    }
    return true;
}

bool RtlTcpSource::set_center_freq(uint64_t freq_hz) {
    if (freq_hz > std::numeric_limits<uint32_t>::max()) return false;
    if (!send_command(0x01, static_cast<uint32_t>(freq_hz))) return false;
    center_freq_hz_ = freq_hz;
    return true;
}

bool RtlTcpSource::set_sample_rate(uint32_t rate_hz) {
    if (rate_hz == 0) return false;
    if (!send_command(0x02, rate_hz)) return false;
    sample_rate_hz_ = rate_hz;
    return true;
}

bool RtlTcpSource::set_gain_mode(bool manual) {
    return send_command(0x03, manual ? 1u : 0u);
}

bool RtlTcpSource::set_gain_tenths_db(int32_t gain_tenths_db) {
    if (gain_tenths_db < 0) {
        if (!set_gain_mode(false)) return false;
        gain_tenths_db_ = gain_tenths_db;
        return true;
    }
    if (!set_gain_mode(true)) return false;
    if (!send_command(0x04, static_cast<uint32_t>(gain_tenths_db))) return false;
    gain_tenths_db_ = gain_tenths_db;
    return true;
}

bool RtlTcpSource::set_ppm_offset(int32_t ppm) {
    if (!send_command(0x05, static_cast<uint32_t>(ppm))) return false;
    ppm_offset_ = ppm;
    return true;
}

bool RtlTcpSource::set_agc_mode(bool enabled) {
    return send_command(0x08, enabled ? 1u : 0u);
}

bool RtlTcpSource::read_block(std::size_t num_samples, IqBlock& out) {
    if (!is_open() || num_samples == 0 ||
        num_samples > std::numeric_limits<std::size_t>::max() / 2) {
        return false;
    }
    raw_buf_.resize(num_samples * 2);
    if (!recv_exact(raw_buf_.data(), raw_buf_.size())) return false;

    out.center_freq_hz = center_freq_hz_;
    out.sample_rate_hz = sample_rate_hz_;
    out.timestamp_ns = sample_rate_hz_ > 0
                           ? static_cast<uint64_t>((static_cast<double>(sample_counter_) /
                                                    static_cast<double>(sample_rate_hz_)) *
                                                   1e9)
                           : 0;
    out.samples.resize(num_samples);
    constexpr float kScale = 1.0f / 127.5f;
    for (std::size_t i = 0; i < num_samples; ++i) {
        out.samples[i] = {(static_cast<float>(raw_buf_[i * 2]) - 127.5f) * kScale,
                          (static_cast<float>(raw_buf_[i * 2 + 1]) - 127.5f) * kScale};
    }
    sample_counter_ += num_samples;
    return true;
}

}  // namespace airwavelog
