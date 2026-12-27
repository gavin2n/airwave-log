//! C ABI bridge matching `include/airwave_rf_rs.h`.

use std::panic::{catch_unwind, AssertUnwindSafe};
use std::slice;

use crate::adsb::{self, AdsbMessage};
use crate::aprs;

#[repr(C)]
#[derive(Copy, Clone, Default)]
pub struct AirwaveRsAdsbMsg {
    pub icao: u32,
    pub type_code: u8,
    pub has_altitude: u8,
    pub has_position: u8,
    pub _pad: u8,
    pub altitude_ft: i32,
    pub lat: f64,
    pub lon: f64,
    pub callsign: [u8; 10],
}

const _: () = assert!(std::mem::size_of::<AirwaveRsAdsbMsg>() == 48);

fn to_c_msg(msg: &AdsbMessage) -> AirwaveRsAdsbMsg {
    let mut out = AirwaveRsAdsbMsg {
        icao: msg.icao,
        type_code: msg.type_code,
        has_altitude: if msg.altitude_ft.is_some() { 1 } else { 0 },
        has_position: if msg.lat.is_some() && msg.lon.is_some() { 1 } else { 0 },
        _pad: 0,
        altitude_ft: msg.altitude_ft.unwrap_or(0),
        lat: msg.lat.unwrap_or(0.0),
        lon: msg.lon.unwrap_or(0.0),
        callsign: [0u8; 10],
    };
    let bytes = msg.callsign.as_bytes();
    let copy_len = bytes.len().min(9);
    out.callsign[..copy_len].copy_from_slice(&bytes[..copy_len]);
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
