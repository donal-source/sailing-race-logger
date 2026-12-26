import Foundation
import SQLite3

struct LoggerError: LocalizedError {
    let message: String
    init(_ message: String) { self.message = message }
    var errorDescription: String? { message }
}
private let transient = unsafeBitCast(-1, to: sqlite3_destructor_type.self)

private final class DB {
    let handle: OpaquePointer
    init(_ url: URL, readOnly: Bool = false) throws {
        var p: OpaquePointer?
        let flags = readOnly ? SQLITE_OPEN_READONLY : SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE
        guard sqlite3_open_v2(url.path, &p, flags, nil) == SQLITE_OK, let h = p else {
            if let p = p { sqlite3_close(p) }
            throw LoggerError("Cannot open session database")
        }
        handle = h
    }
    deinit { sqlite3_close(handle) }
    func check(_ code: Int32, expected: Int32 = SQLITE_OK) throws {
        guard code == expected else { throw LoggerError("SQLite: " + String(cString: sqlite3_errmsg(handle))) }
    }
    func exec(_ sql: String) throws { try check(sqlite3_exec(handle, sql, nil, nil, nil)) }
    func statement<T>(_ sql: String, _ body: (OpaquePointer) throws -> T) throws -> T {
        var p: OpaquePointer?
        try check(sqlite3_prepare_v2(handle, sql, -1, &p, nil))
        guard let s = p else { throw LoggerError("No SQLite statement") }
        defer { sqlite3_finalize(s) }
        return try body(s)
    }
    func bind(_ s: OpaquePointer, _ i: Int32, _ v: String) throws { try check(sqlite3_bind_text(s, i, v, -1, transient)) }
    func bind(_ s: OpaquePointer, _ i: Int32, _ v: Int64) throws { try check(sqlite3_bind_int64(s,i,v)) }
    func bind(_ s: OpaquePointer, _ i: Int32, _ v: Data) throws {
        try v.withUnsafeBytes { p in try check(sqlite3_bind_blob(s,i,p.baseAddress,Int32(p.count),transient)) }
    }
    func set(_ key: String, _ value: String) throws {
        try statement("INSERT OR REPLACE INTO meta VALUES (?,?)") { s in
            try bind(s,1,key); try bind(s,2,value); try check(sqlite3_step(s), expected: SQLITE_DONE)
        }
    }
    func get(_ key: String) throws -> String {
        try statement("SELECT v FROM meta WHERE k=?") { s in
            try bind(s,1,key);try check(sqlite3_step(s), expected: SQLITE_ROW)
            guard let raw = sqlite3_column_text(s,0) else { throw LoggerError("Missing metadata") }
            return String(cString: raw)
        }
    }
}

private struct Chunk {
    var data = Data()
    var count: Int64 = 0
    var first: Int64 = 0
    var last: Int64 = 0
    var gap: Int64 = 0
    var backwards: Int64 = 0
    mutating func add(_ line: String, _ time: Int64) {
        if count == 0 { first = time }
        else if time < last { backwards += 1 }
        else { gap = max(gap, time - last) }
        last = time; count += 1
        data.append(contentsOf: (line + "\n").utf8)
    }
}
private func pack(_ data: Data) throws -> Data {
    var out = Data(count: srl_compress_bound(data.count))
    let cap = out.count
    let size = out.withUnsafeMutableBytes { dst in
        data.withUnsafeBytes { src in srl_compress(src.baseAddress, src.count, dst.baseAddress, cap) }
    }
    guard size > 0 else { throw LoggerError("Chunk compression failed") }
    out.count = size
    return out
}
private func unpack(_ data: Data, _ size: Int) throws -> Data {
    guard size > 0 && size <= 8_000_000 else { throw LoggerError("Invalid chunk size") }
    var out = Data(count: size)
    let ok = out.withUnsafeMutableBytes { dst in
        data.withUnsafeBytes { src in srl_decompress(src.baseAddress,src.count,dst.baseAddress,size) }
    }
    guard ok == 1 else { throw LoggerError("Corrupt compressed chunk") }
    return out
}

