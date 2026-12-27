use airwave_rf_decoders::{adsb, ais, aprs};

fn hex_to_bytes<const N: usize>(hex: &str) -> [u8; N] {
    let mut out = [0u8; N];
    for i in 0..N {
        out[i] = u8::from_str_radix(&hex[i * 2..i * 2 + 2], 16).unwrap();
    }
    out
}

#[test]
fn decodes_adsb_klm1023_and_altitude() {
    let call_frame: [u8; 14] = hex_to_bytes("8D4840D6202CC371C32CE0576098");
    let msg = adsb::decode_df17(&call_frame, 52.25, 3.9).expect("valid DF17");
    assert_eq!(msg.icao, 0x4840D6);
    assert_eq!(msg.type_code, 4);
    assert_eq!(msg.callsign, "KLM1023");

    let pos_frame: [u8; 14] = hex_to_bytes("8D40621D58C382D690C8AC2863A7");
    let pos = adsb::decode_df17(&pos_frame, 52.25, 3.9).expect("valid DF17 pos");
    assert_eq!(pos.icao, 0x40621D);
    assert_eq!(pos.altitude_ft, Some(38000));
    assert!(pos.lat.unwrap() > 50.0 && pos.lat.unwrap() < 55.0);

    // Reject single-bit corruption cleanly.
    let mut bad = call_frame;
    bad[5] ^= 0x01;
    assert!(!adsb::verify_crc24(&bad));
    assert!(adsb::decode_df17(&bad, 52.25, 3.9).is_none());
}

#[test]
fn detects_adsb_preamble_from_interleaved_iq() {
    let frame: [u8; 14] = hex_to_bytes("8D4840D6202CC371C32CE0576098");
    let mut iq = vec![0.0f32; 2000 * 2];
    let start = 120;
    let set_hi = |buf: &mut [f32], s: usize| {
        buf[s * 2] = 0.85;
        buf[s * 2 + 1] = 0.0;
    };
    for off in [0, 2, 7, 9] {
        set_hi(&mut iq, start + off);
    }
    for b in 0..112 {
        let bit = (frame[b / 8] >> (7 - (b % 8))) & 1;
        let s0 = start + 16 + b * 2;
        if bit == 1 {
            set_hi(&mut iq, s0);
        } else {
            set_hi(&mut iq, s0 + 1);
        }
    }
    let found = adsb::detect_preambles_iq(&iq);
    assert_eq!(found.len(), 1);
    let msg = adsb::decode_df17(&found[0], 52.25, 3.9).unwrap();
    assert_eq!(msg.callsign, "KLM1023");
}

#[test]
fn decodes_aprs_ax25_with_fcs() {
    let encode_addr = |call: &str, ssid: u8, last: bool| -> [u8; 7] {
        let mut out = [b' ' << 1; 7];
        for (i, ch) in call.bytes().take(6).enumerate() {
            out[i] = ch << 1;
        }
        out[6] = 0x60 | ((ssid & 0x0F) << 1) | if last { 1 } else { 0 };
        out
    };
    let mut body = Vec::new();
    body.extend_from_slice(&encode_addr("APRS", 0, false));
    body.extend_from_slice(&encode_addr("M0ABC", 9, true));
    body.extend_from_slice(&[0x03, 0xF0]);
    body.extend_from_slice(b"!5107.67N/00118.80E>Overland test");
    let fcs = aprs::crc16_ccitt(&body);
    body.extend_from_slice(&fcs.to_le_bytes());

    let pkt = aprs::decode_ax25_frame(&body).expect("valid AX.25 frame");
    assert_eq!(pkt.source, "M0ABC-9");
    assert!((pkt.lat.unwrap() - 51.1278).abs() < 0.01);
    assert!((pkt.lon.unwrap() - 1.3133).abs() < 0.01);
    assert!(pkt.comment.contains("Overland"));
}

#[test]
fn decodes_ais_class_a_payload() {
    let r = ais::decode_6bit_payload("15M67FC000G?ufbE`FepT@3n00Sa", 0).expect("valid AIS");
    assert_eq!(r.msg_type, 1);
    assert_eq!(r.mmsi, 366053209);
    assert!(r.lat.is_some() && r.lon.is_some());
}

#[test]
fn aprs_handles_multibyte_utf8_without_panicking() {
    let encode_addr = |call: &str, ssid: u8, last: bool| -> [u8; 7] {
        let mut out = [b' ' << 1; 7];
        for (i, ch) in call.bytes().take(6).enumerate() {
            out[i] = ch << 1;
        }
        out[6] = 0x60 | ((ssid & 0x0F) << 1) | if last { 1 } else { 0 };
        out
    };
    let mut body = Vec::new();
    body.extend_from_slice(&encode_addr("APRS", 0, false));
    body.extend_from_slice(&encode_addr("M0XYZ", 1, true));
    body.extend_from_slice(&[0x03, 0xF0]);
    body.extend_from_slice("!\u{00E9}\u{00E9}\u{00E9}\u{00E9}\u{00E9}\u{00E9}\u{00E9}\u{00E9}\u{00E9}\u{00E9}\u{00E9}".as_bytes());
    let fcs = aprs::crc16_ccitt(&body);
    body.extend_from_slice(&fcs.to_le_bytes());

    let pkt = aprs::decode_ax25_frame(&body).expect("should not panic on UTF-8 bytes");
    assert!(pkt.lat.is_none() && pkt.lon.is_none());
}

#[test]
fn ais_rejects_invalid_armor_and_fill_bits() {
    let base = "15M67FC000G?ufbE`FepT@3n00Sa";
    assert!(ais::decode_6bit_payload(base, 6).is_none());
    for bad in ['X', '_', ' ', '\x7F'] {
        let mut chars: Vec<char> = base.chars().collect();
        chars[5] = bad;
        let mutated: String = chars.into_iter().collect();
        assert!(ais::decode_6bit_payload(&mutated, 0).is_none(), "expected reject for {bad:?}");
    }
}

#[test]
fn ffi_rejects_overflow_sample_count() {
    use airwave_rf_decoders::ffi::{airwave_rs_decode_adsb_iq, AirwaveRsAdsbMsg};
    let iq = [0.0f32; 4];
    let mut out = [AirwaveRsAdsbMsg::default(); 2];
    assert_eq!(
        airwave_rs_decode_adsb_iq(iq.as_ptr(), usize::MAX, 51.0, 1.0, out.as_mut_ptr(), 2),
        0
    );
}
