package ie.sailing.racelogger

import android.Manifest
import android.app.*
import android.content.*
import android.content.pm.PackageManager
import android.hardware.*
import android.location.*
import android.os.*
import org.json.JSONObject
import java.util.UUID
import kotlin.math.*

class RecorderService : Service(), SensorEventListener, LocationListener {
    companion object {
        const val START="start";const val STOP="stop";const val MARK="mark"
        @Volatile var active=false
        @Volatile var status="Ready — location permission required"
        @Volatile var activeFile=""
        @Volatile var startedNs=0L
        @Volatile var appVisible=false
    }
    private lateinit var worker:HandlerThread
    private lateinit var h:Handler
    private lateinit var sensors:SensorManager
    private lateinit var location:LocationManager
    private var store:SessionStore?=null
    private var wake:PowerManager.WakeLock?=null
    private var anchorMs=0L;private var anchorNs=0L
    private var epoch=0L;private var eventCode="";private var raceId=""
    private var currentTarget:Long?=null
    private var lastFixNs:Long=0;private var fixAccuracy:Float?=null
    private var magnetic:Double?=null
    private var stopped=false
    private var lastGnssNs=0L
    private var lastRequestNs=0L
    private var lastFixArrivalNs=0L
    private var stale=false
    private var fullRate=true
    private var lastScreen:Boolean?=null
    private var lastVisible:Boolean?=null
    private fun requestedHz(name:String,full:Int)=if(fullRate)full else when(name){
        "accel","gyro" -> 50
        "magnetometer","attitude","gravity","linear_accel" -> 25
        "pressure" -> 1
        else -> full
    }
    private val sensorSpecs=listOf(
        Triple(Sensor.TYPE_ACCELEROMETER,"accel",100),Triple(Sensor.TYPE_ACCELEROMETER_UNCALIBRATED,"accel",100),
        Triple(Sensor.TYPE_GYROSCOPE,"gyro",100),Triple(Sensor.TYPE_GYROSCOPE_UNCALIBRATED,"gyro",100),
        Triple(Sensor.TYPE_MAGNETIC_FIELD,"magnetometer",50),Triple(Sensor.TYPE_MAGNETIC_FIELD_UNCALIBRATED,"magnetometer",50),
        Triple(Sensor.TYPE_ROTATION_VECTOR,"attitude",50),Triple(Sensor.TYPE_GRAVITY,"gravity",50),Triple(Sensor.TYPE_LINEAR_ACCELERATION,"linear_accel",50),
        Triple(Sensor.TYPE_PRESSURE,"pressure",1)
    )
    override fun onCreate() {
        super.onCreate()
        worker=HandlerThread("telemetry").also{it.start()};h=Handler(worker.looper)
        sensors=getSystemService(SENSOR_SERVICE) as SensorManager;location=getSystemService(LOCATION_SERVICE) as LocationManager
        (getSystemService(NOTIFICATION_SERVICE) as NotificationManager).createNotificationChannel(NotificationChannel("recording","Recording",NotificationManager.IMPORTANCE_LOW))
    }
    override fun onBind(intent:Intent?)=null
    private fun notification():Notification {
        val open=PendingIntent.getActivity(this,0,Intent(this,MainActivity::class.java),PendingIntent.FLAG_IMMUTABLE)
        val stop=PendingIntent.getService(this,1,Intent(this,RecorderService::class.java).setAction(STOP),PendingIntent.FLAG_IMMUTABLE)
        return Notification.Builder(this,"recording").setSmallIcon(android.R.drawable.ic_menu_compass)
            .setContentTitle("Sailing Race Logger").setContentText("Recording telemetry • tap to open").setOngoing(true)
            .setContentIntent(open).addAction(Notification.Action.Builder(null,"Stop",stop).build()).build()
    }
    override fun onStartCommand(intent:Intent?,flags:Int,startId:Int):Int {
        when(intent?.action) {
            START -> if(!active) {
                try { startForeground(1,notification()) } catch(e:Exception) {status="Unable to start: "+e.message;stopSelf();return START_NOT_STICKY}
                active=true;startedNs=SystemClock.elapsedRealtimeNanos();status="Starting sensors…"
                val extras=Intent(intent)
                h.post{safe{begin(extras)}}
            }
            STOP -> h.post{finish()}
            MARK -> { val type=intent.getStringExtra("type")?:"mark";val sec=intent.getIntExtra("seconds",0);h.post{safe{mark(type,sec)}} }
        }
        return START_NOT_STICKY
    }
    private fun safe(block:()->Unit) { if(stopped)return;try{block()}catch(e:Exception){status="Recording stopped: "+(e.message?:e.javaClass.simpleName);finish(false)} }
    private fun now()=SystemClock.elapsedRealtimeNanos()
    private fun utc(t:Long)=anchorMs+(t-anchorNs)/1_000_000L
    private fun diag(kind:String,detail:String) { val t=now();store?.append("diagnostics",t,t,utc(t),"system_anchor","",listOf(kind,detail)) }
    private fun begin(intent:Intent) {
        val prefs=getSharedPreferences("device",MODE_PRIVATE)
        val device=prefs.getString("id",null)?:UUID.randomUUID().toString().also{prefs.edit().putString("id",it).apply()}
        val id=UUID.randomUUID().toString()
        eventCode=(intent.getStringExtra("event")?:"").trim().uppercase()
        fullRate=intent.getBooleanExtra("full_rate",true)
        val meta=JSONObject().put("device_id",device).put("boat_name",intent.getStringExtra("boat")?:"")
            .put("mount_id",intent.getStringExtra("mount")?:"").put("event_code",eventCode).put("team_id",intent.getStringExtra("team")?:"").put("started_utc_ms",System.currentTimeMillis())
            .put("capture_profile",if(fullRate)"full" else "balanced")
            .put("requested_rates_hz",JSONObject().put("location",2).apply {
                sensorSpecs.forEach { (_,name,hz)->put(name,requestedHz(name,hz)) }
            })
            .put("time_mapping","Location fix UTC from Android Location; other samples mapped by periodic wall/elapsed anchors, not GPS-synchronised truth. Raw GNSS clock preserved.")
        anchorNs=now();anchorMs=System.currentTimeMillis()
        store=SessionStore(this,id,meta);activeFile=store!!.file.name
        wake=(getSystemService(POWER_SERVICE) as PowerManager).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK,"SailingRaceLogger:capture").apply{acquire()}
        diag("clock_anchor","wall_ms=$anchorMs;elapsed_ns=$anchorNs")
        sensorSpecs.forEach{(type,name,fullHz)->
            val hz=requestedHz(name,fullHz)
            val sensor=sensors.getDefaultSensor(type)
            if(sensor==null)diag("sensor_unavailable","$name type=$type")
            else {
                val ok=sensors.registerListener(this,sensor,1_000_000/hz,0,h)
                diag("sensor_registration","$name type=$type requested_hz=$hz success=$ok model=${sensor.name} vendor=${sensor.vendor} min_delay_us=${sensor.minDelay}")
            }
        }
        if(checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION)!=PackageManager.PERMISSION_GRANTED)throw SecurityException("Precise location permission not granted")
        requestGps("initial")
        try {diag("gnss_registration","success="+location.registerGnssMeasurementsCallback(gnss,h))} catch(e:Exception){diag("gnss_unavailable",e.toString())}
        h.post(tick)
    }
    private fun requestGps(reason:String) {
        lastRequestNs=now()
        if(Build.VERSION.SDK_INT>=31){
            val request=LocationRequest.Builder(500L)
                .setQuality(LocationRequest.QUALITY_HIGH_ACCURACY)
                .setMinUpdateIntervalMillis(500L)
                .setMinUpdateDistanceMeters(0f)
                .setMaxUpdateDelayMillis(0L).build()
            location.requestLocationUpdates(LocationManager.GPS_PROVIDER,request,{ task -> h.post(task);Unit },this)
        }else location.requestLocationUpdates(LocationManager.GPS_PROVIDER,500L,0f,this,worker.looper)
        diag("gps_request","reason=$reason;api=${if(Build.VERSION.SDK_INT>=31)"modern" else "legacy"};interval_ms=500;min_distance_m=0;batch_delay_ms=0")
    }
    private val tick=object:Runnable{
        override fun run(){safe{
            val t=now();val wall=System.currentTimeMillis()
            if(abs(wall-utc(t))>500){diag("clock_jump","old_estimate=${utc(t)};new_wall=$wall");anchorMs=wall;anchorNs=t}
            else {anchorMs=wall;anchorNs=t}
            diag("clock_anchor","wall_ms=$anchorMs;elapsed_ns=$anchorNs")
            val storage=filesDir.usableSpace
            if(storage<50_000_000L)throw IllegalStateException("Less than 50 MB storage remaining")
            val battery=(getSystemService(BATTERY_SERVICE) as BatteryManager).getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY)
            val pm=getSystemService(POWER_SERVICE) as PowerManager
            val screen=pm.isInteractive
            val visible=appVisible
            if(screen!=lastScreen || visible!=lastVisible) {
                diag("display_state","interactive=$screen;app_resumed=$visible")
                lastScreen=screen;lastVisible=visible
            }
            val age=if(lastFixNs==0L)null else (t-lastFixNs).coerceAtLeast(0)/1_000_000L
            val rawAge=if(lastGnssNs==0L)null else (t-lastGnssNs).coerceAtLeast(0)/1_000_000L
            val newStale=age==null || age>3000
            if(newStale!=stale) {
                stale=newStale
                diag(if(stale)"gps_stale" else "gps_recovered","fix_age_ms=$age;raw_gnss_age_ms=$rawAge")
            }
            // Only refresh a stalled processed fix request when the raw receiver is alive.
            // Rate limit, preserve the original listener, and never replay a cached fix.
            if(newStale && (age==null || age>10000) && rawAge!=null && rawAge<3000 &&
                t-lastRequestNs>=60_000_000_000L && location.isProviderEnabled(LocationManager.GPS_PROVIDER)) {
                try { requestGps("stale_fix_raw_gnss_alive") } catch(e:Exception) {diag("gps_request_failed",e.toString())}
            }
            diag("health","battery_percent=$battery;free_bytes=$storage;db_bytes=${store?.file?.length()};gps_enabled=${location.isProviderEnabled(LocationManager.GPS_PROVIDER)};interactive=$screen;app_resumed=$visible;fix_age_ms=$age;raw_gnss_age_ms=$rawAge;gps_stale=$newStale;battery_saver=${pm.isPowerSaveMode};device_idle=${pm.isDeviceIdleMode};thermal_status=${pm.currentThermalStatus}")
            store?.flush()
            val n=store?.counts?.entries?.joinToString(" · "){"${it.key}: ${it.value}"}?:""
            val fix=if(lastFixNs==0L)"Waiting for GPS" else "${if(newStale) "GPS STALE" else "GPS"} ±${fixAccuracy?: "?"} m · age ${(t-lastFixNs)/1_000_000_000}s"
            status="$fix\nMagnetic field: ${magnetic?.let{String.format(java.util.Locale.US,"%.1f µT",it)}?:"unavailable"}\n$n"
            h.postDelayed(this,1000)
        }}
    }
    override fun onSensorChanged(e:SensorEvent) { safe{
        val s=store?:return@safe;val t=e.timestamp;val arrival=now();val v=e.values
        val spec=sensorSpecs.firstOrNull{it.first==e.sensor.type}?:return@safe
        val name=spec.second
        val uncal=e.sensor.type in listOf(Sensor.TYPE_ACCELEROMETER_UNCALIBRATED,Sensor.TYPE_GYROSCOPE_UNCALIBRATED,Sensor.TYPE_MAGNETIC_FIELD_UNCALIBRATED)
        val fields:List<Any?> = when(name){
            "attitude"->{val q=FloatArray(4);SensorManager.getQuaternionFromVector(q,v);listOf(q[0],q[1],q[2],q[3],"android_rotation_vector_magnetic_ENU",e.accuracy,v.getOrNull(4)?.takeIf{it>=0})}
            "pressure"->listOf(v[0],e.accuracy)
            "gravity","linear_accel"->listOf(v[0],v[1],v[2],e.accuracy)
            else->listOf(v[0],v[1],v[2],e.accuracy,if(uncal)"uncalibrated" else "calibrated_api",if(uncal)v.getOrNull(3) else null,if(uncal)v.getOrNull(4) else null,if(uncal)v.getOrNull(5) else null)
        }
        if(name=="magnetometer"&&!uncal)magnetic=sqrt(v.take(3).sumOf{it.toDouble()*it})
        s.append(name,t,arrival,utc(t),"system_anchor",if(e.accuracy==0)"unreliable" else "",fields)
    }}
    override fun onAccuracyChanged(sensor:Sensor,accuracy:Int){safe{diag("sensor_accuracy","type=${sensor.type};accuracy=$accuracy")}}
    override fun onLocationChanged(l:Location){safe{
        val arrival=now()
        val flags=mutableListOf<String>()
        if(l.elapsedRealtimeNanos<=lastFixNs)flags.add("non_increasing_fix_time")
        if(arrival-l.elapsedRealtimeNanos>3_000_000_000L)flags.add("late_or_cached_fix")
        if(l.elapsedRealtimeNanos>lastFixNs){lastFixNs=l.elapsedRealtimeNanos;fixAccuracy=if(l.hasAccuracy())l.accuracy else null}
        if(lastFixArrivalNs>0 && arrival-lastFixArrivalNs>3_000_000_000L)
            diag("gps_callback_gap","gap_ms=${(arrival-lastFixArrivalNs)/1_000_000L}")
        lastFixArrivalNs=arrival
        store?.append("location",l.elapsedRealtimeNanos,arrival,l.time,"android_location_fix",flags.joinToString(";"),listOf(
            l.latitude,l.longitude,if(l.hasAltitude())l.altitude else null,if(l.hasAltitude())"WGS84_ellipsoid" else null,
            if(l.hasSpeed())l.speed else null,if(l.hasBearing())l.bearing else null,if(l.hasAccuracy())l.accuracy else null,
            if(l.hasVerticalAccuracy())l.verticalAccuracyMeters else null,if(l.hasSpeedAccuracy())l.speedAccuracyMetersPerSecond else null,
            if(l.hasBearingAccuracy())l.bearingAccuracyDegrees else null,l.provider,l.time,
            if(l.hasElapsedRealtimeUncertaintyNanos())l.elapsedRealtimeUncertaintyNanos else null))
    }}
    override fun onProviderEnabled(provider:String){safe{diag("provider_enabled",provider)}}
    override fun onProviderDisabled(provider:String){safe{diag("provider_disabled",provider)}}
    @Deprecated("Legacy listener") override fun onStatusChanged(provider:String?,status:Int,extras:Bundle?){}
    private val gnss=object:GnssMeasurementsEvent.Callback(){
        override fun onGnssMeasurementsReceived(event:GnssMeasurementsEvent){safe{
            val s=store?:return@safe;val c=event.clock;val arrival=now();val t=if(c.hasElapsedRealtimeNanos())c.elapsedRealtimeNanos else arrival
            val flag=if(c.hasElapsedRealtimeNanos())"" else "arrival_time_only"
            lastGnssNs=arrival
            val id=++epoch
            s.append("gnss_epochs",t,arrival,utc(t),"system_anchor",flag,listOf(id,c.timeNanos,if(c.hasFullBiasNanos())c.fullBiasNanos else null,if(c.hasBiasNanos())c.biasNanos else null,if(c.hasBiasUncertaintyNanos())c.biasUncertaintyNanos else null,if(c.hasTimeUncertaintyNanos())c.timeUncertaintyNanos else null,if(c.hasLeapSecond())c.leapSecond else null,c.hardwareClockDiscontinuityCount,if(c.hasElapsedRealtimeNanos())c.elapsedRealtimeNanos else null,if(c.hasElapsedRealtimeUncertaintyNanos())c.elapsedRealtimeUncertaintyNanos else null),c.timeNanos,"gnss_receiver_ns")
            event.measurements.forEach{m->s.append("gnss_measurements",t,arrival,utc(t),"system_anchor",flag,listOf(id,m.constellationType,m.svid,if(m.hasCarrierFrequencyHz())m.carrierFrequencyHz else null,m.receivedSvTimeNanos,m.receivedSvTimeUncertaintyNanos,m.timeOffsetNanos,m.pseudorangeRateMetersPerSecond,m.pseudorangeRateUncertaintyMetersPerSecond,m.cn0DbHz,m.accumulatedDeltaRangeMeters,m.accumulatedDeltaRangeUncertaintyMeters,m.accumulatedDeltaRangeState,m.state,m.multipathIndicator),m.receivedSvTimeNanos,"sv_time_ns")}
        }}
        override fun onStatusChanged(status:Int){safe{diag("gnss_status",status.toString())}}
    }
    private fun mark(type:String,seconds:Int){
        val s=store?:return;val t=now()
        if(type=="calibration_upright" || type=="calibration_starboard_down"){
            s.append("events",t,t,utc(t),"system_anchor","manual",listOf(UUID.randomUUID(),s.id,eventCode,"",type,t+2_000_000_000L,utc(t+2_000_000_000L),5,"hold fixed pose; analysis window begins 2 s after marker"))
            s.flush();return
        }
        if(type=="prestart_armed"){raceId=UUID.randomUUID().toString();currentTarget=t+seconds*1_000_000_000L}
        if(raceId.isEmpty() && type=="observed_start") raceId=UUID.randomUUID().toString()
        val target=if(type=="prestart_armed")currentTarget else null
        s.append("events",t,t,utc(t),"system_anchor","manual",listOf(UUID.randomUUID(),s.id,eventCode,raceId,type,target,target?.let(::utc),seconds.takeIf{it>0},"scheduled target is not an observed start"))
        s.flush()
        if(type=="race_finish"||type=="prestart_cancelled")currentTarget=null
    }
    private fun finish(normal:Boolean=true){
        if(stopped)return;stopped=true
        h.removeCallbacksAndMessages(null)
        try{sensors.unregisterListener(this)}catch(_:Exception){}
        try{location.removeUpdates(this);location.unregisterGnssMeasurementsCallback(gnss)}catch(_:Exception){}
        try{if(normal)store?.finish();store?.close()}catch(e:Exception){status="Storage error: "+e.message}
        wake?.let{if(it.isHeld)it.release()};store=null;activeFile="";active=false
        if(normal && !status.startsWith("Storage error"))status="Session saved — export it below."
        stopForeground(STOP_FOREGROUND_REMOVE);stopSelf()
    }
    override fun onDestroy(){ if(!stopped)h.post{finish(false);worker.quitSafely()} else worker.quitSafely();super.onDestroy() }
}
