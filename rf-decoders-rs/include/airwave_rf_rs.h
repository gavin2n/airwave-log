#pragma once

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct AirwaveRsAdsbMsg {
    uint32_t icao;
    uint8_t type_code;
    uint8_t has_altitude;
    uint8_t has_position;
    uint8_t has_velocity;
    int32_t altitude_ft;
    int32_t vertical_rate_fpm;
    double lat;
    double lon;
    double groundspeed_kt;
    double heading_deg;
    char callsign[10];  // null-terminated up to 8 chars
    uint8_t _pad[6];
} AirwaveRsAdsbMsg;

typedef struct AirwaveRsAisReport {
    uint8_t message_type;
    uint8_t nav_status;
    uint8_t has_position;
    uint8_t _pad;
    uint32_t mmsi;
    double sog_knots;
    double cog_deg;
    double lat;
    double lon;
} AirwaveRsAisReport;

typedef struct AirwaveRsAprsPacket {
    uint8_t has_position;
    uint8_t symbol_table;
    uint8_t symbol_code;
    uint8_t digi_count;
    uint32_t _pad;
    double lat;
    double lon;
    char source[16];
    char dest[16];
    char digis[8][16];
    char comment[128];
} AirwaveRsAprsPacket;

// Scans 2 MSPS interleaved float IQ (iq_interleaved has 2 * num_samples floats)
// for CRC-24 verified Mode-S DF17/DF18 frames and writes up to max_out decoded messages.
// Returns total number of decoded messages written.
size_t airwave_rs_decode_adsb_iq(
    const float* iq_interleaved,
    size_t num_samples,
    double ref_lat,
    double ref_lon,
    AirwaveRsAdsbMsg* out_msgs,
    size_t max_out);

// Decodes a single 14-byte DF17/DF18 Mode-S frame. Returns 1 on valid CRC-24 & decode, 0 otherwise.
int32_t airwave_rs_decode_adsb_frame(
    const uint8_t frame[14],
    double ref_lat,
    double ref_lon,
    AirwaveRsAdsbMsg* out_msg);

// Validates Mode-S CRC-24 over a 14-byte frame. Returns 1 if valid, 0 otherwise.
int32_t airwave_rs_adsb_verify_crc24(const uint8_t frame[14]);

// Validates AX.25 CRC-16/CCITT (FCS) over frame bytes. Returns 1 if valid, 0 otherwise.
int32_t airwave_rs_ax25_verify_fcs(const uint8_t* data, size_t len);

// Decodes a 6-bit armored AIS payload (Class A 1/2/3 or Class B 18). Returns 1 on success, 0 otherwise.
int32_t airwave_rs_decode_ais_payload(
    const uint8_t* payload,
    size_t len,
    int32_t fill_bits,
    AirwaveRsAisReport* out_report);

// Decodes an AX.25 UI APRS frame with trailing 2-byte FCS. Returns 1 on success, 0 otherwise.
int32_t airwave_rs_decode_aprs_ax25(
    const uint8_t* frame,
    size_t len,
    AirwaveRsAprsPacket* out_pkt);

#ifdef __cplusplus
}
#endif
