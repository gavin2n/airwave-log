#include "airwavelog/telemetry_decoders.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <numbers>
#include <regex>

#ifdef AIRWAVE_HAS_RUST_RF
#include "airwave_rf_rs.h"
#endif

namespace airwavelog {

namespace {

constexpr char kAdsbCharset[] =
    "#ABCDEFGHIJKLMNOPQRSTUVWXYZ##### ###############0123456789######";

int cpr_nl(double lat) {
    if (!std::isfinite(lat)) return 1;
    if (lat == 0.0) return 59;
    if (std::fabs(lat) > 87.0) return 1;
    if (std::fabs(std::fabs(lat) - 87.0) < 1e-6) return 2;
    constexpr double kNz = 15.0;
    const double num = 1.0 - std::cos(std::numbers::pi / (2.0 * kNz));
    const double den = std::cos(std::numbers::pi / 180.0 * std::fabs(lat));
    const double term = 1.0 - num / (den * den);
    if (term <= -1.0) return 1;
    if (term >= 1.0) return 59;
    return static_cast<int>(std::floor(2.0 * std::numbers::pi / std::acos(term)));
}

double cpr_mod(double x, double y) {
    return x - y * std::floor(x / y);
}

int32_t decode_gillham_or_qbit_alt(uint16_t alt12) {
    // Q-bit (bit 4, 0-indexed from LSB in 12-bit altitude field):
    const bool q_bit = (alt12 & 0x0010U) != 0;
    if (!q_bit) {
        return 0;  // 100-ft Gillham coding omitted for compactness
    }
    const uint16_t upper = static_cast<uint16_t>((alt12 & 0x0FE0U) >> 1);
    const uint16_t lower = static_cast<uint16_t>(alt12 & 0x000FU);
    const int32_t n = static_cast<int32_t>(upper | lower);
    return n * 25 - 1000;
}

#ifndef AIRWAVE_HAS_RUST_RF
uint64_t read_bits_be(const std::vector<uint8_t>& bits, std::size_t start, std::size_t len) {
    uint64_t val = 0;
    for (std::size_t i = 0; i < len && (start + i) < bits.size(); ++i) {
        val = (val << 1) | (bits[start + i] & 1U);
    }
    return val;
}

int64_t sign_extend(uint64_t val, std::size_t bits) {
    const uint64_t mask = uint64_t{1} << (bits - 1);
    if (val & mask) {
        return static_cast<int64_t>(val | (~uint64_t{0} << bits));
    }
    return static_cast<int64_t>(val);
}

std::string parse_ax25_addr(const std::vector<uint8_t>& frame, std::size_t offset, bool& is_last) {
    std::string call;
    call.reserve(8);
    for (std::size_t i = 0; i < 6; ++i) {
        const char ch = static_cast<char>(frame[offset + i] >> 1);
        if (ch != ' ') call.push_back(ch);
    }
    const uint8_t ssid_byte = frame[offset + 6];
    const int ssid = (ssid_byte >> 1) & 0x0F;
    is_last = (ssid_byte & 0x01U) != 0;
    if (ssid > 0) {
        call += "-" + std::to_string(ssid);
    }
    return call;
}

double parse_aprs_lat(const std::string& field) {
    // DDMM.hhN or S
    if (field.size() < 8) return 0.0;
    const double deg = std::stod(field.substr(0, 2));
    const double min = std::stod(field.substr(2, 5));
    double val = deg + min / 60.0;
    if (field[7] == 'S' || field[7] == 's') val = -val;
    return val;
}

double parse_aprs_lon(const std::string& field) {
    // DDDMM.hhE or W
    if (field.size() < 9) return 0.0;
    const double deg = std::stod(field.substr(0, 3));
    const double min = std::stod(field.substr(3, 5));
    double val = deg + min / 60.0;
    if (field[8] == 'W' || field[8] == 'w') val = -val;
    return val;
}
#endif

}  // namespace

uint32_t AdsbDecoder::crc24(const uint8_t* msg, std::size_t len) {
    constexpr uint32_t kPoly = 0xFFF409U;
    uint32_t crc = 0;
    for (std::size_t i = 0; i < len; ++i) {
        crc ^= static_cast<uint32_t>(msg[i]) << 16;
        for (int b = 0; b < 8; ++b) {
            if (crc & 0x800000U) {
                crc = ((crc << 1) ^ kPoly) & 0xFFFFFFU;
            } else {
                crc = (crc << 1) & 0xFFFFFFU;
            }
        }
    }
    return crc & 0xFFFFFFU;
}

bool AdsbDecoder::verify_crc24(const std::array<uint8_t, 14>& frame) {
    const uint32_t computed = crc24(frame.data(), 11);
    const uint32_t embedded = (static_cast<uint32_t>(frame[11]) << 16) |
                              (static_cast<uint32_t>(frame[12]) << 8) |
                              static_cast<uint32_t>(frame[13]);
    return computed == embedded;
}

std::string AdsbDecoder::format_icao(uint32_t icao) {
    char buf[8];
    std::snprintf(buf, sizeof(buf), "%06X", icao & 0xFFFFFFU);
    return std::string(buf);
}

std::optional<AdsbMessage> AdsbDecoder::decode_df17(const std::array<uint8_t, 14>& frame,
                                                    double ref_lat,
                                                    double ref_lon) {
    const uint8_t df = static_cast<uint8_t>((frame[0] >> 3) & 0x1FU);
    if (df != 17 && df != 18) return std::nullopt;
    if (!verify_crc24(frame)) return std::nullopt;

    AdsbMessage msg;
    msg.icao = (static_cast<uint32_t>(frame[1]) << 16) |
               (static_cast<uint32_t>(frame[2]) << 8) |
               static_cast<uint32_t>(frame[3]);
    const uint8_t* me = &frame[4];
    msg.type_code = static_cast<uint8_t>((me[0] >> 3) & 0x1FU);

    if (msg.type_code >= 1 && msg.type_code <= 4) {
        // Aircraft Identification & Callsign (8 x 6-bit chars starting at bit 8 of ME).
        uint64_t chars = 0;
        for (int i = 1; i <= 6; ++i) {
            chars = (chars << 8) | me[i];
        }
        std::string callsign;
        callsign.reserve(8);
        for (int i = 7; i >= 0; --i) {
            const uint8_t code = static_cast<uint8_t>((chars >> (i * 6)) & 0x3FU);
            callsign.push_back(kAdsbCharset[code]);
        }
        while (!callsign.empty() && callsign.back() == ' ') {
            callsign.pop_back();
        }
        msg.callsign = callsign;
        return msg;
    }

    if (msg.type_code >= 9 && msg.type_code <= 18) {
        // Airborne Position (barometric altitude + local single-frame CPR).
        const uint16_t alt12 = static_cast<uint16_t>(((me[1] & 0xFFU) << 4) | ((me[2] >> 4) & 0x0FU));
        msg.altitude_ft = decode_gillham_or_qbit_alt(alt12);

        const int f_bit = (me[2] >> 2) & 0x01;  // 0 = even, 1 = odd
        const uint32_t raw_lat = (static_cast<uint32_t>(me[2] & 0x03U) << 15) |
                                 (static_cast<uint32_t>(me[3]) << 7) |
                                 static_cast<uint32_t>((me[4] >> 1) & 0x7FU);
        const uint32_t raw_lon = (static_cast<uint32_t>(me[4] & 0x01U) << 16) |
                                 (static_cast<uint32_t>(me[5]) << 8) |
                                 static_cast<uint32_t>(me[6]);

        const double dlat = 360.0 / (4.0 * 15.0 - static_cast<double>(f_bit));
        const double j = std::floor(ref_lat / dlat) +
                         std::floor(0.5 + cpr_mod(ref_lat, dlat) / dlat -
                                    static_cast<double>(raw_lat) / 131072.0);
        const double rlat = dlat * (j + static_cast<double>(raw_lat) / 131072.0);

        const int nl = std::max(1, cpr_nl(rlat) - f_bit);
        const double dlon = 360.0 / static_cast<double>(nl);
        const double m = std::floor(ref_lon / dlon) +
                         std::floor(0.5 + cpr_mod(ref_lon, dlon) / dlon -
                                    static_cast<double>(raw_lon) / 131072.0);
        double rlon = dlon * (m + static_cast<double>(raw_lon) / 131072.0);
        if (rlon > 180.0) rlon -= 360.0;
        if (rlon < -180.0) rlon += 360.0;

        msg.lat = rlat;
        msg.lon = rlon;
        return msg;
    }

    if (msg.type_code == 19) {
        const uint8_t subtype = static_cast<uint8_t>(me[0] & 0x07U);
        if (subtype == 1 || subtype == 2) {
            const int ew_dir = (me[1] >> 2) & 0x01;
            const int ew_vel = ((me[1] & 0x03U) << 8) | me[2];
            const int ns_dir = (me[3] >> 7) & 0x01;
            const int ns_vel = ((me[3] & 0x7FU) << 3) | ((me[4] >> 5) & 0x07U);
            if (ew_vel > 0 && ns_vel > 0) {
                const int scale = (subtype == 2) ? 4 : 1;
                const double v_ew = (ew_dir ? -1.0 : 1.0) * static_cast<double>((ew_vel - 1) * scale);
                const double v_ns = (ns_dir ? -1.0 : 1.0) * static_cast<double>((ns_vel - 1) * scale);
                msg.groundspeed_kt = std::hypot(v_ew, v_ns);
                double hdg = std::atan2(v_ew, v_ns) * 180.0 / std::numbers::pi;
                if (hdg < 0.0) hdg += 360.0;
                msg.heading_deg = hdg;
            }
            const int vr_sign = (me[4] >> 3) & 0x01;
            const int vr_raw = ((me[4] & 0x07U) << 6) | ((me[5] >> 2) & 0x3FU);
            if (vr_raw > 0) {
                msg.vertical_rate_fpm = (vr_sign ? -1 : 1) * (vr_raw - 1) * 64;
            }
        }
        return msg;
    }

    return msg;
}

std::vector<std::complex<float>> AdsbDecoder::resample_iq_to_2msps(
    const std::vector<std::complex<float>>& iq,
    uint32_t sample_rate_hz) {
    constexpr double kTargetRate = 2000000.0;
    if (iq.empty() || sample_rate_hz == 0 || sample_rate_hz == 2000000) {
        return iq;
    }
    const double step = static_cast<double>(sample_rate_hz) / kTargetRate;
    const std::size_t out_len = static_cast<std::size_t>(
        std::floor(static_cast<double>(iq.size() - 1) / step));
    std::vector<std::complex<float>> out;
    out.reserve(out_len + 1);
    for (std::size_t k = 0; k < out_len; ++k) {
        const double pos = static_cast<double>(k) * step;
        const std::size_t idx = std::min(
            iq.size() - 1,
            static_cast<std::size_t>(std::max<long long>(0, std::llround(pos))));
        out.push_back(iq[idx]);
    }
    return out;
}

std::vector<std::array<uint8_t, 14>> AdsbDecoder::detect_preambles_iq(
    const std::vector<std::complex<float>>& iq,
    uint32_t sample_rate_hz) {
    std::vector<std::array<uint8_t, 14>> found;
    std::vector<std::complex<float>> resampled;
    const std::vector<std::complex<float>>* src = &iq;
    if (sample_rate_hz != 0 && sample_rate_hz != 2000000) {
        resampled = resample_iq_to_2msps(iq, sample_rate_hz);
        src = &resampled;
    }

    // Preamble (16 samples = 8 us) + 112 bits (224 samples = 112 us) = 240 samples.
    constexpr std::size_t kFrameSamples = 16 + 224;
    if (src->size() < kFrameSamples) return found;

    std::vector<float> mag(src->size());
    for (std::size_t i = 0; i < src->size(); ++i) {
        mag[i] = std::abs((*src)[i]);
    }

    for (std::size_t i = 0; i + kFrameSamples <= mag.size(); ++i) {
        // Mode-S preamble pulses at sample offsets 0, 2, 7, 9 (0, 1.0, 3.5, 4.5 us @ 2 MSPS).
        const float high_min = std::min({mag[i], mag[i + 2], mag[i + 7], mag[i + 9]});
        if (high_min < 0.25f) continue;
        const float low_max = std::max({mag[i + 1], mag[i + 3], mag[i + 4], mag[i + 5],
                                        mag[i + 6], mag[i + 8], mag[i + 10], mag[i + 11],
                                        mag[i + 12], mag[i + 13], mag[i + 14], mag[i + 15]});
        if (low_max * 1.8f > high_min) continue;

        std::array<uint8_t, 14> frame{};
        for (std::size_t b = 0; b < 112; ++b) {
            const float first = mag[i + 16 + b * 2];
            const float second = mag[i + 16 + b * 2 + 1];
            if (first > second) {
                frame[b / 8] |= static_cast<uint8_t>(1U << (7U - (b % 8)));
            }
        }
        if (verify_crc24(frame)) {
            found.push_back(frame);
            i += kFrameSamples - 1;
        }
    }
    return found;
}

uint16_t AprsDecoder::crc16_ccitt(const uint8_t* data, std::size_t len) {
    uint16_t crc = 0xFFFFU;
    for (std::size_t i = 0; i < len; ++i) {
        crc ^= data[i];
        for (int b = 0; b < 8; ++b) {
            if (crc & 0x0001U) {
                crc = static_cast<uint16_t>((crc >> 1) ^ 0x8408U);
            } else {
                crc = static_cast<uint16_t>(crc >> 1);
            }
        }
    }
    return static_cast<uint16_t>(crc ^ 0xFFFFU);
}

std::vector<uint8_t> AprsDecoder::append_fcs(const std::vector<uint8_t>& body) {
    std::vector<uint8_t> out = body;
    const uint16_t fcs = crc16_ccitt(body.data(), body.size());
    out.push_back(static_cast<uint8_t>(fcs & 0xFFU));
    out.push_back(static_cast<uint8_t>((fcs >> 8) & 0xFFU));
    return out;
}

std::optional<AprsPacket> AprsDecoder::decode_ax25_frame(
    const std::vector<uint8_t>& frame_with_fcs) {
#ifdef AIRWAVE_HAS_RUST_RF
    AirwaveRsAprsPacket raw{};
    if (!airwave_rs_decode_aprs_ax25(frame_with_fcs.data(), frame_with_fcs.size(), &raw)) {
        return std::nullopt;
    }
    AprsPacket pkt;
    pkt.dest_callsign.assign(raw.dest, strnlen(raw.dest, sizeof(raw.dest)));
    pkt.source_callsign.assign(raw.source, strnlen(raw.source, sizeof(raw.source)));
    const std::size_t n_digis = std::min<std::size_t>(raw.digi_count, 8);
    pkt.digipeaters.reserve(n_digis);
    for (std::size_t i = 0; i < n_digis; ++i) {
        pkt.digipeaters.emplace_back(raw.digis[i], strnlen(raw.digis[i], sizeof(raw.digis[i])));
    }
    if (raw.has_position) {
        pkt.lat = raw.lat;
        pkt.lon = raw.lon;
    }
    pkt.symbol_table = static_cast<char>(raw.symbol_table);
    pkt.symbol_code = static_cast<char>(raw.symbol_code);
    pkt.comment.assign(raw.comment, strnlen(raw.comment, sizeof(raw.comment)));
    return pkt;
#else
    // Minimum AX.25 UI frame: 14 addr + 2 ctrl/pid + 2 FCS = 18 bytes.
    if (frame_with_fcs.size() < 18) return std::nullopt;
    const std::size_t body_len = frame_with_fcs.size() - 2;
    const uint16_t expected = crc16_ccitt(frame_with_fcs.data(), body_len);
    const uint16_t embedded = static_cast<uint16_t>(frame_with_fcs[body_len]) |
                              static_cast<uint16_t>(frame_with_fcs[body_len + 1] << 8);
    if (expected != embedded) return std::nullopt;

    AprsPacket pkt;
    bool is_last = false;
    pkt.dest_callsign = parse_ax25_addr(frame_with_fcs, 0, is_last);
    if (is_last) return std::nullopt;
    pkt.source_callsign = parse_ax25_addr(frame_with_fcs, 7, is_last);

    std::size_t offset = 14;
    while (!is_last && offset + 7 <= body_len) {
        pkt.digipeaters.push_back(parse_ax25_addr(frame_with_fcs, offset, is_last));
        offset += 7;
    }
    if (offset + 2 > body_len) return std::nullopt;
    // Skip Control (0x03) and PID (0xF0).
    offset += 2;

    const std::string info(reinterpret_cast<const char*>(frame_with_fcs.data() + offset),
                           body_len - offset);
    if (info.empty()) return pkt;

    // Uncompressed APRS position report: !DDMM.hhN/DDDMM.hhW>comment  (or =...)
    static const std::regex kPosRe(
        R"([!=](\d{4}\.\d{2}[NSns])([/\\])(\d{5}\.\d{2}[EWew])(.)(.*))");
    std::smatch m;
    if (std::regex_search(info, m, kPosRe)) {
        pkt.lat = parse_aprs_lat(m[1].str());
        pkt.symbol_table = m[2].str()[0];
        pkt.lon = parse_aprs_lon(m[3].str());
        pkt.symbol_code = m[4].str()[0];
        pkt.comment = m[5].str();
    } else {
        pkt.comment = info;
    }
    return pkt;
#endif
}

std::optional<AisReport> AisDecoder::decode_6bit_payload(const std::string& payload,
                                                         int fill_bits) {
#ifdef AIRWAVE_HAS_RUST_RF
    AirwaveRsAisReport raw{};
    if (!airwave_rs_decode_ais_payload(
            reinterpret_cast<const uint8_t*>(payload.data()), payload.size(), fill_bits, &raw)) {
        return std::nullopt;
    }
    AisReport rep;
    rep.message_type = raw.message_type;
    rep.mmsi = raw.mmsi;
    rep.nav_status = raw.nav_status;
    rep.sog_knots = raw.sog_knots;
    rep.cog_deg = raw.cog_deg;
    if (raw.has_position) {
        rep.lat = raw.lat;
        rep.lon = raw.lon;
    }
    return rep;
#else
    if (payload.empty() || fill_bits < 0 || fill_bits > 5) return std::nullopt;
    std::vector<uint8_t> bits;
    bits.reserve(payload.size() * 6);

    for (unsigned char ch : payload) {
        int val = -1;
        if (ch >= 48 && ch <= 87) {
            val = static_cast<int>(ch) - 48;
        } else if (ch >= 96 && ch <= 119) {
            val = static_cast<int>(ch) - 56;
        } else {
            return std::nullopt;
        }
        for (int b = 5; b >= 0; --b) {
            bits.push_back(static_cast<uint8_t>((val >> b) & 1));
        }
    }
    if (static_cast<std::size_t>(fill_bits) >= bits.size()) return std::nullopt;
    if (fill_bits > 0) {
        bits.resize(bits.size() - static_cast<std::size_t>(fill_bits));
    }
    if (bits.size() < 168) return std::nullopt;

    AisReport rep;
    rep.message_type = static_cast<uint8_t>(read_bits_be(bits, 0, 6));
    rep.mmsi = static_cast<uint32_t>(read_bits_be(bits, 8, 30));

    if (rep.message_type == 1 || rep.message_type == 2 || rep.message_type == 3) {
        rep.nav_status = static_cast<uint8_t>(read_bits_be(bits, 38, 4));
        const uint64_t sog_raw = read_bits_be(bits, 50, 10);
        rep.sog_knots = (sog_raw == 1023) ? 0.0 : static_cast<double>(sog_raw) / 10.0;
        const int64_t lon_raw = sign_extend(read_bits_be(bits, 61, 28), 28);
        const int64_t lat_raw = sign_extend(read_bits_be(bits, 89, 27), 27);
        const uint64_t cog_raw = read_bits_be(bits, 116, 12);
        rep.cog_deg = (cog_raw == 3600) ? 0.0 : static_cast<double>(cog_raw) / 10.0;
        if (lon_raw != 0x6791AC0) rep.lon = static_cast<double>(lon_raw) / 600000.0;
        if (lat_raw != 0x3412140) rep.lat = static_cast<double>(lat_raw) / 600000.0;
        return rep;
    }

    if (rep.message_type == 18) {
        const uint64_t sog_raw = read_bits_be(bits, 46, 10);
        rep.sog_knots = (sog_raw == 1023) ? 0.0 : static_cast<double>(sog_raw) / 10.0;
        const int64_t lon_raw = sign_extend(read_bits_be(bits, 57, 28), 28);
        const int64_t lat_raw = sign_extend(read_bits_be(bits, 85, 27), 27);
        const uint64_t cog_raw = read_bits_be(bits, 112, 12);
        rep.cog_deg = (cog_raw == 3600) ? 0.0 : static_cast<double>(cog_raw) / 10.0;
        if (lon_raw != 0x6791AC0) rep.lon = static_cast<double>(lon_raw) / 600000.0;
        if (lat_raw != 0x3412140) rep.lat = static_cast<double>(lat_raw) / 600000.0;
        return rep;
    }

    return std::nullopt;
#endif
}

std::string AisDecoder::encode_6bit_payload(const std::vector<uint8_t>& bits) {
    std::string out;
    out.reserve((bits.size() + 5) / 6);
    for (std::size_t i = 0; i < bits.size(); i += 6) {
        int val = 0;
        for (std::size_t b = 0; b < 6; ++b) {
            val = (val << 1) | ((i + b < bits.size()) ? (bits[i + b] & 1U) : 0U);
        }
        int ascii = val + 48;
        if (ascii > 87) ascii += 8;
        out.push_back(static_cast<char>(ascii));
    }
    return out;
}

}  // namespace airwavelog
