#pragma once

#include <array>
#include <complex>
#include <cstdint>
#include <optional>
#include <string>
#include <vector>

namespace airwavelog {

// ---- ADS-B (1090 MHz Mode-S DF17) ----

struct AdsbMessage {
    uint32_t icao = 0;
    uint8_t type_code = 0;
    std::string callsign;
    std::optional<int32_t> altitude_ft;
    std::optional<double> lat;
    std::optional<double> lon;
    std::optional<double> groundspeed_kt;
    std::optional<double> heading_deg;
    std::optional<int32_t> vertical_rate_fpm;
};

class AdsbDecoder {
public:
    // Mode-S CRC-24 using generator polynomial 0xFFF409.
    static uint32_t crc24(const uint8_t* msg, std::size_t len);
    static bool verify_crc24(const std::array<uint8_t, 14>& frame);

    // Decodes a 14-byte DF17 Extended Squitter frame.
    // For TC 9-18 (airborne position), uses local single-frame CPR decoding relative to (ref_lat, ref_lon).
    static std::optional<AdsbMessage> decode_df17(const std::array<uint8_t, 14>& frame,
                                                  double ref_lat = 51.1,
                                                  double ref_lon = 1.3);

    // Linearly resamples complex IQ to 2.0 MSPS (zero-copy when sample_rate_hz == 2000000).
    static std::vector<std::complex<float>> resample_iq_to_2msps(
        const std::vector<std::complex<float>>& iq,
        uint32_t sample_rate_hz);

    // Scans IQ magnitude stream (resampled to 2.0 MSPS if needed) for Mode-S preambles (0, 1.0, 3.5, 4.5 us)
    // and extracts CRC-valid DF17/DF18 frames.
    static std::vector<std::array<uint8_t, 14>> detect_preambles_iq(
        const std::vector<std::complex<float>>& iq,
        uint32_t sample_rate_hz = 2000000);

    // Helper: format 24-bit ICAO address as 6-digit uppercase hex string.
    static std::string format_icao(uint32_t icao);
};

// ---- EU APRS (144.800 MHz AX.25) ----

struct AprsPacket {
    std::string dest_callsign;
    std::string source_callsign;
    std::vector<std::string> digipeaters;
    std::optional<double> lat;
    std::optional<double> lon;
    char symbol_table = '/';
    char symbol_code = '>';
    std::string comment;
};

class AprsDecoder {
public:
    // AX.25 CRC-16/CCITT (reflected poly 0x8408, init 0xFFFF, xorout 0xFFFF).
    static uint16_t crc16_ccitt(const uint8_t* data, std::size_t len);

    // Appends the 2-byte little-endian FCS to a raw AX.25 frame body (useful for encoding/tests).
    static std::vector<uint8_t> append_fcs(const std::vector<uint8_t>& body);

    // Validates FCS and parses AX.25 addresses + uncompressed APRS position report (! or =).
    static std::optional<AprsPacket> decode_ax25_frame(const std::vector<uint8_t>& frame_with_fcs);
};

// ---- Marine AIS (161.975 / 162.025 MHz) ----

struct AisReport {
    uint8_t message_type = 0;
    uint32_t mmsi = 0;
    uint8_t nav_status = 15;
    double sog_knots = 0.0;
    double cog_deg = 0.0;
    std::optional<double> lat;
    std::optional<double> lon;
};

class AisDecoder {
public:
    // Decodes a 6-bit armored ASCII payload (e.g., from !AIVDM sentences or GMSK bit unpacking)
    // supporting Class A Position Reports (Msg 1, 2, 3) and Class B Position Reports (Msg 18).
    static std::optional<AisReport> decode_6bit_payload(const std::string& payload,
                                                        int fill_bits = 0);

    // Encodes a bit vector into 6-bit armored ASCII (useful for verification/tests).
    static std::string encode_6bit_payload(const std::vector<uint8_t>& bits);
};

}  // namespace airwavelog
