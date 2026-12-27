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

#[test]
fn decodes_adsb_tc19_velocity() {
    let mut vel_frame = [0u8; 14];
    vel_frame[0] = 0x8D;
    vel_frame[1] = 0x40;
    vel_frame[2] = 0x09;
    vel_frame[3] = 0x3E;
    vel_frame[4] = (19u8 << 3) | 1u8;
    vel_frame[5] = (1u8 << 2) | ((101u16 >> 8) as u8);
    vel_frame[6] = (101u16 & 0xFF) as u8;
    vel_frame[7] = (101u16 >> 3) as u8;
    vel_frame[8] = ((101u16 & 0x07) << 5) as u8;
    let crc = adsb::crc24(&vel_frame[..11]);
    vel_frame[11] = ((crc >> 16) & 0xFF) as u8;
    vel_frame[12] = ((crc >> 8) & 0xFF) as u8;
    vel_frame[13] = (crc & 0xFF) as u8;

    let msg = adsb::decode_df17(&vel_frame, 51.0, 1.0).expect("valid TC19");
    assert!((msg.groundspeed_kt.unwrap() - 141.42).abs() < 1.0);
    assert!((msg.heading_deg.unwrap() - 315.0).abs() < 1.0);
}

#[test]
fn ffi_decodes_ais_and_aprs() {
    use airwave_rf_decoders::ffi::{
        airwave_rs_decode_ais_payload, airwave_rs_decode_aprs_ax25, AirwaveRsAisReport,
        AirwaveRsAprsPacket,
    };

    let ais_payload = b"15M67FC000G?ufbE`FepT@3n00Sa";
    let mut rep = AirwaveRsAisReport::default();
    assert_eq!(
        airwave_rs_decode_ais_payload(ais_payload.as_ptr(), ais_payload.len(), 0, &mut rep),
        1
    );
    assert_eq!(rep.message_type, 1);
    assert_eq!(rep.mmsi, 366053209);
    assert_eq!(rep.has_position, 1);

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
    body.extend_from_slice(&encode_addr("CN8XX", 9, false));
    body.extend_from_slice(&encode_addr("WIDE1", 1, true));
    body.extend_from_slice(&[0x03, 0xF0]);
    body.extend_from_slice(b"!3106.14N/00400.71W>Atlas");
    let fcs = aprs::crc16_ccitt(&body);
    body.extend_from_slice(&fcs.to_le_bytes());

    let mut pkt = AirwaveRsAprsPacket::default();
    assert_eq!(airwave_rs_decode_aprs_ax25(body.as_ptr(), body.len(), &mut pkt), 1);
    assert_eq!(pkt.has_position, 1);
    assert_eq!(pkt.digi_count, 1);
    assert_eq!(pkt.symbol_table, b'/');
    assert_eq!(pkt.symbol_code, b'>');
    assert!((pkt.lat - 31.1023).abs() < 0.01);
}
