//! Mode-S DF17 ADS-B decoder (CRC-24, callsign, Gillham/12-bit altitude, local CPR).

const CALLSIGN_CHARSET: &[u8; 64] =
    b"#ABCDEFGHIJKLMNOPQRSTUVWXYZ#####_###############0123456789######";

#[derive(Debug, Clone, PartialEq)]
pub struct AdsbMessage {
    pub icao: u32,
    pub type_code: u8,
    pub callsign: String,
    pub altitude_ft: Option<i32>,
    pub lat: Option<f64>,
    pub lon: Option<f64>,
    pub groundspeed_kt: Option<f64>,
    pub heading_deg: Option<f64>,
    pub vertical_rate_fpm: Option<i32>,
}

/// Mode-S CRC-24 using generator polynomial 0xFFF409.
pub fn crc24(msg: &[u8]) -> u32 {
    const POLY: u32 = 0x00FF_F409;
    let mut rem: u32 = 0;
    for &byte in msg {
        rem ^= (byte as u32) << 16;
        for _ in 0..8 {
            rem <<= 1;
            if (rem & 0x0100_0000) != 0 {
                rem ^= POLY;
            }
        }
        rem &= 0x00FF_FFFF;
    }
    rem
}

pub fn verify_crc24(frame: &[u8; 14]) -> bool {
    let computed = crc24(&frame[..11]);
    let trailing = ((frame[11] as u32) << 16) | ((frame[12] as u32) << 8) | (frame[13] as u32);
    computed == trailing
}

fn cpr_mod(x: f64, y: f64) -> f64 {
    x - y * (x / y).floor()
}

fn nl(lat: f64) -> i32 {
    let a = lat.abs();
    if a == 0.0 {
        return 59;
    }
    if (a - 87.0).abs() < 1e-6 {
        return 2;
    }
    if a > 87.0 {
        return 1;
    }
    let nz = 15.0_f64;
    let cos_lat = lat.to_radians().cos();
    let num = 1.0 - (std::f64::consts::PI / (2.0 * nz)).cos();
    let den = cos_lat * cos_lat;
    if den <= 1e-12 {
        return 1;
    }
    let ratio = 1.0 - num / den;
    if ratio <= -1.0 {
        return 1;
    }
    let val = (2.0 * std::f64::consts::PI) / ratio.acos();
    val.floor().clamp(1.0, 59.0) as i32
}

fn decode_cpr_local(lat_cpr: u32, lon_cpr: u32, odd: bool, ref_lat: f64, ref_lon: f64) -> (f64, f64) {
    let dlat = if odd { 360.0 / 59.0 } else { 360.0 / 60.0 };
    let yz = (lat_cpr as f64) / 131072.0;
    let j = (ref_lat / dlat).floor() + (0.5 + cpr_mod(ref_lat, dlat) / dlat - yz).floor();
    let lat = dlat * (j + yz);

    let nl_val = nl(lat) - if odd { 1 } else { 0 };
    let ni = nl_val.max(1) as f64;
    let dlon = 360.0 / ni;
    let xz = (lon_cpr as f64) / 131072.0;
    let m = (ref_lon / dlon).floor() + (0.5 + cpr_mod(ref_lon, dlon) / dlon - xz).floor();
    let mut lon = dlon * (m + xz);
    while lon > 180.0 {
        lon -= 360.0;
    }
    while lon < -180.0 {
        lon += 360.0;
    }
    (lat, lon)
}

fn decode_altitude_ft(alt_code: u16) -> Option<i32> {
    if alt_code == 0 {
        return None;
    }
    let q_bit = (alt_code & 0x0010) != 0;
    if !q_bit {
        return None;
    }
    // Remove Q-bit (bit 4) to form 11-bit integer n; altitude = n * 25 - 1000 ft.
    let n = (((alt_code & 0x0FE0) >> 1) | (alt_code & 0x000F)) as i32;
    Some(n * 25 - 1000)
}

