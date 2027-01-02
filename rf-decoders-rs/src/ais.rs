//! Marine AIS 6-bit armored payload decoder (Class A 1/2/3 & Class B 18).

#[derive(Debug, Clone, PartialEq)]
pub struct AisReport {
    pub msg_type: u8,
    pub mmsi: u32,
    pub nav_status: Option<u8>,
    pub sog_knots: Option<f64>,
    pub cog_deg: Option<f64>,
    pub lat: Option<f64>,
    pub lon: Option<f64>,
}

fn bits_from_payload(payload: &str, fill_bits: usize) -> Option<Vec<u8>> {
    if fill_bits > 5 || payload.is_empty() {
        return None;
    }
    let mut bits = Vec::with_capacity(payload.len() * 6);
    for ch in payload.bytes() {
        let val = match ch {
            48..=87 => ch - 48,
            96..=119 => ch - 56,
            _ => return None,
        };
        for shift in (0..6).rev() {
            bits.push((val >> shift) & 1);
        }
    }
    if fill_bits >= bits.len() {
        return None;
    }
    if fill_bits > 0 {
        bits.truncate(bits.len() - fill_bits);
    }
    Some(bits)
}

fn read_u(bits: &[u8], start: usize, len: usize) -> u32 {
    let mut val = 0u32;
    for &b in &bits[start..start + len] {
        val = (val << 1) | (b as u32);
    }
    val
}

fn read_s(bits: &[u8], start: usize, len: usize) -> i32 {
    let val = read_u(bits, start, len);
    let sign_bit = 1u32 << (len - 1);
    if (val & sign_bit) != 0 {
        (val as i32) - (1i32 << len)
    } else {
        val as i32
    }
}

pub fn decode_6bit_payload(payload: &str, fill_bits: usize) -> Option<AisReport> {
    let bits = bits_from_payload(payload, fill_bits)?;
    if bits.len() < 168 {
        return None;
    }
    let msg_type = read_u(&bits, 0, 6) as u8;
    let mmsi = read_u(&bits, 8, 30);

    match msg_type {
        1..=3 => {
            let nav_status = read_u(&bits, 38, 4) as u8;
            let sog = read_u(&bits, 50, 10) as f64 / 10.0;
            let lon_raw = read_s(&bits, 61, 28);
            let lat_raw = read_s(&bits, 89, 27);
            let cog = read_u(&bits, 116, 12) as f64 / 10.0;
            let lat = if lat_raw == 0x341_2140 {
                None
            } else {
                let v = lat_raw as f64 / 600_000.0;
                if !(-90.0..=90.0).contains(&v) {
                    return None;
                }
                Some(v)
            };
            let lon = if lon_raw == 0x679_1AC0 {
                None
            } else {
                let v = lon_raw as f64 / 600_000.0;
                if !(-180.0..=180.0).contains(&v) {
                    return None;
                }
                Some(v)
            };
            Some(AisReport {
                msg_type,
                mmsi,
                nav_status: Some(nav_status),
                sog_knots: if sog >= 102.3 { None } else { Some(sog) },
                cog_deg: if cog >= 360.0 { None } else { Some(cog) },
                lat,
                lon,
            })
        }
        18 => {
            let sog = read_u(&bits, 46, 10) as f64 / 10.0;
            let lon_raw = read_s(&bits, 57, 28);
            let lat_raw = read_s(&bits, 85, 27);
            let cog = read_u(&bits, 112, 12) as f64 / 10.0;
            let lat = if lat_raw == 0x341_2140 {
                None
            } else {
                let v = lat_raw as f64 / 600_000.0;
                if !(-90.0..=90.0).contains(&v) {
                    return None;
                }
                Some(v)
            };
            let lon = if lon_raw == 0x679_1AC0 {
                None
            } else {
                let v = lon_raw as f64 / 600_000.0;
                if !(-180.0..=180.0).contains(&v) {
                    return None;
                }
                Some(v)
            };
            Some(AisReport {
                msg_type,
                mmsi,
                nav_status: None,
                sog_knots: if sog >= 102.3 { None } else { Some(sog) },
                cog_deg: if cog >= 360.0 { None } else { Some(cog) },
                lat,
                lon,
            })
        }
        _ => None,
    }
}
