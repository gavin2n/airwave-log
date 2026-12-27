//! AX.25 / APRS frame CRC-16/CCITT and uncompressed position report decoder.

#[derive(Debug, Clone, PartialEq)]
pub struct AprsPacket {
    pub dest: String,
    pub source: String,
    pub digipeaters: Vec<String>,
    pub lat: Option<f64>,
    pub lon: Option<f64>,
    pub comment: String,
}

/// AX.25 CRC-16/CCITT (reflected poly 0x8408, init 0xFFFF, xorout 0xFFFF).
pub fn crc16_ccitt(data: &[u8]) -> u16 {
    let mut crc: u16 = 0xFFFF;
    for &b in data {
        crc ^= b as u16;
        for _ in 0..8 {
            if (crc & 1) != 0 {
                crc = (crc >> 1) ^ 0x8408;
            } else {
                crc >>= 1;
            }
        }
    }
    !crc
}

pub fn verify_fcs(frame_with_fcs: &[u8]) -> bool {
    if frame_with_fcs.len() < 18 {
        return false;
    }
    let body = &frame_with_fcs[..frame_with_fcs.len() - 2];
    let fcs = u16::from_le_bytes([
        frame_with_fcs[frame_with_fcs.len() - 2],
        frame_with_fcs[frame_with_fcs.len() - 1],
    ]);
    crc16_ccitt(body) == fcs
}

fn decode_ax25_addr(slice: &[u8]) -> (String, bool) {
    let mut call = String::with_capacity(6);
    for &b in &slice[..6] {
        let ch = (b >> 1) as char;
        if ch != ' ' {
            call.push(ch);
        }
    }
    let ssid = (slice[6] >> 1) & 0x0F;
    if ssid > 0 {
        call.push('-');
        call.push_str(&ssid.to_string());
    }
    let last = (slice[6] & 0x01) != 0;
    (call, last)
}

fn parse_ddmm(s: &str, deg_digits: usize, neg_dir: char) -> Option<f64> {
    if s.len() < deg_digits + 6 {
        return None;
    }
    let deg: f64 = s[..deg_digits].parse().ok()?;
    let min: f64 = s[deg_digits..s.len() - 1].parse().ok()?;
    let dir = s.chars().last()?;
    let mut val = deg + min / 60.0;
    if dir == neg_dir {
        val = -val;
    }
    Some(val)
}

pub fn decode_ax25_frame(frame_with_fcs: &[u8]) -> Option<AprsPacket> {
    if !verify_fcs(frame_with_fcs) {
        return None;
    }
    let body = &frame_with_fcs[..frame_with_fcs.len() - 2];
    let mut pos = 0;
    let mut addrs = Vec::new();
    while pos + 7 <= body.len() {
        let (addr, last) = decode_ax25_addr(&body[pos..pos + 7]);
        addrs.push(addr);
        pos += 7;
        if last {
            break;
        }
    }
    if addrs.len() < 2 || pos + 2 > body.len() {
        return None;
    }
    // Skip Control (0x03) and PID (0xF0) bytes
    let info = std::str::from_utf8(&body[pos + 2..]).ok()?;
    let (lat, lon, comment) = if info.starts_with('!') || info.starts_with('=') {
        let rest = &info[1..];
        if rest.len() >= 19 {
            let lat = parse_ddmm(&rest[..8], 2, 'S');
            let lon = parse_ddmm(&rest[9..18], 3, 'W');
            (lat, lon, rest[19..].trim().to_string())
        } else {
            (None, None, rest.trim().to_string())
        }
    } else {
        (None, None, info.trim().to_string())
    };

    Some(AprsPacket {
        dest: addrs[0].clone(),
        source: addrs[1].clone(),
        digipeaters: addrs[2..].to_vec(),
        lat,
        lon,
        comment,
    })
}
