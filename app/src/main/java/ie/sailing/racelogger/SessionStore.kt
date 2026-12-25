package ie.sailing.racelogger

import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.os.Build
import org.json.JSONObject
import java.io.File
import java.io.OutputStream
import java.util.UUID
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream

/** Native streams are independent; empty CSV means unavailable. */
object Schema {
    const val COMMON = "segment_id,seq,native_time,native_time_unit,monotonic_ns,arrival_mono_ns,utc_epoch_ms,time_source,quality_flags"
    val fields = linkedMapOf(
        "location" to "lat_deg,lon_deg,altitude_m,altitude_datum,sog_mps,cog_true_deg,h_acc_m,v_acc_m,speed_acc_mps,course_acc_deg,provider,fix_utc_ms,time_uncertainty_ns",
        "accel" to "x,y,z,sensor_accuracy,variant,bias_x,bias_y,bias_z",
        "gyro" to "x,y,z,sensor_accuracy,variant,bias_x,bias_y,bias_z",
        "magnetometer" to "x,y,z,sensor_accuracy,variant,bias_x,bias_y,bias_z",
        "gravity" to "x,y,z,sensor_accuracy",
        "linear_accel" to "x,y,z,sensor_accuracy",
        "attitude" to "q_w,q_x,q_y,q_z,native_reference_frame,sensor_accuracy,heading_accuracy_rad",
        "pressure" to "hpa,sensor_accuracy",
        "gnss_epochs" to "epoch_id,time_nanos,full_bias_nanos,bias_nanos,bias_uncertainty_nanos,time_uncertainty_nanos,leap_second,hardware_clock_discontinuity_count,elapsed_realtime_nanos,elapsed_realtime_uncertainty_nanos",
        "gnss_measurements" to "epoch_id,constellation,svid,carrier_frequency_hz,received_sv_time_ns,received_sv_time_uncertainty_ns,time_offset_ns,pseudorange_rate_mps,pseudorange_rate_uncertainty_mps,cn0_dbhz,adr_m,adr_uncertainty_m,adr_state,state,multipath",
        "events" to "event_id,session_id,event_code,race_id,marker_type,target_monotonic_ns,target_utc_ms,duration_s,notes",
        "diagnostics" to "kind,detail"
    )
    fun csv(values: List<Any?>): String = values.joinToString(",") { value ->
        val s = when(value) {
            null -> ""
            is Float -> if(value.isFinite()) value.toString() else ""
            is Double -> if(value.isFinite()) value.toString() else ""
            else -> value.toString()
        }
        if (s.any { it == ',' || it == '"' || it == '\n' || it == '\r' }) "\"" + s.replace("\"", "\"\"") + "\"" else s
    }
}

data class Sample(val stream: String, val seq: Long, val time: Long, val line: String)

