package ie.sailing.racelogger

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.os.*
import android.provider.Settings
import android.view.View
import android.widget.*
import java.io.File
import java.util.Locale

class MainActivity:Activity() {
    private val ui=Handler(Looper.getMainLooper())
    private lateinit var state:TextView
    private lateinit var timer:TextView
    private lateinit var boat:EditText
    private lateinit var event:EditText
    private lateinit var team:EditText
    private lateinit var mount:EditText
    private lateinit var start:Button
    private lateinit var fullRate:CheckBox
    private lateinit var stop:Button
    private lateinit var list:LinearLayout
    private lateinit var markerBox:LinearLayout
    private var lastFileSignature=""
    private var pendingExport:String?=null
    private var exporting=false
    private val navy=Color.rgb(11,38,53)
    private val teal=Color.rgb(0,109,119)
    private val refresh=object:Runnable {
        override fun run(){
            val recording=RecorderService.active
            state.text=RecorderService.status
            val elapsed=if(recording)((SystemClock.elapsedRealtimeNanos()-RecorderService.startedNs)/1_000_000_000).coerceAtLeast(0) else 0
            timer.text=if(recording)String.format(Locale.US,"●  RECORDING   %02d:%02d:%02d",elapsed/3600,elapsed/60%60,elapsed%60) else "○  NOT RECORDING"
            timer.setTextColor(if(recording)Color.rgb(166,28,40) else teal)
            start.isEnabled=!recording&&!exporting
            fullRate.isEnabled=!recording&&!exporting
            mount.isEnabled=!recording
            stop.isEnabled=recording;markerBox.visibility=if(recording) View.VISIBLE else View.GONE
            list.visibility=if(recording)View.GONE else View.VISIBLE
            if(!recording)refreshSessions()
            ui.postDelayed(this,1000)
        }
    }
    private fun dp(n:Int)=(n*resources.displayMetrics.density).toInt()
    private fun label(text:String,size:Float=16f)=TextView(this).apply{this.text=text;textSize=size;setTextColor(navy);setPadding(0,dp(8),0,dp(4))}
    private fun button(title:String,action:()->Unit)=Button(this).apply{text=title;isAllCaps=false;minHeight=dp(52);setOnClickListener{action()}}
    private fun field(hint:String,value:String)=EditText(this).apply{this.hint=hint;setText(value);setSingleLine(true);setTextColor(navy)}
    override fun onCreate(savedInstanceState:Bundle?){
        super.onCreate(savedInstanceState);pendingExport=savedInstanceState?.getString("pendingExport")
        window.statusBarColor=navy;window.navigationBarColor=navy
        val prefs=getSharedPreferences("profile",MODE_PRIVATE)
        val root=LinearLayout(this).apply{orientation=LinearLayout.VERTICAL;setPadding(dp(20),dp(15),dp(20),dp(28));setBackgroundColor(Color.rgb(245,248,249))}
        val scroll=ScrollView(this).apply{fitsSystemWindows=true;addView(root)}
        setContentView(scroll)
        root.addView(label("Sailing Race Logger",27f).apply{setTypeface(null,android.graphics.Typeface.BOLD)})
        root.addView(label("Android field test • 0.1.3 alpha",14f))
        timer=label("○  NOT RECORDING",20f);root.addView(timer)
        state=label("Ready",15f);root.addView(state)
        root.addView(label("Boat and event",20f))
        boat=field("Boat / sail number",prefs.getString("boat","")?:"")
        event=field("Shared event code",prefs.getString("event","")?:"")
        team=field("Team (optional)",prefs.getString("team","")?:"")
        root.addView(boat);root.addView(event);root.addView(team)
        mount=field("Mount ID (e.g. port-v1)",prefs.getString("mount","")?:"")
        root.addView(mount)
        root.addView(label("Use a new mount ID if the phone or bracket is moved. Boat and phone identity are saved separately.",13f))
        fullRate=CheckBox(this).apply{text="Full-rate sensors (recommended for comparison tests)";isChecked=prefs.getBoolean("full_rate",true);setTextColor(navy)}
        root.addView(fullRate)
        root.addView(label("Uncheck for balanced rates: 50 Hz acceleration/gyro and 25 Hz magnetic/attitude requested. Both retain all received GNSS and sensor observations.",13f))
        start=button("Start recording"){requestStart()};root.addView(start)
        stop=button("Stop and save"){AlertDialog.Builder(this).setTitle("End session?").setMessage("All races and prestarts remain in the session.").setNegativeButton("Keep recording",null).setPositiveButton("Stop"){_,_->command(RecorderService.STOP)}.show()};root.addView(stop)
        markerBox=LinearLayout(this).apply{orientation=LinearLayout.VERTICAL}
        markerBox.addView(label("Race markers (do not stop session)",18f))
        markerBox.addView(button("Mark prestart — 3 min"){marker("prestart_armed",180)})
        markerBox.addView(button("Mark prestart — 5 min"){marker("prestart_armed",300)})
        markerBox.addView(button("Cancel prestart"){marker("prestart_cancelled",0)})
        markerBox.addView(button("Mark observed start"){marker("observed_start",0)})
        markerBox.addView(button("Mark finish"){marker("race_finish",0)})
        markerBox.addView(label("Mount calibration (before sailing)",18f))
        markerBox.addView(label("With phone fixed in bracket, hold boat upright. Press the marker, then hold still for at least 8 seconds. Repeat with starboard side lowered 10–60° and no added pitch. Offline processing checks stability.",13f))
        markerBox.addView(button("Mark upright pose"){marker("calibration_upright",0)})
        markerBox.addView(button("Mark starboard-down pose"){marker("calibration_starboard_down",0)})
        root.addView(markerBox)
        root.addView(label("Before sailing",18f))
        root.addView(label("Use precise location, allow notifications, then test outdoors with the screen locked. Check Samsung battery settings if sampling stops. This build records raw phone axes; calibration markers allow offline boat heading, heel and trim estimation; no live readings.",14f))
        root.addView(button("Open app settings"){startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,android.net.Uri.parse("package:$packageName")))})
        root.addView(label("Saved sessions",20f))
        list=LinearLayout(this).apply{orientation=LinearLayout.VERTICAL};root.addView(list)
        ui.post(refresh)
    }
    override fun onSaveInstanceState(out:Bundle){super.onSaveInstanceState(out);out.putString("pendingExport",pendingExport)}
    private fun requestStart(){
        if(checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION)!=PackageManager.PERMISSION_GRANTED){
            requestPermissions(arrayOf(Manifest.permission.ACCESS_FINE_LOCATION,Manifest.permission.ACCESS_COARSE_LOCATION),100);return
        }
        if(Build.VERSION.SDK_INT>=33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)!=PackageManager.PERMISSION_GRANTED){
            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS),101);return
        }
        begin()
    }
    override fun onRequestPermissionsResult(code:Int,permissions:Array<String>,results:IntArray){
        super.onRequestPermissionsResult(code,permissions,results)
        if(code==100){if(checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION)==PackageManager.PERMISSION_GRANTED)requestStart() else Toast.makeText(this,"Precise location is required.",Toast.LENGTH_LONG).show()}
        if(code==101){begin()}
    }
    private fun begin(){
        if(RecorderService.active)return
        val lm=getSystemService(LOCATION_SERVICE) as android.location.LocationManager
        if(!lm.isProviderEnabled(android.location.LocationManager.GPS_PROVIDER)){AlertDialog.Builder(this).setMessage("Turn on device location before recording.").setPositiveButton("Settings"){_,_->startActivity(Intent(Settings.ACTION_LOCATION_SOURCE_SETTINGS))}.setNegativeButton("Cancel",null).show();return}
        getSharedPreferences("profile",MODE_PRIVATE).edit().putString("boat",boat.text.toString()).putString("event",event.text.toString()).putString("team",team.text.toString()).putBoolean("full_rate",fullRate.isChecked).putString("mount",mount.text.toString()).apply()
        try{
            startForegroundService(Intent(this,RecorderService::class.java).setAction(RecorderService.START).putExtra("boat",boat.text.toString()).putExtra("event",event.text.toString()).putExtra("team",team.text.toString()).putExtra("full_rate",fullRate.isChecked).putExtra("mount",mount.text.toString().trim()))
            start.isEnabled=false
        }catch(e:Exception){state.text="Could not start: ${e.message}"}
    }
    private fun command(action:String){if(RecorderService.active)startService(Intent(this,RecorderService::class.java).setAction(action))}
    private fun marker(type:String,seconds:Int){
        if(!RecorderService.active)return
        startService(Intent(this,RecorderService::class.java).setAction(RecorderService.MARK).putExtra("type",type).putExtra("seconds",seconds))
        Toast.makeText(this,if(type.startsWith("calibration_"))"Pose marked — hold still for 8 seconds" else "Marker requested",Toast.LENGTH_SHORT).show()
    }
    private fun refreshSessions(){
        val sessions=SessionStore.sessions(this)
        val signature=sessions.joinToString("|"){it.name+":"+it.lastModified()}
        if(signature==lastFileSignature&&list.childCount>0)return
        lastFileSignature=signature
        list.removeAllViews()
        if(sessions.isEmpty())list.addView(label("No saved recordings yet."))
        for(f in sessions){
            val stamp=java.text.SimpleDateFormat("dd MMM HH:mm",Locale.getDefault()).format(java.util.Date(f.lastModified()))
            list.addView(label("$stamp • ${f.length()/1024} KiB\n${f.nameWithoutExtension.take(8)}",14f))
            list.addView(button("Export ZIP"){if(!exporting)chooseExport(f)})
            list.addView(button("Delete recording"){
                AlertDialog.Builder(this).setTitle("Delete this recording permanently?").setNegativeButton("Cancel",null).setPositiveButton("Delete"){_,_->if(!RecorderService.active&&!exporting){f.delete();refreshSessions()}}.show()
            })
        }
    }
    private fun chooseExport(f:File){
        pendingExport=f.name
        startActivityForResult(Intent(Intent.ACTION_CREATE_DOCUMENT).setType("application/zip").addCategory(Intent.CATEGORY_OPENABLE)
            .putExtra(Intent.EXTRA_TITLE,"sailing-${f.nameWithoutExtension}.zip"),200)
    }
    @Deprecated("Activity result used for platform-only prototype")
    override fun onActivityResult(requestCode:Int,resultCode:Int,data:Intent?){
        super.onActivityResult(requestCode,resultCode,data)
        if(requestCode!=200)return
        val name=pendingExport;pendingExport=null
        val uri=data?.data
        if(resultCode!=RESULT_OK||uri==null||name==null||RecorderService.active)return
        val file=File(SessionStore.folder(this),name)
        exporting=true
        Thread{
            val result=try{contentResolver.openOutputStream(uri,"w")?.let{SessionStore.export(file,it)}?:error("Cannot open destination");"ZIP exported successfully"}catch(e:Exception){"Export failed: ${e.message}"}
            runOnUiThread{exporting=false;Toast.makeText(this,result,Toast.LENGTH_LONG).show()}
        }.start()
    }
    override fun onResume(){super.onResume();RecorderService.appVisible=true}
    override fun onPause(){RecorderService.appVisible=false;super.onPause()}
    override fun onDestroy(){ui.removeCallbacksAndMessages(null);super.onDestroy()}
}