pub fn decode_df17(frame: &[u8; 14], ref_lat: f64, ref_lon: f64) -> Option<AdsbMessage> {
    let df = (frame[0] >> 3) & 0x1F;
    if (df != 17 && df != 18) || !verify_crc24(frame) {
        return None;
    }
    let icao = ((frame[1] as u32) << 16) | ((frame[2] as u32) << 8) | (frame[3] as u32);
    let me = &frame[4..11];
    let tc = (me[0] >> 3) & 0x1F;

    let mut msg = AdsbMessage {
        icao,
        type_code: tc,
        callsign: String::new(),
        altitude_ft: None,
        lat: None,
        lon: None,
        groundspeed_kt: None,
        heading_deg: None,
        vertical_rate_fpm: None,
    };

    if (1..=4).contains(&tc) {
        // Aircraft identification (8 x 6-bit chars starting at bit 8 of ME)
        let mut chars_u64: u64 = 0;
        for &b in &me[1..7] {
            chars_u64 = (chars_u64 << 8) | (b as u64);
        }
        let mut cs = String::with_capacity(8);
        for i in 0..8 {
            let idx = ((chars_u64 >> ((7 - i) * 6)) & 0x3F) as usize;
            let ch = CALLSIGN_CHARSET[idx] as char;
            if ch != '#' && ch != '_' {
                cs.push(ch);
            }
        }
        msg.callsign = cs.trim().to_string();
    } else if (9..=18).contains(&tc) {
        let alt_code = (((me[1] as u16) << 4) | (((me[2] as u16) >> 4) & 0x0F)) & 0x0FFF;
        msg.altitude_ft = decode_altitude_ft(alt_code);
        let odd = ((me[2] >> 2) & 0x01) != 0;
        let lat_cpr = (((me[2] as u32) & 0x03) << 15)
            | ((me[3] as u32) << 7)
            | (((me[4] as u32) >> 1) & 0x7F);
        let lon_cpr = (((me[4] as u32) & 0x01) << 16) | ((me[5] as u32) << 8) | (me[6] as u32);
        let (lat, lon) = decode_cpr_local(lat_cpr, lon_cpr, odd, ref_lat, ref_lon);
        if (-90.0..=90.0).contains(&lat) && (-180.0..=180.0).contains(&lon) {
            msg.lat = Some(lat);
            msg.lon = Some(lon);
        }
    } else if tc == 19 {
        let subtype = me[0] & 0x07;
        if subtype == 1 || subtype == 2 {
            let ew_dir = (me[1] >> 2) & 0x01;
            let ew_vel = (((me[1] as i32) & 0x03) << 8) | (me[2] as i32);
            let ns_dir = (me[3] >> 7) & 0x01;
            let ns_vel = (((me[3] as i32) & 0x7F) << 3) | (((me[4] as i32) >> 5) & 0x07);
            if ew_vel > 0 && ns_vel > 0 {
                let scale = if subtype == 2 { 4 } else { 1 };
                let v_ew = (if ew_dir != 0 { -1.0 } else { 1.0 }) * ((ew_vel - 1) * scale) as f64;
                let v_ns = (if ns_dir != 0 { -1.0 } else { 1.0 }) * ((ns_vel - 1) * scale) as f64;
                msg.groundspeed_kt = Some(v_ew.hypot(v_ns));
                let mut hdg = v_ew.atan2(v_ns).to_degrees();
                if hdg < 0.0 {
                    hdg += 360.0;
                }
                msg.heading_deg = Some(hdg);
            }
            let vr_sign = (me[4] >> 3) & 0x01;
            let vr_raw = (((me[4] as i32) & 0x07) << 6) | (((me[5] as i32) >> 2) & 0x3F);
            if vr_raw > 0 {
                msg.vertical_rate_fpm = Some((if vr_sign != 0 { -1 } else { 1 }) * (vr_raw - 1) * 64);
            }
        }
    }

    Some(msg)
}

/// Scans interleaved 2 MSPS float IQ samples (`[I0, Q0, I1, Q1, ...]`) for valid DF17 frames.
pub fn detect_preambles_iq(iq_interleaved: &[f32]) -> Vec<[u8; 14]> {
    let n = iq_interleaved.len() / 2;
    const FRAME_SAMPLES: usize = 16 + 112 * 2;
    if n < FRAME_SAMPLES {
        return Vec::new();
    }

    let mut mag = Vec::with_capacity(n);
    for i in 0..n {
        let re = iq_interleaved[i * 2];
        let im = iq_interleaved[i * 2 + 1];
        mag.push(re.hypot(im));
    }

    let mut frames = Vec::new();
    let mut i = 0;
    while i + FRAME_SAMPLES <= n {
        let p0 = mag[i];
        let p2 = mag[i + 2];
        let p7 = mag[i + 7];
        let p9 = mag[i + 9];
        let high_min = p0.min(p2).min(p7).min(p9);
        if high_min < 0.25 {
            i += 1;
            continue;
        }
        let low_max = mag[i + 1]
            .max(mag[i + 3])
            .max(mag[i + 4])
            .max(mag[i + 5])
            .max(mag[i + 6])
            .max(mag[i + 8])
            .max(mag[i + 10])
            .max(mag[i + 11])
            .max(mag[i + 12])
            .max(mag[i + 13])
            .max(mag[i + 14])
            .max(mag[i + 15]);
        if low_max * 1.8 >= high_min {
            i += 1;
            continue;
        }

        let mut frame = [0u8; 14];
        for b in 0..112 {
            let s0 = mag[i + 16 + b * 2];
            let s1 = mag[i + 16 + b * 2 + 1];
            if s0 > s1 {
                frame[b / 8] |= 1u8 << (7 - (b % 8));
            }
        }
        if ((frame[0] >> 3) & 0x1F) == 17 && verify_crc24(&frame) {
            frames.push(frame);
            i += FRAME_SAMPLES;
        } else {
            i += 1;
        }
    }
    frames
}