/** Owned by capture handler only. Bounded batch with durable committed transactions. */
class SessionStore(context: Context, val id: String, meta: JSONObject) : AutoCloseable {
    val segment = UUID.randomUUID().toString()
    val file = File(folder(context), "$id.sqlite")
    private val db = openNewDatabase(file)
    private val buffer = ArrayList<Sample>(2048)
    private val sequence = mutableMapOf<String, Long>()
    val counts = mutableMapOf<String, Long>()
    val first = mutableMapOf<String, Long>()
    val last = mutableMapOf<String, Long>()
    val maxGap = mutableMapOf<String, Long>()
    init {
        try {
            db.beginTransaction()
            try {
                db.execSQL("CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT NOT NULL)")
                db.execSQL("CREATE TABLE sample_chunks(stream TEXT NOT NULL, first_seq INTEGER NOT NULL, row_count INTEGER NOT NULL, payload BLOB NOT NULL, PRIMARY KEY(stream,first_seq)) WITHOUT ROWID")
                meta.put("session_id",id).put("segment_id",segment).put("schema_version","0.1-alpha")
                    .put("storage_encoding","gzip_framed_chunks_v1").put("app_version","0.1.2-alpha").put("android_version",Build.VERSION.SDK_INT)
                    .put("device_model",Build.MANUFACTURER+" "+Build.MODEL)
                    .put("raw_coordinate_frame","Android device axes: x right, y toward top, z out of screen; rotation vector device to magnetic ENU")
                    .put("calibration_status","uncalibrated: no boat heading, heel or trim derived")
                setMeta("manifest",meta.toString())
                setMeta("state","recording")
                db.setTransactionSuccessful()
            } finally { db.endTransaction() }
        } catch (e: Exception) {
            // This database belongs to a brand-new UUID; never remove an existing recording.
            try { db.close() } catch (cleanup: Exception) { e.addSuppressed(cleanup) }
            try { SQLiteDatabase.deleteDatabase(file) } catch (cleanup: Exception) { e.addSuppressed(cleanup) }
            throw IllegalStateException("Session database initialization failed", e)
        }
    }
    fun setMeta(k:String,v:String) { db.execSQL("INSERT OR REPLACE INTO meta VALUES (?,?)",arrayOf(k,v)) }
    fun append(stream:String, time:Long, arrival:Long, utc:Long?, source:String, flags:String, fields:List<Any?>, native:Any?=time, nativeUnit:String="ns") {
        require(Schema.fields.containsKey(stream))
        val n=(sequence[stream] ?: 0L)+1
        sequence[stream]=n
        val prev=last[stream]
        if(prev!=null && time>=prev) maxGap[stream]=maxOf(maxGap[stream]?:0,time-prev)
        first.putIfAbsent(stream,time)
        last[stream]=time
        counts[stream]=n
        val line=Schema.csv(listOf(segment,n,native,nativeUnit,time,arrival,utc,source,flags)+fields)
        buffer.add(Sample(stream,n,time,line))
        if(buffer.size>=2048) flush()
    }
    fun flush() {
        if(buffer.isEmpty()) return
        db.beginTransaction()
        try {
            val stmt=db.compileStatement("INSERT INTO sample_chunks VALUES (?,?,?,?)")
            stmt.use {
                for ((stream, rows) in buffer.groupBy { it.stream }) {
                    it.bindString(1,stream);it.bindLong(2,rows.first().seq);it.bindLong(3,rows.size.toLong())
                    it.bindBlob(4,ChunkCodec.encode(rows.map { row -> ChunkRow(row.time,row.line) }))
                    it.executeInsert()
                }
            }
            db.setTransactionSuccessful()
        } finally { db.endTransaction() }
        buffer.clear()
    }
    fun finish() { flush();setMeta("state","complete") }
    override fun close() { try { flush() } finally { db.close() } }
    companion object {
        private fun openNewDatabase(file: File): SQLiteDatabase {
            check(!file.exists()) { "Session ID already exists" }
            // PRAGMA journal_mode returns rows, so execSQL is invalid on Android.
            // Set both modes through Android's API (available from SDK 28).
            val params = SQLiteDatabase.OpenParams.Builder()
                .addOpenFlags(SQLiteDatabase.CREATE_IF_NECESSARY)
                .setJournalMode(SQLiteDatabase.JOURNAL_MODE_DELETE)
                .setSynchronousMode(SQLiteDatabase.SYNC_MODE_FULL)
                .build()
            return try { SQLiteDatabase.openDatabase(file, params) }
            catch (e: Exception) {
                try { SQLiteDatabase.deleteDatabase(file) } catch (cleanup: Exception) { e.addSuppressed(cleanup) }
                throw IllegalStateException("Could not open new session database", e)
            }
        }
        fun folder(c:Context)=File(c.filesDir,"sessions").apply { mkdirs() }
        fun sessions(c:Context):List<File> = folder(c).listFiles { f -> f.extension=="sqlite" }?.sortedByDescending { it.lastModified() } ?: emptyList()
        fun export(file:File,out:OutputStream) {
            SQLiteDatabase.openDatabase(file.path,null,SQLiteDatabase.OPEN_READONLY).use { db ->
                val manifest = JSONObject(db.rawQuery("SELECT v FROM meta WHERE k='manifest'",null).use { it.moveToFirst();it.getString(0) })
                val state=db.rawQuery("SELECT v FROM meta WHERE k='state'",null).use { if(it.moveToFirst())it.getString(0) else "unknown" }
                manifest.put("state",if(state=="recording")"interrupted_or_unfinalized" else state)
                val summaries=JSONObject()
                val chunked=db.rawQuery("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sample_chunks'",null).use { it.moveToFirst() }
                ZipOutputStream(out).use { zip ->
                    Schema.fields.forEach { (stream,header) ->
                        var n=0L;var first:Long?=null;var last:Long?=null;var gap=0L;var backwards=0L
                        zip.putNextEntry(ZipEntry("$stream.csv"))
                        zip.write((Schema.COMMON+","+header+"\n").toByteArray())
                        fun emit(t:Long,line:String) {
                            if(first==null) first=t
                            last?.let { if(t<it) backwards++ else gap=maxOf(gap,t-it) }
                            last=t;n++
                            zip.write((line+"\n").toByteArray())
                        }
                        if(chunked) {
                            db.rawQuery("SELECT first_seq,row_count,payload FROM sample_chunks WHERE stream=? ORDER BY first_seq",arrayOf(stream)).use { cursor ->
                                while(cursor.moveToNext()) {
                                    check(cursor.getLong(0)==n+1) { "Missing chunk in $stream" }
                                    ChunkCodec.decode(cursor.getBlob(2),cursor.getInt(1)) { row -> emit(row.time,row.line) }
                                }
                            }
                        } else {
                            // Existing 0.1.0/0.1.1 sessions remain exportable unchanged.
                            db.rawQuery("SELECT t,line FROM samples WHERE stream=? ORDER BY seq",arrayOf(stream)).use { cursor ->
                                while(cursor.moveToNext()) emit(cursor.getLong(0),cursor.getString(1))
                            }
                        }
                        zip.closeEntry()
                        val duration=(last?:0)-(first?:0)
                        summaries.put(stream,JSONObject().put("rows",n).put("max_inter_sample_ns",gap)
                            .put("backwards_timestamp_count",backwards)
                            .put("mean_hz",if(n>1 && duration>0)(n-1)*1e9/duration else JSONObject.NULL)
                            .put("availability",if(n==0L)"no_data_check_diagnostics" else "recorded"))
                    }
                    manifest.put("streams",summaries)
                    zip.putNextEntry(ZipEntry("manifest.json"));zip.write(manifest.toString(2).toByteArray());zip.closeEntry()
                }
            }
        }
    }
}
