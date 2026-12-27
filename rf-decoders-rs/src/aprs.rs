//! AX.25 / APRS frame CRC-16/CCITT and uncompressed position report decoder.

#[derive(Debug, Clone, PartialEq)]
pub struct AprsPacket {
    pub dest: String,
    pub source: String,
    pub digipeaters: Vec<String>,
    pub lat: Option<f64>,
    pub lon: Option<f64>,
    pub symbol_table: char,
    pub symbol_code: char,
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

fn parse_ddmm(s: &str, deg_digits: usize, pos_dir: char, neg_dir: char) -> Option<f64> {
    if !s.is_ascii() || s.len() != deg_digits + 6 {
        return None;
    }
    let bytes = s.as_bytes();
    if bytes[deg_digits + 2] != b'.' {
        return None;
    }
    if !bytes[..deg_digits].iter().all(|b| b.is_ascii_digit())
        || !bytes[deg_digits..deg_digits + 2].iter().all(|b| b.is_ascii_digit())
        || !bytes[deg_digits + 3..deg_digits + 5].iter().all(|b| b.is_ascii_digit())
    {
        return None;
    }
    let dir = bytes[deg_digits + 5] as char;
    if dir != pos_dir && dir != neg_dir {
        return None;
    }
    let deg: f64 = s[..deg_digits].parse().ok()?;
    let min: f64 = s[deg_digits..deg_digits + 5].parse().ok()?;
    if !(0.0..60.0).contains(&min) {
        return None;
    }
    let mut val = deg + min / 60.0;
    let max_abs = if deg_digits == 2 { 90.0 } else { 180.0 };
    if val > max_abs {
        return None;
    }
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
    let mut saw_last = false;
    while pos + 7 <= body.len() && addrs.len() < 10 {
        let (addr, last) = decode_ax25_addr(&body[pos..pos + 7]);
        addrs.push(addr);
        pos += 7;
        if last {
            saw_last = true;
            break;
        }
    }
    if !saw_last || addrs.len() < 2 || pos + 2 > body.len() {
        return None;
    }
    // Require AX.25 UI frame Control (0x03) and No-Layer-3 PID (0xF0)
    if body[pos] != 0x03 || body[pos + 1] != 0xF0 {
        return None;
    }
    let info = &body[pos + 2..];
    let (lat, lon, symbol_table, symbol_code, comment) =
        if matches!(info.first(), Some(b'!') | Some(b'=')) {
            let rest = &info[1..];
            if rest.len() >= 19 && rest[..19].is_ascii() {
                let lat = std::str::from_utf8(&rest[..8])
                    .ok()
                    .and_then(|s| parse_ddmm(s, 2, 'N', 'S'));
                let sym_tbl = rest[8] as char;
                let lon = std::str::from_utf8(&rest[9..18])
                    .ok()
                    .and_then(|s| parse_ddmm(s, 3, 'E', 'W'));
                let sym_code = rest[18] as char;
                (
                    lat,
                    lon,
                    sym_tbl,
                    sym_code,
                    String::from_utf8_lossy(&rest[19..]).trim().to_string(),
                )
            } else {
                (None, None, '/', '>', String::from_utf8_lossy(rest).trim().to_string())
            }
        } else {
            (None, None, '/', '>', String::from_utf8_lossy(info).trim().to_string())
        };

    Some(AprsPacket {
        dest: addrs[0].clone(),
        source: addrs[1].clone(),
        digipeaters: addrs[2..].to_vec(),
        lat,
        lon,
        symbol_table,
        symbol_code,
        comment,
    })
}
