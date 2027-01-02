//! C ABI bridge matching `include/airwave_rf_rs.h`.

use std::panic::{catch_unwind, AssertUnwindSafe};
use std::slice;

use crate::adsb::{self, AdsbMessage};
use crate::ais;
use crate::aprs;

#[repr(C)]
#[derive(Copy, Clone, Default)]
pub struct AirwaveRsAdsbMsg {
    pub icao: u32,
    pub type_code: u8,
    pub has_altitude: u8,
    pub has_position: u8,
    pub has_velocity: u8,
    pub altitude_ft: i32,
    pub vertical_rate_fpm: i32,
    pub lat: f64,
    pub lon: f64,
    pub groundspeed_kt: f64,
    pub heading_deg: f64,
    pub callsign: [u8; 10],
    pub _pad: [u8; 6],
}

#[repr(C)]
#[derive(Copy, Clone, Default)]
pub struct AirwaveRsAisReport {
    pub message_type: u8,
    pub nav_status: u8,
    pub has_position: u8,
    pub _pad: u8,
    pub mmsi: u32,
    pub sog_knots: f64,
    pub cog_deg: f64,
    pub lat: f64,
    pub lon: f64,
}

#[repr(C)]
#[derive(Copy, Clone)]
pub struct AirwaveRsAprsPacket {
    pub has_position: u8,
    pub symbol_table: u8,
    pub symbol_code: u8,
    pub digi_count: u8,
    pub _pad: u32,
    pub lat: f64,
    pub lon: f64,
    pub source: [u8; 16],
    pub dest: [u8; 16],
    pub digis: [[u8; 16]; 8],
    pub comment: [u8; 128],
}

impl Default for AirwaveRsAprsPacket {
    fn default() -> Self {
        Self {
            has_position: 0,
            symbol_table: b'/',
            symbol_code: b'>',
            digi_count: 0,
            _pad: 0,
            lat: 0.0,
            lon: 0.0,
            source: [0u8; 16],
            dest: [0u8; 16],
            digis: [[0u8; 16]; 8],
            comment: [0u8; 128],
        }
    }
}

const _: () = assert!(std::mem::size_of::<AirwaveRsAdsbMsg>() == 64);
const _: () = assert!(std::mem::size_of::<AirwaveRsAisReport>() == 40);
const _: () = assert!(std::mem::size_of::<AirwaveRsAprsPacket>() == 312);

fn copy_c_str(dst: &mut [u8], src: &str) {
    dst.fill(0);
    if dst.is_empty() {
        return;
    }
    let bytes = src.as_bytes();
    let copy_len = bytes.len().min(dst.len() - 1);
    dst[..copy_len].copy_from_slice(&bytes[..copy_len]);
}

fn to_c_msg(msg: &AdsbMessage) -> AirwaveRsAdsbMsg {
    let mut out = AirwaveRsAdsbMsg {
        icao: msg.icao,
        type_code: msg.type_code,
        has_altitude: if msg.altitude_ft.is_some() { 1 } else { 0 },
        has_position: if msg.lat.is_some() && msg.lon.is_some() { 1 } else { 0 },
        has_velocity: if msg.groundspeed_kt.is_some() || msg.vertical_rate_fpm.is_some() { 1 } else { 0 },
        altitude_ft: msg.altitude_ft.unwrap_or(0),
        vertical_rate_fpm: msg.vertical_rate_fpm.unwrap_or(0),
        lat: msg.lat.unwrap_or(0.0),
        lon: msg.lon.unwrap_or(0.0),
        groundspeed_kt: msg.groundspeed_kt.unwrap_or(0.0),
        heading_deg: msg.heading_deg.unwrap_or(0.0),
        callsign: [0u8; 10],
        _pad: [0u8; 6],
    };
    copy_c_str(&mut out.callsign, &msg.callsign);
    out
}

#[no_mangle]
pub extern "C" fn airwave_rs_decode_adsb_iq(
    iq_interleaved: *const f32,
    num_samples: usize,
    ref_lat: f64,
    ref_lon: f64,
    out_msgs: *mut AirwaveRsAdsbMsg,
    max_out: usize,
) -> usize {
    catch_unwind(AssertUnwindSafe(|| {
        if iq_interleaved.is_null()
            || out_msgs.is_null()
            || num_samples == 0
            || max_out == 0
            || !iq_interleaved.is_aligned()
            || !out_msgs.is_aligned()
            || !ref_lat.is_finite()
            || !ref_lon.is_finite()
        {
            return 0;
        }
        let Some(iq_len) = num_samples.checked_mul(2) else {
            return 0;
        };
        if iq_len > (isize::MAX as usize) / std::mem::size_of::<f32>()
            || max_out > (isize::MAX as usize) / std::mem::size_of::<AirwaveRsAdsbMsg>()
        {
            return 0;
        }
        let iq = unsafe { slice::from_raw_parts(iq_interleaved, iq_len) };
        let out = unsafe { slice::from_raw_parts_mut(out_msgs, max_out) };
        let frames = adsb::detect_preambles_iq(iq);
        let mut written = 0;
        for fr in &frames {
            if written >= max_out {
                break;
            }
            if let Some(msg) = adsb::decode_df17(fr, ref_lat, ref_lon) {
                out[written] = to_c_msg(&msg);
                written += 1;
            }
        }
        written
    }))
    .unwrap_or(0)
}

