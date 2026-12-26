import csv
import io
import json
import math
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
import srl_process as p

class MathTests(unittest.TestCase):
    def test_arbitrary_mount_and_signs(self):
        # Device-to-boat rotation is deliberately neither axis-aligned nor level.
        q=(math.cos(.37),0,math.sin(.37),0)
        x,y,z=[p.rotate(q,v) for v in [(1,0,0),(0,1,0),(0,0,1)]]
        h=tuple(math.sin(.4)*a+math.cos(.4)*b for a,b in zip(y,z))
        axes,tilt=p.matrix_from_poses(z,h)
        for actual,expected in zip(axes,(x,y,z)):
            for a,b in zip(actual,expected):self.assertAlmostEqual(a,b)
        self.assertAlmostEqual(tilt,math.degrees(.4))
        # Compose a device->world mounting inverse and heel around boat x.
        def mul(a,b):
            w,*v=a;s,*u=b
            c=p.cross(v,u)
            return (w*s-p.dot(v,u),*(w*u[i]+s*v[i]+c[i] for i in range(3)))
        inv=(q[0],0,-q[2],0)
        heel=(math.cos(.2),math.sin(.2),0,0)
        hdg,roll,pitch=p.boat_attitude(mul(heel,inv),axes)
        self.assertAlmostEqual(hdg,90);self.assertAlmostEqual(roll,math.degrees(.4));self.assertAlmostEqual(pitch,0)
        pitchq=(math.cos(.15),0,-math.sin(.15),0)
        _,roll,pitch=p.boat_attitude(mul(pitchq,inv),axes)
        self.assertAlmostEqual(roll,0);self.assertAlmostEqual(pitch,math.degrees(.3))
        with self.assertRaises(ValueError):p.matrix_from_poses(z,z)
    def test_clock_exact_and_gaps(self):
        base=1_798_000_000_000_000_000
        row=dict(time_nanos="123456789012345",full_bias_nanos=str(123456789012345-(base-p.GPS_EPOCH_NS+18*p.NS+123)),bias_nanos="123",leap_second="18",elapsed_realtime_nanos="9000000000",monotonic_ns="9000000000",hardware_clock_discontinuity_count="4",utc_epoch_ms=str(base//1_000_000),quality_flags="")
        self.assertEqual(p.clock_anchor(row),(9*p.NS,base,4,18))
        self.assertIsNone(p.clock_anchor(dict(row,leap_second="")))
        c=p.Clock([(0,base,1,18),(p.NS,base+p.NS,1,18),(2*p.NS,base+2*p.NS,2,18),(7*p.NS,base+7*p.NS,2,18)],"gnss")
        self.assertEqual(c.time_at(base+p.STEP),p.STEP)
        self.assertIsNone(c.time_at(base+3*p.STEP))
        self.assertIsNone(c.time_at(base+3*p.NS))
        self.assertIsNone(c.time_at(base-1))
    def test_gap_and_circular_interpolation(self):
        s=p.Series([{"monotonic_ns":"0","cog":"359"},{"monotonic_ns":"1000000000","cog":"1"},{"monotonic_ns":"10000000000","cog":"10"}])
        self.assertAlmostEqual(p.interpolate(s.bracket(p.STEP,2*p.NS),"cog",True),0)
        self.assertIsNone(s.bracket(5*p.NS,2*p.NS))
        self.assertIsNone(s.nearest(5*p.NS,100_000_000))
    def test_heading_cardinals(self):
        axes=((1,0,0),(0,1,0),(0,0,1))
        self.assertAlmostEqual(p.boat_attitude((1,0,0,0),axes)[0],90)
        self.assertAlmostEqual(p.boat_attitude((math.sqrt(.5),0,0,math.sqrt(.5)),axes)[0],0)
    def test_marker_calibration_and_profile(self):
        class Fixture:
            manifest={"device_id":"test-device","boat_name":"Firefly","session_id":"fixture","mount_id":"port-1"}
            def rows(self,name):
                if name=="events":
                    return iter([dict(marker_type="calibration_upright",target_monotonic_ns=str(2*p.NS)),dict(marker_type="calibration_starboard_down",target_monotonic_ns=str(12*p.NS))])
                rows=[]
                for i in range(900):
                    t=i*20_000_000
                    v=(0,0,9.81) if t<10*p.NS else (0,9.81*math.sin(.4),9.81*math.cos(.4))
                    if name=="gyro":v=(0,0,0)
                    rows.append(dict(monotonic_ns=t,quality_flags="",variant="calibrated_api",x=v[0],y=v[1],z=v[2]))
                return iter(rows)
        args=SimpleNamespace(upright=None,starboard=None,duration=5,mount_id=None)
        cal=p.calibration(Fixture(),args)
        self.assertEqual(cal["mount_id"],"port-1")
        self.assertAlmostEqual(cal["reference_tilt_deg"],math.degrees(.4))
        for a,b in zip(cal["device_to_boat_rows"],[(1,0,0),(0,1,0),(0,0,1)]):
            for x,y in zip(a,b):self.assertAlmostEqual(x,y)
        with self.assertRaises(ValueError):
            p.calibration(Fixture(),SimpleNamespace(upright=2,starboard=12,duration=5,mount_id="other"))
    def test_ios_vectors_cardinals_and_tilt(self):
        axes=((1,0,0),(0,1,0),(0,0,1))
        for magnetic,heading in [((1,0,0),0),((0,1,0),90),((-1,0,0),180),((0,-1,0),270)]:
            actual,heel,pitch=p.ios_boat_attitude((0,0,9.81),magnetic,axes)
            self.assertAlmostEqual(actual,heading);self.assertAlmostEqual(heel,0);self.assertAlmostEqual(pitch,0)
        a=.3
        h,heel,pitch=p.ios_boat_attitude((0,9.81*math.sin(a),9.81*math.cos(a)),None,axes)
        self.assertIsNone(h);self.assertAlmostEqual(heel,math.degrees(a));self.assertAlmostEqual(pitch,0)
        h,heel,pitch=p.ios_boat_attitude((9.81*math.sin(a),0,9.81*math.cos(a)),None,axes)
        self.assertAlmostEqual(pitch,math.degrees(a));self.assertAlmostEqual(heel,0)
        self.assertIsNone(p.ios_boat_attitude((0,0,9.81),(0,0,50),axes)[0])
    def test_ios_archive_system_clock_and_calibration(self):
        with tempfile.TemporaryDirectory() as d:
            z=Path(d)/"ios.zip";out=Path(d)/"derived.csv";calpath=Path(d)/"cal.json"
            base=1_798_000_000_000_000_000
            manifest={"schema_version":"0.1-alpha","platform":"ios","segment_id":"s","session_id":"fixture","device_id":"synthetic","boat_name":"Firefly","mount_id":"test-mount","state":"complete","streams":{}}
            def write(archive,name,rows,empty_fields=()):
                f=io.StringIO()
                rows=[dict(segment_id="s",seq=i+1,**row) for i,row in enumerate(rows)]
                w=csv.DictWriter(f,rows[0].keys() if rows else ["segment_id","seq",*empty_fields]);w.writeheader();w.writerows(rows)
                archive.writestr(name+".csv",f.getvalue());manifest["streams"][name]={"rows":len(rows)}
            def v(t,x,y,z,**kw):
                return dict(monotonic_ns=t,quality_flags="",x=x,y=y,z=z,**kw)
            with zipfile.ZipFile(z,"w") as a:
                write(a,"gnss_epochs",[],["monotonic_ns"])
                write(a,"diagnostics",[dict(monotonic_ns=i*p.NS,kind="clock_anchor",detail=f"wall_ms={base//1_000_000+i*1000};elapsed_ns={i*p.NS}") for i in range(20)])
                write(a,"location",[dict(monotonic_ns=i*p.NS,quality_flags="",lat_deg=52,lon_deg=-6,sog_mps=1,cog_true_deg=90,h_acc_m=2) for i in range(20)])
                write(a,"events",[dict(marker_type="calibration_upright",target_monotonic_ns=2*p.NS),dict(marker_type="calibration_starboard_down",target_monotonic_ns=10*p.NS)])
                write(a,"gravity",[v(i*20_000_000,0,0 if i<450 else 9.81*math.sin(.3),9.81 if i<450 else 9.81*math.cos(.3)) for i in range(950)])
                write(a,"gyro",[v(i*20_000_000,0,0,0,variant="raw_api") for i in range(950)])
                write(a,"magnetometer",[v(i*20_000_000,0,40,0,variant="calibrated_api") for i in range(450)]) # no usable heading after 9 s
                a.writestr("manifest.json",json.dumps(manifest))
            r=p.Recording(z)
            with self.assertRaisesRegex(ValueError,"--clock system"):p.make_clock(r,"gnss")
            cal=p.calibration(r,SimpleNamespace(upright=None,starboard=None,duration=5,mount_id=None))
            calpath.write_text(json.dumps(cal))
            result=p.export(r,SimpleNamespace(clock="system",calibration=str(calpath),declination=None,output=str(out)))
            r.close()
            with out.open() as f: rows=list(csv.DictReader(f))
            self.assertGreater(result["orientation_rows"],30)
            self.assertAlmostEqual(float(rows[4]["heading_magnetic_deg"]),90)
            self.assertAlmostEqual(float(rows[25]["heel"]),math.degrees(.3))
            self.assertEqual(rows[25]["heading_magnetic_deg"],"")
            self.assertIn("ios_system_clock_unvalidated",rows[4]["quality_flags"])
            self.assertEqual(rows[4]["orientation_source"],"nearest_ios_gravity_magnetic_estimate")
    def test_export_fixture(self):
        with tempfile.TemporaryDirectory() as d:
            z=Path(d)/"fixture.zip";out=Path(d)/"out.csv"
            base=1_798_000_000_000_000_000
            manifest={"schema_version":"0.1-alpha","segment_id":"s","session_id":"fixture","device_id":"synthetic","boat_name":"fixture","state":"complete","streams":{}}
            def write(archive,name,rows):
                rows=[dict(segment_id="s",seq=i+1,**row) for i,row in enumerate(rows)]
                f=io.StringIO();w=csv.DictWriter(f,rows[0].keys());w.writeheader();w.writerows(rows)
                archive.writestr(name+".csv",f.getvalue());manifest["streams"][name]={"rows":len(rows)}
            with zipfile.ZipFile(z,"w") as a:
                write(a,"gnss_epochs",[dict(monotonic_ns=i*p.NS,elapsed_realtime_nanos=i*p.NS,time_nanos=base+i*p.NS-p.GPS_EPOCH_NS+18*p.NS,full_bias_nanos=0,bias_nanos=0,leap_second=18,hardware_clock_discontinuity_count=1,utc_epoch_ms=(base+i*p.NS)//1_000_000,quality_flags="") for i in range(6)])
                write(a,"location",[dict(monotonic_ns=i*p.NS,quality_flags="",lat_deg=52,lon_deg=-6,sog_mps=1,cog_true_deg=359 if i==0 else 1,h_acc_m=2) for i in [0,1,5]])
                write(a,"attitude",[dict(monotonic_ns=0,native_reference_frame="android_rotation_vector_magnetic_ENU",quality_flags="",q_w=1,q_x=0,q_y=0,q_z=0)])
                a.writestr("manifest.json",json.dumps(manifest))
            r=p.Recording(z)
            args=SimpleNamespace(clock="gnss",calibration=None,output=str(out),declination=None)
            result=p.export(r,args);r.close()
            with out.open() as f: rows=list(csv.DictReader(f))
            self.assertEqual(result["rows"],11)
            self.assertEqual(rows[1]["cog"],"0.0")
            self.assertEqual(rows[6]["latitude"],"")
            self.assertEqual(rows[0]["heel"],"")
            self.assertEqual(rows[0]["utc_epoch_ns"],str(base))

if __name__=="__main__":unittest.main()
