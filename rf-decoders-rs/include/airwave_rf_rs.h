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
    uint8_t _pad;
    int32_t altitude_ft;
    double lat;
    double lon;
    char callsign[10];  // null-terminated up to 8 chars
} AirwaveRsAdsbMsg;

// Scans 2 MSPS interleaved float IQ (iq_interleaved has 2 * num_samples floats)
// for CRC-24 verified Mode-S DF17 frames and writes up to max_out decoded messages.
// Returns total number of decoded messages written.
size_t airwave_rs_decode_adsb_iq(
    const float* iq_interleaved,
    size_t num_samples,
    double ref_lat,
    double ref_lon,
    AirwaveRsAdsbMsg* out_msgs,
    size_t max_out);

// Decodes a single 14-byte DF17 Mode-S frame. Returns 1 on valid CRC-24 & decode, 0 otherwise.
int32_t airwave_rs_decode_adsb_frame(
    const uint8_t frame[14],
    double ref_lat,
    double ref_lon,
    AirwaveRsAdsbMsg* out_msg);

// Validates Mode-S CRC-24 over a 14-byte frame. Returns 1 if valid, 0 otherwise.
int32_t airwave_rs_adsb_verify_crc24(const uint8_t frame[14]);

// Validates AX.25 CRC-16/CCITT (FCS) over frame bytes. Returns 1 if valid, 0 otherwise.
int32_t airwave_rs_ax25_verify_fcs(const uint8_t* data, size_t len);

#ifdef __cplusplus
}
#endif