#[no_mangle]
pub extern "C" fn airwave_rs_decode_adsb_frame(
    frame: *const u8,
    ref_lat: f64,
    ref_lon: f64,
    out_msg: *mut AirwaveRsAdsbMsg,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        if frame.is_null()
            || out_msg.is_null()
            || !out_msg.is_aligned()
            || !ref_lat.is_finite()
            || !ref_lon.is_finite()
        {
            return 0;
        }
        let bytes = unsafe { slice::from_raw_parts(frame, 14) };
        let arr: [u8; 14] = match bytes.try_into() {
            Ok(a) => a,
            Err(_) => return 0,
        };
        match adsb::decode_df17(&arr, ref_lat, ref_lon) {
            Some(msg) => {
                unsafe { *out_msg = to_c_msg(&msg) };
                1
            }
            None => 0,
        }
    }))
    .unwrap_or(0)
}

#[no_mangle]
pub extern "C" fn airwave_rs_adsb_verify_crc24(frame: *const u8) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        if frame.is_null() {
            return 0;
        }
        let bytes = unsafe { slice::from_raw_parts(frame, 14) };
        let arr: [u8; 14] = match bytes.try_into() {
            Ok(a) => a,
            Err(_) => return 0,
        };
        if adsb::verify_crc24(&arr) { 1 } else { 0 }
    }))
    .unwrap_or(0)
}

#[no_mangle]
pub extern "C" fn airwave_rs_ax25_verify_fcs(data: *const u8, len: usize) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        if data.is_null() || len == 0 || len > (isize::MAX as usize) {
            return 0;
        }
        let bytes = unsafe { slice::from_raw_parts(data, len) };
        if aprs::verify_fcs(bytes) { 1 } else { 0 }
    }))
    .unwrap_or(0)
}

#[no_mangle]
pub extern "C" fn airwave_rs_decode_ais_payload(
    payload: *const u8,
    len: usize,
    fill_bits: i32,
    out_report: *mut AirwaveRsAisReport,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        if payload.is_null()
            || out_report.is_null()
            || !out_report.is_aligned()
            || len == 0
            || len > (isize::MAX as usize)
            || !(0..=5).contains(&fill_bits)
        {
            return 0;
        }
        let bytes = unsafe { slice::from_raw_parts(payload, len) };
        let Ok(s) = std::str::from_utf8(bytes) else {
            return 0;
        };
        let Some(rep) = ais::decode_6bit_payload(s, fill_bits as usize) else {
            return 0;
        };
        let c_rep = AirwaveRsAisReport {
            message_type: rep.msg_type,
            nav_status: rep.nav_status.unwrap_or(15),
            has_position: if rep.lat.is_some() && rep.lon.is_some() { 1 } else { 0 },
            _pad: 0,
            mmsi: rep.mmsi,
            sog_knots: rep.sog_knots.unwrap_or(0.0),
            cog_deg: rep.cog_deg.unwrap_or(0.0),
            lat: rep.lat.unwrap_or(0.0),
            lon: rep.lon.unwrap_or(0.0),
        };
        unsafe { *out_report = c_rep };
        1
    }))
    .unwrap_or(0)
}

#[no_mangle]
pub extern "C" fn airwave_rs_decode_aprs_ax25(
    frame: *const u8,
    len: usize,
    out_pkt: *mut AirwaveRsAprsPacket,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        if frame.is_null()
            || out_pkt.is_null()
            || !out_pkt.is_aligned()
            || len < 18
            || len > (isize::MAX as usize)
        {
            return 0;
        }
        let bytes = unsafe { slice::from_raw_parts(frame, len) };
        let Some(pkt) = aprs::decode_ax25_frame(bytes) else {
            return 0;
        };
        let mut out = AirwaveRsAprsPacket {
            has_position: if pkt.lat.is_some() && pkt.lon.is_some() { 1 } else { 0 },
            symbol_table: if pkt.symbol_table.is_ascii() { pkt.symbol_table as u8 } else { b'/' },
            symbol_code: if pkt.symbol_code.is_ascii() { pkt.symbol_code as u8 } else { b'>' },
            digi_count: pkt.digipeaters.len().min(8) as u8,
            _pad: 0,
            lat: pkt.lat.unwrap_or(0.0),
            lon: pkt.lon.unwrap_or(0.0),
            source: [0u8; 16],
            dest: [0u8; 16],
            digis: [[0u8; 16]; 8],
            comment: [0u8; 128],
        };
        copy_c_str(&mut out.source, &pkt.source);
        copy_c_str(&mut out.dest, &pkt.dest);
        for (i, d) in pkt.digipeaters.iter().take(8).enumerate() {
            copy_c_str(&mut out.digis[i], d);
        }
        copy_c_str(&mut out.comment, &pkt.comment);
        unsafe { *out_pkt = out };
        1
    }))
    .unwrap_or(0)
}
