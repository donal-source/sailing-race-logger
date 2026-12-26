import Foundation
import CoreLocation
import CoreMotion
import UIKit
import Combine
import Darwin

private let ns: Int64 = 1_000_000_000
private let g = 9.80665
private func mono() -> Int64 { Int64((ProcessInfo.processInfo.systemUptime * 1e9).rounded()) }
private func wall() -> Int64 { Int64((Date().timeIntervalSince1970 * 1000).rounded()) }
private func positive(_ x: Double) -> Double? { x.isFinite && x >= 0 ? x : nil }
private func hardwareModel() -> String {
    var system = utsname()
    guard uname(&system)==0 else { return "iPhone (unknown model)" }
    let bytes = withUnsafeBytes(of: &system.machine) { Array($0.prefix(while:{$0 != 0})) }
    return String(decoding:bytes,as:UTF8.self)
}
private struct Anchor {
    let time: Int64
    let ms: Int64
    let bracket: Int64
    static func sample() -> Anchor {
        let a = mono(), w = wall(), b = mono()
        return Anchor(time:a+(b-a)/2,ms:w,bracket:b-a)
    }
    func utc(_ t: Int64) -> Int64 { ms+(t-time)/1_000_000 }
}
struct SessionOptions {
    let boat: String, mount: String, event: String, team: String
    let full: Bool, keepAwake: Bool
}

final class Recorder: NSObject, ObservableObject, CLLocationManagerDelegate {
    @Published private(set) var active = false
    @Published private(set) var busy = false
    @Published private(set) var status = "Ready"
    @Published private(set) var permission = "Location permission not requested"
    @Published private(set) var files: [URL] = []
    @Published private(set) var exported: URL?
    @Published private(set) var elapsed = 0
    @Published private(set) var markerStatus = ""
    // Main-thread controls and Core Location delegate; all session writes on worker.
    private let location = CLLocationManager()
    private let worker = DispatchQueue(label:"ie.sailing.racelogger.capture",qos:.userInitiated)
    private let motionQueue: OperationQueue = {
        let q = OperationQueue(); q.name = "Sailing motion";q.maxConcurrentOperationCount=1;q.qualityOfService = .userInitiated;return q
    }()
    private let motion = CMMotionManager()
    private let altimeter = CMAltimeter()
    private var store: SessionStore?
    private var token: String? // main only
    private var timer: DispatchSourceTimer?
    private var anchor = Anchor.sample()
    private var startTime: Int64 = 0
    private var lastFix: Int64?
    private var fixAccuracy: Double?
    private var eventCode = "", raceID = ""
    private var target: Int64?
    private var appState = "active"
    private var lastClockEvent: Int64 = 0
    private var lastMotion: [String:Int64] = [:]
    private var lastMarkerTime: Int64 = 0