/// Single serial capture queue owns the database and pending buffers.
final class SessionStore {
    let id: String
    let segment = UUID().uuidString
    let url: URL
    private let db: DB
    private var buffers: [String: Chunk] = [:]
    private(set) var counts: [String: Int64] = [:]
    private var buffered = 0
    static func folder() throws -> URL {
        let fm = FileManager.default
        let url = try fm.url(for: .applicationSupportDirectory, in: .userDomainMask, appropriateFor: nil, create: true).appendingPathComponent("Sessions", isDirectory: true)
        try fm.createDirectory(at: url, withIntermediateDirectories: true, attributes: [.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication])
        var mutable = url; var rv = URLResourceValues(); rv.isExcludedFromBackup = true
        try mutable.setResourceValues(rv)
        return url
    }
    static func files() throws -> [URL] {
        try FileManager.default.contentsOfDirectory(at: folder(), includingPropertiesForKeys: [.contentModificationDateKey])
            .filter { $0.pathExtension == "sqlite" }.sorted {
                let a = (try? $0.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate) ?? .distantPast
                let b = (try? $1.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate) ?? .distantPast
                return a > b
            }
    }
    init(meta: [String: Any]) throws {
        id = UUID().uuidString
        url = try Self.folder().appendingPathComponent(id + ".sqlite")
        db = try DB(url)
        do {
            try FileManager.default.setAttributes([.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication], ofItemAtPath: url.path)
            try db.exec("PRAGMA journal_mode=DELETE; PRAGMA synchronous=FULL;")
            try db.exec("BEGIN; CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT NOT NULL); CREATE TABLE chunks(stream TEXT NOT NULL, first_seq INTEGER NOT NULL, n INTEGER NOT NULL, first_ns INTEGER NOT NULL, last_ns INTEGER NOT NULL, gap INTEGER NOT NULL, backwards INTEGER NOT NULL, raw_bytes INTEGER NOT NULL, payload BLOB NOT NULL, PRIMARY KEY(stream,first_seq)) WITHOUT ROWID;")
            var m = meta
            m["session_id"] = id; m["segment_id"] = segment
            m["schema_version"] = "0.1-alpha"; m["app_version"] = "0.1.3-ios-alpha"
            m["platform"] = "ios"; m["storage_encoding"] = "ios_zlib_csv_chunks_v1"
            let data = try JSONSerialization.data(withJSONObject: m, options: [.sortedKeys])
            try db.set("manifest", String(decoding: data, as: UTF8.self))
            try db.set("state","recording");try db.exec("COMMIT")
        } catch { try? db.exec("ROLLBACK"); throw error }
    }
    func append(_ name: String, time: Int64, arrival: Int64, utc: Int64?, source: String, flags: String = "", native: Any? = nil, unit: String = "ns", _ fields: [Any?]) throws {
        guard let header = Schema.headers[name], header.split(separator: ",").count == fields.count else { throw LoggerError("Internal schema mismatch: " + name) }
        let seq = (counts[name] ?? 0) + 1
        let row: [Any?] = [segment,seq,native ?? time,unit,time,arrival,utc,source,flags]
        buffers[name, default: Chunk()].add(Schema.csv(row + fields), time)
        counts[name] = seq; buffered += 1
        if buffered >= 2048 { try flush() }
    }
    func flush() throws {
        if buffered == 0 { return }
        try db.exec("BEGIN IMMEDIATE")
        do {
            try db.statement("INSERT INTO chunks VALUES (?,?,?,?,?,?,?,?,?)") { s in
                for (name,c) in buffers {
                    let compressed = try pack(c.data)
                    try db.bind(s,1,name);try db.bind(s,2,(counts[name] ?? 0)-c.count+1)
                    try db.bind(s,3,c.count);try db.bind(s,4,c.first);try db.bind(s,5,c.last)
                    try db.bind(s,6,c.gap);try db.bind(s,7,c.backwards);try db.bind(s,8,Int64(c.data.count));try db.bind(s,9,compressed)
                    try db.check(sqlite3_step(s),expected: SQLITE_DONE)
                    try db.check(sqlite3_reset(s));try db.check(sqlite3_clear_bindings(s))
                }
            }
            try db.exec("COMMIT");buffers.removeAll(keepingCapacity: true);buffered = 0
        } catch { try? db.exec("ROLLBACK");throw error }
    }
    func finish() throws { try flush(); try db.set("state","complete") }
    static func export(_ input: URL) throws -> URL {
        // Read/write open allows SQLite to roll back a hot journal after interrupted recording.
        let db = try DB(input)
        let rawManifest = Data(try db.get("manifest").utf8)
        guard var manifest = try JSONSerialization.jsonObject(with: rawManifest) as? [String:Any] else { throw LoggerError("Invalid manifest") }
        let state = try db.get("state")
        manifest["state"] = state == "recording" ? "interrupted_or_unfinalized" : state
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString,isDirectory:true)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories:true)
        let url = dir.appendingPathComponent("sailing-" + input.deletingPathExtension().lastPathComponent + ".zip")
        do {
            guard let zip = srl_zip_open(url.path) else { throw LoggerError("Cannot create ZIP") }
            var closed = false
            defer { if !closed { srl_zip_abort(zip) } }
            func check(_ ok: Int32) throws { if ok != 1 { throw LoggerError("ZIP write failed (disk full or size limit)") } }
            func write(_ d: Data) throws { try d.withUnsafeBytes { try check(srl_zip_write(zip,$0.baseAddress,$0.count)) } }
            var streams: [String: Any] = [:]
            for (name,header) in Schema.fields {
                try check(srl_zip_begin(zip,name + ".csv"))
                try write(Data((Schema.common + "," + header + "\n").utf8))
                var n: Int64 = 0, gap: Int64 = 0, backwards: Int64 = 0
                var first: Int64?, last: Int64?
                try db.statement("SELECT first_seq,n,first_ns,last_ns,gap,backwards,raw_bytes,payload FROM chunks WHERE stream=? ORDER BY first_seq") { s in
                    try db.bind(s,1,name)
                    while true {
                        let code = sqlite3_step(s)
                        if code == SQLITE_DONE { break }
                        try db.check(code,expected:SQLITE_ROW)
                        guard sqlite3_column_int64(s,0) == n+1, let ptr = sqlite3_column_blob(s,7) else { throw LoggerError("Missing chunk: " + name) }
                        let a = sqlite3_column_int64(s,2), b = sqlite3_column_int64(s,3)
                        if first == nil { first = a }
                        if let previous = last {
                            if a < previous { backwards += 1 } else { gap = max(gap,a-previous) }
                        }
                        last = b;gap = max(gap,sqlite3_column_int64(s,4));backwards += sqlite3_column_int64(s,5)
                        n += sqlite3_column_int64(s,1)
                        let blob = Data(bytes:ptr,count:Int(sqlite3_column_bytes(s,7)))
                        try write(unpack(blob,Int(sqlite3_column_int64(s,6))))
                    }
                }
                try check(srl_zip_end(zip))
                let span = (last ?? 0) - (first ?? 0)
                let unavailable = name == "gnss_epochs" || name == "gnss_measurements"
                let rate: Any = n > 1 && span > 0 ? Double(n-1)*1e9/Double(span) as Any : NSNull()
                streams[name] = ["rows":n,"max_inter_sample_ns":gap,"backwards_timestamp_count":backwards,
                                 "mean_hz":rate,"availability":unavailable ? "unsupported_ios" : (n == 0 ? "no_data_check_diagnostics" : "recorded")]
            }
            manifest["streams"] = streams
            try check(srl_zip_begin(zip,"manifest.json"))
            try write(JSONSerialization.data(withJSONObject:manifest,options:[.prettyPrinted,.sortedKeys]))
            try check(srl_zip_end(zip))
            let result = srl_zip_close(zip);closed = true;try check(result)
            return url
        } catch { try? FileManager.default.removeItem(at:dir);throw error }
    }
}
