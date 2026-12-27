import csv
import io
import json
import math
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
import numpy as np
import gnss_differential as g
from srl_process import Recording,NS,GPS_EPOCH_NS

def hdr(body,label):return f"{body:<60}{label}\n"
def num(x):return f"{x:19.12E}".replace("E","D")
def record(e):
    date=g.GPS_START+g.dt.timedelta(seconds=e.toc)
    first=f"{e.sat} {date:%Y %m %d %H %M %S}"+''.join(num(x) for x in (e.af0,e.af1,e.af2))+"\n"
    fields=[(e.iode,e.crs,e.dn,e.m0),(e.cuc,e.e,e.cus,e.sqrt_a),(e.toe,e.cic,e.omega0,e.cis),(e.i0,e.crc,e.w,e.omega_dot),(e.idot,0,e.week,0),(2,e.health,e.tgd,e.iode),(e.toe,4,0,0)]
    return first+''.join('    '+''.join(num(x) for x in row)+'\n' for row in fields)

def make_ephemerides(t,base):
    # Deterministic circular synthetic constellation, retain well-spaced visible satellites.
    rng=np.random.default_rng(42);out=[]
    for i in range(500):
        e=g.Eph(f"G{len(out)+1:02d}",t,1e-5,0,0,1,0,0,float(rng.uniform(0,2*math.pi)),0,.005,0,5153.795, t%g.WEEK,0,float(rng.uniform(0,2*math.pi)),0,.96,0,0,-8e-9,0,int(t//g.WEEK),0,-2e-9)
        pos,_=e.state(t-.075)
        if g.geometry(pos,base)[2]>math.radians(15):out.append(e)
        if len(out)==10:return out
    raise AssertionError("not enough visible")

def fake_code(e,nav,t,x,bias):
    # Inject a satellite-specific range error shared by base and rover.
    p=23e6
    for _ in range(10):
        c=g.Code(e.sat,p,2,45,t,t-p/g.C)
        sat,corrected,_=g.satellite(c,nav)
        rho,_,el,az=g.geometry(sat,x)
        p=rho+g.atmosphere(nav,x,t,el,az)+bias-(corrected-p)
    return g.Code(e.sat,p,2,45,t,t-p/g.C)

class GNSS(unittest.TestCase):
    def test_integer_pseudorange_and_flags(self):
        rx=2450*g.WEEK_NS+456789123456789
        e={'bias_nanos':'.25'}
        r=dict(constellation='1',carrier_frequency_hz='1575420000',state='16385',cn0_dbhz='45',received_sv_time_uncertainty_ns='5',multipath='0',received_sv_time_ns=str(rx%g.WEEK_NS-70_000_000),time_offset_ns='0.5',svid='1')
        c,err=g.phone_code(e,r,rx)
        self.assertIsNone(err);self.assertAlmostEqual(c.p,(.07+.25e-9)*g.C,places=6)
        self.assertTrue(c.assumed)
        self.assertEqual(g.phone_code(e,dict(r,state='17'),rx)[1],'unresolved_code_time')
        self.assertEqual(g.phone_code(e,dict(r,code_type='X'),rx)[1],'not_c1c')
        self.assertEqual(g.phone_code(e,dict(r,multipath='1'),rx)[1],'multipath_flag')
        # Week rollover: receive 0.02s into new week, transmit previous week.
        c,err=g.phone_code({'bias_nanos':'0'},dict(r,received_sv_time_ns=str(g.WEEK_NS-50_000_000),time_offset_ns='0'),2451*g.WEEK_NS+20_000_000)
        self.assertIsNone(err);self.assertAlmostEqual(c.p,.07*g.C)
        self.assertLess(c.tx,c.t)
    def test_ecef_and_circular_orbit(self):
        for lat,lon,h in [(0,0,0),(53,-6,32),(-45,179,100)]:
            actual=g.geodetic(g.ecef(lat,lon,h))
            np.testing.assert_allclose(actual,[lat,lon,h],atol=1e-7)
        t=2400*g.WEEK
        e=g.Eph('G01',t,1e-5,0,0,1,0,0,0,0,0,0,5153.795,0,0,0,0,0,0,0,0,0,2400,0,2e-9)
        pos,clock=e.state(t);np.testing.assert_allclose(pos,[5153.795**2,0,0],atol=1e-6)
        self.assertAlmostEqual(clock,1e-5-2e-9)
        with self.assertRaises(ValueError):e.state(t+7201)
    def test_end_to_end_differential(self):
        t=2400*g.WEEK+360000
        base=g.ecef(53,-6,30);true=base+g.enu_matrix(base).T@np.array([800.,500.,2.])
        ep=make_ephemerides(t,base)
        with tempfile.TemporaryDirectory() as d:
            d=Path(d);navpath=d/'test.rnx';obs=d/'base.rnx';phone=d/'phone.zip';out=d/'out.csv'
            navpath.write_text(hdr('     3.05           N: GNSS NAV DATA    M','RINEX VERSION / TYPE')+hdr('','END OF HEADER')+''.join(record(e) for e in ep))
            nav=g.Navigation([navpath]);self.assertEqual(len(nav.by_sat),10)
            date=g.GPS_START+g.dt.timedelta(seconds=t)
            bcodes=[];rcodes=[]
            for j,e in enumerate(ep):
                # Common deterministic error: large enough to expose improvement.
                error=16*math.sin(1.7*j)
                bcodes.append(fake_code(e,nav,t,base,40+error))
                rcodes.append(fake_code(e,nav,t,true,100+error))
            obs.write_text(hdr('     3.05           OBSERVATION DATA    G','RINEX VERSION / TYPE')+
                hdr('G    2 C1C L1C','SYS / # / OBS TYPES')+
                hdr(''.join(f'{v:14.4f}' for v in base),'APPROX POSITION XYZ')+
                hdr(f'{date.year:6d}{date.month:6d}{date.day:6d}{date.hour:6d}{date.minute:6d}{float(date.second):13.7f}     GPS','TIME OF FIRST OBS')+
                hdr('','END OF HEADER')+f'> {date:%Y %m %d %H %M} {float(date.second):10.7f}  0 {len(bcodes):2d}\n'+
                ''.join(f'{c.sat}{c.p:14.3f}  {123.0:14.3f}  \n' for c in bcodes))
            # Actual RINEX station archives may finish with an undated flag-4
            # metadata event; fixed-width flag/count must not be parsed as time.
            second_date=date+g.dt.timedelta(seconds=5)
            later=[fake_code(e,nav,t+5,base,40+16*math.sin(1.7*j)) for j,e in enumerate(ep)]
            with obs.open('a') as f:
                f.write(f'> {second_date:%Y %m %d %H %M} {float(second_date.second):10.7f}  0 {len(later):2d}\n')
                f.write(''.join(f'{c.sat}{c.p:14.3f}  {123.0:14.3f}  \n' for c in later))
                f.write('>                              4  1\n'+hdr('   10','# OF SATELLITES'))
            ref=g.Reference([obs],base)
            self.assertEqual(len(ref.times),2)
            lo=g.base_corrections(g.prepare(ref.epochs[t].values(),nav),nav,base,math.radians(10))
            hi=g.base_corrections(g.prepare(ref.epochs[t+5].values(),nav),nav,base,math.radians(10))
            mid,span=g.interpolate_corrections(ref,nav,t+2.5,math.radians(10),5.1)
            self.assertEqual(span,5)
            self.assertGreaterEqual(len(mid),5)
            for sat,(value,key) in mid.items():
                self.assertAlmostEqual(value,(lo[sat][0]+hi[sat][0])/2)
                self.assertEqual(key,lo[sat][1])
            self.assertEqual(g.interpolate_corrections(ref,nav,t+2.5,math.radians(10),4),({},None))
            self.assertEqual(g.interpolate_corrections(ref,nav,t-1,math.radians(10),5.1),({},None))
            ref.breaks=[t+2]
            self.assertEqual(g.interpolate_corrections(ref,nav,t+2.5,math.radians(10),5.1),({},None))
            ref.breaks=[]
            self.assertIsNone(ref.nearest(t+2,.6))
            clock=int(t*NS)
            mono=10*NS;wall=(clock+GPS_EPOCH_NS-18*NS)//1_000_000
            manifest={'schema_version':'0.1-alpha','segment_id':'s','streams':{},'state':'complete'}
            def put(z,name,rows):
                rows=[dict(segment_id='s',seq=i+1,**row) for i,row in enumerate(rows)]
                stream=io.StringIO();w=csv.DictWriter(stream,rows[0].keys());w.writeheader();w.writerows(rows)
                z.writestr(name+'.csv',stream.getvalue());manifest['streams'][name]={'rows':len(rows)}
            with zipfile.ZipFile(phone,'w') as z:
                put(z,'gnss_epochs',[dict(epoch_id='1',monotonic_ns=mono,elapsed_realtime_nanos=mono,utc_epoch_ms=wall,time_nanos=mono,full_bias_nanos=mono-clock,bias_nanos=0,leap_second=18,hardware_clock_discontinuity_count=1,quality_flags='')])
                put(z,'gnss_measurements',[dict(epoch_id='1',monotonic_ns=mono,constellation='1',carrier_frequency_hz=1575420000,state=16385,cn0_dbhz=45,received_sv_time_uncertainty_ns=5,multipath=0,received_sv_time_ns=(clock-round(c.p/g.C*NS))%g.WEEK_NS,time_offset_ns=0,svid=int(c.sat[1:]),code_type='C') for c in rcodes])
                lat,lon,h=g.geodetic(true+np.array([20,30,10]))
                put(z,'location',[dict(monotonic_ns=mono,quality_flags='',lat_deg=lat,lon_deg=lon,altitude_m=h,h_acc_m=5)])
                z.writestr('manifest.json',json.dumps(manifest))
            rec=Recording(phone)
            a=g.audit(rec);self.assertEqual(a['code_candidates'],10)
            result=g.run(rec,nav,ref,out,math.radians(10),.6,50);rec.close()
            self.assertEqual(result['differential_ok'],1)
            with out.open() as f:r=next(csv.DictReader(f))
            pos=lambda p:g.ecef(*(float(r[p+'_'+k]) for k in ('lat_deg','lon_deg','alt_m')))
            raw_error=np.linalg.norm(pos('standalone')-true)
            corrected_error=np.linalg.norm(pos('differential')-true)
            self.assertLess(corrected_error,.5)
            self.assertGreater(raw_error,2)
            self.assertLess(corrected_error,raw_error/5)
            self.assertEqual(r['code_type_assumed'],'False')
            print(f"Synthetic 3D error: standalone {raw_error:.3f} m; corrected {corrected_error:.3f} m (not field accuracy)")
if __name__=='__main__':unittest.main()