    override init() {
        super.init()
        motionQueue.underlyingQueue = worker
        location.delegate = self
        location.desiredAccuracy = kCLLocationAccuracyBestForNavigation
        location.distanceFilter = kCLDistanceFilterNone
        location.activityType = .otherNavigation
        location.pausesLocationUpdatesAutomatically = false
        location.allowsBackgroundLocationUpdates = true
        location.showsBackgroundLocationIndicator = true
        UIDevice.current.isBatteryMonitoringEnabled = true
        reloadFiles()
        updatePermission()
    }
    func requestPermission() { location.requestWhenInUseAuthorization() }
    private var authorized: Bool {
        (location.authorizationStatus == .authorizedAlways || location.authorizationStatus == .authorizedWhenInUse) && location.accuracyAuthorization == .fullAccuracy
    }
    private func updatePermission() {
        if authorized { permission = "Precise location available" }
        else if location.authorizationStatus == .notDetermined { permission = "Allow precise location before recording" }
        else { permission = "Precise location required — check Settings" }
    }
    func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
        updatePermission()
        if active && !authorized { stop(interrupted: true, reason:"Location permission changed") }
    }
    func reloadFiles() {
        do { files = try SessionStore.files() }
        catch { status = error.localizedDescription }
    }
    func start(_ options: SessionOptions) {
        guard !active && !busy else { return }
        guard authorized else { requestPermission();status = "Enable precise location, then press Start again.";return }
        let id = UserDefaults.standard.string(forKey:"device_id") ?? UUID().uuidString
        UserDefaults.standard.set(id,forKey:"device_id")
        let opts = options
        let now = Anchor.sample()
        let model = hardwareModel()
        let os = UIDevice.current.systemVersion
        let initialState = UIApplication.shared.applicationState == .active ? "active" : "inactive"
        let battery = UIDevice.current.batteryLevel
        busy = true;status = "Starting capture…";markerStatus = "";elapsed = 0
        worker.async {
            do {
                let full = opts.full
                let rates: [String:Any] = ["accel":full ? 100 : 50, "gyro":full ? 100 : 50, "magnetometer":full ? 50 : 25, "attitude":full ? 50 : 25, "gravity":full ? 50 : 25, "linear_accel":full ? 50 : 25, "location":"native", "pressure":"native"]
                let meta: [String:Any] = [
                    "device_id":id,"boat_name":opts.boat,"mount_id":opts.mount,"team_id":opts.team,"event_code":opts.event.trimmingCharacters(in:.whitespacesAndNewlines).uppercased(),
                    "device_model":model,"ios_version":os,"started_utc_ms":now.ms,
                    "capture_profile":full ? "full" : "balanced","requested_rates_hz":rates,
                    "keep_screen_awake":opts.keepAwake,"raw_coordinate_frame":"Core Motion device x right, y top, z out of display; raw accel and linear accel g scaled to m/s²; gravity exported opposite Core Motion gravity (up), native quaternion retained; magnetic field µT",
                    "time_mapping":"Core Motion boot seconds -> ns; tentative same origin as systemUptime; CLLocation/CLHeading Date mapped using receiver-side wall/uptime pair; OS UTC NOT receiver GNSS time; absolute uncertainty unknown",
                    "calibration_status":"uncalibrated: reference markers for offline calibration",
                    "raw_gnss":"unsupported_ios"]
                let s = try SessionStore(meta:meta)
                self.store = s; self.anchor = now;self.startTime = now.time
                self.eventCode = opts.event.trimmingCharacters(in:.whitespacesAndNewlines).uppercased()
                self.raceID = "";self.target = nil;self.lastFix = nil;self.fixAccuracy = nil;self.lastMotion = [:];self.lastMarkerTime = 0;self.appState = initialState
                self.lastClockEvent = 0
                try self.clockAnchor(now)
                try self.diag("gnss_unavailable","iOS public SDK exposes no raw receiver epochs or measurements")
                try self.diag("display_state","app_state="+initialState+";keep_screen_awake="+String(opts.keepAwake)+";battery_fraction="+String(battery))
                try self.startMotion(s.id,full:full)
                try s.flush()
                self.makeTimer(s.id)
                DispatchQueue.main.async {
                    self.token = s.id; self.busy = false; self.active = true;self.status = "Recording • waiting for location"
                    UIApplication.shared.isIdleTimerDisabled = opts.keepAwake
                    if self.authorized {
                        self.location.startUpdatingLocation()
                        if CLLocationManager.headingAvailable() {
                            self.location.headingFilter = kCLHeadingFilterNone
                            self.location.startUpdatingHeading()
                        }
                    } else { self.stop(interrupted:true,reason:"Location permission changed") }
                }
            } catch {
                self.endWorker(normal:false,reason:error.localizedDescription)
            }
        }
    }
    private func capture(_ id: String, _ action: () throws -> Void) {
        guard store?.id == id else { return }
        do { try action() } catch { endWorker(normal:false,reason:error.localizedDescription) }
    }
    private func diag(_ kind: String,_ detail: String) throws {
        let t = mono()
        try store?.append("diagnostics",time:t,arrival:t,utc:anchor.utc(t),source:"ios_system_anchor",[kind,detail])
    }
    private func clockAnchor(_ a: Anchor) throws {
        if lastClockEvent > 0 && abs(a.ms-anchor.utc(a.time)) > 20 {
            try diag("clock_jump","old_estimate=\(anchor.utc(a.time));new_wall=\(a.ms)")
        }
        anchor = a;lastClockEvent = a.time
        try diag("clock_anchor","wall_ms=\(a.ms);elapsed_ns=\(a.time);pair_bracket_ns=\(a.bracket);absolute_uncertainty=unknown")
    }
    private func sample(_ name: String,_ timestamp: TimeInterval,_ fields: [Any?],flags: String = "") throws {
        guard timestamp.isFinite && timestamp >= 0 && timestamp < 1e9 else { try diag("sensor_timestamp_invalid",name);return }
        let t = Int64((timestamp*1e9).rounded()), arrival = mono()
        var tags = flags.isEmpty ? [] : [flags]
        // A boot-origin mismatch must not masquerade as reliable timing.
        if t > arrival+100_000_000 || arrival-t > 3*ns { tags.append("motion_timing_unverified") }
        let streamKey = name == "magnetometer" ? name + "_" + (fields[4] as? String ?? "unknown") : name
        if let prev = lastMotion[streamKey], t < prev { tags.append("non_increasing_time") }
        lastMotion[streamKey] = t
        try store?.append(name,time:t,arrival:arrival,utc:anchor.utc(t),source:"ios_motion_boot_estimate",flags:tags.joined(separator:";"),native:timestamp,unit:"boot_seconds",fields)
    }
    private func availability(_ name: String,_ ok: Bool) throws { try diag(ok ? "sensor_registration" : "sensor_unavailable",name) }
    private func startMotion(_ id: String,full: Bool) throws {
        let fast = full ? 0.01 : 0.02, slow = full ? 0.02 : 0.04
        try availability("accel",motion.isAccelerometerAvailable)
        if motion.isAccelerometerAvailable {
            motion.accelerometerUpdateInterval=fast
            motion.startAccelerometerUpdates(to:motionQueue) { [weak self] data,error in
                guard let self = self else { return }
                self.capture(id) {
                    if let d = data { let v=d.acceleration;try self.sample("accel",d.timestamp,[v.x*g,v.y*g,v.z*g,nil,"raw_api",nil,nil,nil]) }
                    else if let e=error {try self.diag("sensor_error","accel: "+e.localizedDescription)}
                }
            }
        }
        try availability("gyro",motion.isGyroAvailable)
        if motion.isGyroAvailable {
            motion.gyroUpdateInterval=fast
            motion.startGyroUpdates(to:motionQueue) { [weak self] data,error in
                guard let self = self else { return }
                self.capture(id) {
                    if let d = data {let v=d.rotationRate;try self.sample("gyro",d.timestamp,[v.x,v.y,v.z,nil,"raw_api",nil,nil,nil])}
                    else if let e=error {try self.diag("sensor_error","gyro: "+e.localizedDescription)}
                }
            }
        }
        try availability("magnetometer",motion.isMagnetometerAvailable)
        if motion.isMagnetometerAvailable {
            motion.magnetometerUpdateInterval=slow
            motion.startMagnetometerUpdates(to:motionQueue) { [weak self] data,error in
                guard let self = self else { return }
                self.capture(id) {
                    if let d=data {let v=d.magneticField;try self.sample("magnetometer",d.timestamp,[v.x,v.y,v.z,nil,"raw_api",nil,nil,nil])}
                    else if let e=error {try self.diag("sensor_error","magnetometer: "+e.localizedDescription)}
                }
            }
        }
        try availability("device_motion",motion.isDeviceMotionAvailable)
        if motion.isDeviceMotionAvailable {
            motion.deviceMotionUpdateInterval=slow
            let magnetic = CMMotionManager.availableAttitudeReferenceFrames().contains(.xMagneticNorthZVertical)
            let frame: CMAttitudeReferenceFrame = magnetic ? .xMagneticNorthZVertical : .xArbitraryZVertical
            let label = magnetic ? "ios_core_motion_xMagneticNorthZVertical" : "ios_core_motion_xArbitraryZVertical"
            motion.showsDeviceMovementDisplay = false
            motion.startDeviceMotionUpdates(using:frame,to:motionQueue) { [weak self] data,error in
                guard let self = self else { return }
                self.capture(id) {
                    if let d=data {
                        let t=d.timestamp, q=d.attitude.quaternion, gravity=d.gravity, a=d.userAcceleration, m=d.magneticField
                        let quality=Int(m.accuracy.rawValue)
                        try self.sample("attitude",t,[q.w,q.x,q.y,q.z,label,quality,nil])
                        // Canonical gravity stream is device-coordinate up, opposite Apple's gravity vector.
                        try self.sample("gravity",t,[-gravity.x*g,-gravity.y*g,-gravity.z*g,nil])
                        try self.sample("linear_accel",t,[a.x*g,a.y*g,a.z*g,nil])
                        try self.sample("magnetometer",t,[m.field.x,m.field.y,m.field.z,quality,"calibrated_api",nil,nil,nil],flags:quality<1 ? "unreliable" : "")
                    } else if let e=error {try self.diag("sensor_error","device_motion: "+e.localizedDescription)}
                }
            }
        }
        try availability("pressure",CMAltimeter.isRelativeAltitudeAvailable())
        if CMAltimeter.isRelativeAltitudeAvailable() {
            altimeter.startRelativeAltitudeUpdates(to:motionQueue) { [weak self] data,error in
                guard let self = self else { return }
                self.capture(id) {
                    if let d=data {try self.sample("pressure",d.timestamp,[d.pressure.doubleValue*10,nil])}
                    else if let e=error {try self.diag("sensor_error","pressure: "+e.localizedDescription)}
                }
            }
        }
    }
    func locationManager(_ manager:CLLocationManager,didUpdateLocations locations:[CLLocation]) {
        guard let id=token,active else { return }
        let receipt=Anchor.sample()
        worker.async {
            self.capture(id) {
                try self.diag("location_clock_pair","wall_ms=\(receipt.ms);elapsed_ns=\(receipt.time);pair_bracket_ns=\(receipt.bracket)")
                for l in locations {
                    let seconds=l.timestamp.timeIntervalSince1970
                    let age=Double(receipt.ms)/1000-seconds
                    guard age.isFinite && abs(age)<86400 else {try self.diag("location_timestamp_invalid","outside day");continue}
                    let t=receipt.time-Int64((age*1e9).rounded())
                    var flags:[String]=[]
                    if age>3 || age < -0.1 { flags.append("late_or_cached_fix") }
                    if t<self.startTime || t<0 {flags.append("pre_session_fix")}
                    if let prev=self.lastFix,t<=prev {flags.append("non_increasing_fix_time")}
                    if l.horizontalAccuracy<0 || !CLLocationCoordinate2DIsValid(l.coordinate) { flags.append("invalid_location") }
                    if abs(receipt.ms-self.anchor.utc(receipt.time))>20 {flags.append("clock_mapping_jump")}
                    if flags.isEmpty {self.lastFix=t;self.fixAccuracy=l.horizontalAccuracy}
                    try self.store?.append("location",time:t,arrival:receipt.time,utc:Int64((seconds*1000).rounded()),source:"ios_location_system_wall_mapped",flags:flags.joined(separator:";"),native:seconds,unit:"unix_seconds",[l.coordinate.latitude,l.coordinate.longitude,l.verticalAccuracy>0 ? l.altitude : nil,l.verticalAccuracy>0 ? "MSL_apple" : nil,positive(l.speed),positive(l.course),positive(l.horizontalAccuracy),positive(l.verticalAccuracy),positive(l.speedAccuracy),positive(l.courseAccuracy),"apple_core_location",Int64((seconds*1000).rounded()),nil])
                }
            }
        }
    }
    func locationManager(_ manager:CLLocationManager,didUpdateHeading h:CLHeading) {
        guard let id=token,active else {return}
        let a=Anchor.sample(),seconds=h.timestamp.timeIntervalSince1970,age=Double(a.ms)/1000-seconds
        guard age.isFinite && abs(age)<86400 else{return}
        worker.async {self.capture(id) {
            let t=a.time-Int64((age*1e9).rounded())
            try self.store?.append("heading",time:t,arrival:a.time,utc:Int64((seconds*1000).rounded()),source:"ios_heading_system_wall_mapped",flags:h.headingAccuracy<0 || age>3 || age < -0.1 ? "unreliable" : "",native:seconds,unit:"unix_seconds",[positive(h.magneticHeading),positive(h.trueHeading),positive(h.headingAccuracy),"device_top_portrait","apple_CLHeading"])
        }}
    }
    func locationManager(_ manager:CLLocationManager,didFailWithError error:Error) {
        guard let id=token else{return}
        worker.async {self.capture(id){try self.diag("location_error",error.localizedDescription)}}
    }
    private func makeTimer(_ id:String) {
        let t=DispatchSource.makeTimerSource(queue:worker)
        t.schedule(deadline:.now()+1,repeating:1,leeway:.milliseconds(50))
        t.setEventHandler { [weak self] in
            guard let self=self else{return}
            self.capture(id) {
                let a=Anchor.sample();try self.clockAnchor(a)
                if let target=self.target,a.time>=target {
                    try self.event("scheduled_start",target:target,duration:nil,notes:"derived scheduled time; not observed")
                    self.target=nil
                }
                let storage: Int? = self.store.flatMap { try? $0.url.resourceValues(forKeys:[.volumeAvailableCapacityKey]).volumeAvailableCapacity }
                if let free=storage,free<50_000_000 {throw LoggerError("Less than 50 MB available")}
                let age=self.lastFix.map{max(0,(a.time-$0)/1_000_000)}
                let count=self.store?.counts.values.reduce(0,+) ?? 0
                let gaps=self.lastMotion.sorted(by:{$0.key<$1.key}).map{"\($0.key)_age_ms=\((a.time-$0.value)/1_000_000)"}.joined(separator:";")
                try self.diag("health","app_state=\(self.appState);fix_age_ms=\(age.map{String($0)} ?? "unknown");free_bytes=\(storage.map{String($0)} ?? "unknown");thermal=\(ProcessInfo.processInfo.thermalState.rawValue);low_power=\(ProcessInfo.processInfo.isLowPowerModeEnabled);"+gaps)
                try self.store?.flush()
                let elapsed=Int(max(0,a.time-self.startTime)/ns)
                let fix=self.fixAccuracy.map{String(format:"±%.1f m",$0)} ?? "waiting"
                let stale=age == nil || age!>3000
                DispatchQueue.main.async {
                    guard self.token==id,self.active else{return}
                    self.elapsed=elapsed; self.status="GPS \(stale ? "stale" : fix) • \(count) observations"
                }
            }
        }
        timer=t;t.resume()
    }
    func lifecycle(_ state:String) {
        guard let id=token else{return}
        let battery=UIDevice.current.batteryLevel
        worker.async {self.capture(id){
            self.appState=state
            try self.diag("display_state","app_state=\(state);battery_fraction=\(battery)")
            try self.store?.flush()
        }}
    }
    private func event(_ type:String,target:Int64?,duration:Int?,notes:String) throws {
        guard let s=store else{return}
        let t=mono(),cal=type.hasPrefix("calibration_")
        try s.append("events",time:t,arrival:t,utc:anchor.utc(t),source:"ios_system_anchor",flags:type=="scheduled_start" ? "derived" : "manual",[UUID().uuidString,s.id,eventCode,cal ? "" : raceID,type,target,target.map{anchor.utc($0)},duration,notes])
        try s.flush()
    }
    func mark(_ type:String,seconds:Int=0) {
        guard let id=token,active else{return}
        worker.async {self.capture(id) {
            let t=mono()
            if type.hasPrefix("calibration_") {
                if t-self.lastMarkerTime<8*ns {DispatchQueue.main.async{self.markerStatus="Wait at least 8 seconds between pose markers."};return}
                self.lastMarkerTime=t
                try self.event(type,target:t+2*ns,duration:5,notes:"hold fixed pose at least 8 seconds")
            } else {
                if type=="prestart_armed" {
                    if self.target != nil {try self.event("prestart_cancelled",target:nil,duration:nil,notes:"replaced by new countdown")}
                    self.raceID=UUID().uuidString;self.target=t+Int64(seconds)*ns
                }
                if type=="observed_start" && self.raceID.isEmpty {self.raceID=UUID().uuidString}
                try self.event(type,target:type=="prestart_armed" ? self.target : nil,duration:seconds>0 ? seconds : nil,notes:"scheduled target is not an observed start")
                if ["race_finish","prestart_cancelled","observed_start"].contains(type) {self.target=nil}
                if type=="race_finish" {self.raceID=""}
            }
            DispatchQueue.main.async{if self.token==id {self.markerStatus=type.replacingOccurrences(of:"_",with:" ")+" saved"}}
        }}
    }
    func stop(interrupted:Bool=false,reason:String="Session saved — export below.") {
        guard active && !busy else{return}
        busy=true;status="Saving…";location.stopUpdatingLocation();location.stopUpdatingHeading()
        let battery=UIDevice.current.batteryLevel
        worker.async {
            try? self.diag("battery","stop_fraction=\(battery)")
            self.endWorker(normal:!interrupted,reason:reason)
        }
    }
    private func endWorker(normal:Bool,reason:String) {
        timer?.cancel();timer=nil
        motion.stopAccelerometerUpdates();motion.stopGyroUpdates();motion.stopMagnetometerUpdates();motion.stopDeviceMotionUpdates();altimeter.stopRelativeAltitudeUpdates()
        var message=reason
        do {
            if let s=store {
                if normal {
                    if let target=target,mono()>=target {try event("scheduled_start",target:target,duration:nil,notes:"derived at stop; not observed")}
                    try clockAnchor(Anchor.sample());try diag("recording_stop","manual");try s.finish()
                } else {try diag("recording_interrupted",reason);try s.flush()}
            }
        } catch {message="Storage error: "+error.localizedDescription+"; committed chunks retained."}
        store=nil
        let finalMessage=message
        DispatchQueue.main.async {
            self.location.stopUpdatingLocation();self.location.stopUpdatingHeading()
            UIApplication.shared.isIdleTimerDisabled=false
            self.token=nil;self.active=false;self.busy=false;self.status=finalMessage;self.reloadFiles()
        }
    }
    func export(_ file:URL) {
        guard !active && !busy else{return}
        busy=true;status="Compressing session…"
        worker.async {
            do {
                let zip=try SessionStore.export(file)
                DispatchQueue.main.async {self.busy=false;self.status="Export ready";self.exported=zip}
            } catch {DispatchQueue.main.async{self.busy=false;self.status=error.localizedDescription}}
        }
    }
    func clearExport() {
        if let url=exported {try? FileManager.default.removeItem(at:url.deletingLastPathComponent())}
        exported=nil
    }
    func delete(_ file:URL) {
        guard !active && !busy else{return}
        do { try FileManager.default.removeItem(at:file);reloadFiles() }
        catch {status=error.localizedDescription}
    }
}
