import Foundation

enum Schema {
    static let common = "segment_id,seq,native_time,native_time_unit,monotonic_ns,arrival_mono_ns,utc_epoch_ms,time_source,quality_flags"
    static let fields: [(String, String)] = [
        ("location", "lat_deg,lon_deg,altitude_m,altitude_datum,sog_mps,cog_true_deg,h_acc_m,v_acc_m,speed_acc_mps,course_acc_deg,provider,fix_utc_ms,time_uncertainty_ns"),
        ("accel", "x,y,z,sensor_accuracy,variant,bias_x,bias_y,bias_z"),
        ("gyro", "x,y,z,sensor_accuracy,variant,bias_x,bias_y,bias_z"),
        ("magnetometer", "x,y,z,sensor_accuracy,variant,bias_x,bias_y,bias_z"),
        ("gravity", "x,y,z,sensor_accuracy"),
        ("linear_accel", "x,y,z,sensor_accuracy"),
        ("attitude", "q_w,q_x,q_y,q_z,native_reference_frame,sensor_accuracy,heading_accuracy_rad"),
        ("pressure", "hpa,sensor_accuracy"),
        ("gnss_epochs", "epoch_id,time_nanos,full_bias_nanos,bias_nanos,bias_uncertainty_nanos,time_uncertainty_nanos,leap_second,hardware_clock_discontinuity_count,elapsed_realtime_nanos,elapsed_realtime_uncertainty_nanos"),
        ("gnss_measurements", "epoch_id,constellation,svid,carrier_frequency_hz,received_sv_time_ns,received_sv_time_uncertainty_ns,time_offset_ns,pseudorange_rate_mps,pseudorange_rate_uncertainty_mps,cn0_dbhz,adr_m,adr_uncertainty_m,adr_state,state,multipath"),
        ("events", "event_id,session_id,event_code,race_id,marker_type,target_monotonic_ns,target_utc_ms,duration_s,notes"),
        ("diagnostics", "kind,detail"),
        ("heading", "heading_mag_deg,heading_true_deg,accuracy_deg,reference,source"),
    ]
    static let headers = Dictionary(uniqueKeysWithValues: fields)
    static func csv(_ values: [Any?]) -> String {
        values.map { v in
            guard let v = v else { return "" }
            if let d = v as? Double, !d.isFinite { return "" }
            let s = String(describing: v)
            if s.contains(",") || s.contains("\"") || s.contains("\n") || s.contains("\r") {
                return "\"" + s.replacingOccurrences(of: "\"", with: "\"\"") + "\""
            }
            return s
        }.joined(separator: ",")
    }
}
