import math
import csv
import io
import json
import tempfile
import zipfile
from pathlib import Path
import unittest
from dataclasses import replace
from types import SimpleNamespace
import numpy as np
import gnss_differential as g
import gnss_motion as m
from test_gnss_differential import make_ephemerides, fake_code

class MotionTests(unittest.TestCase):
    def test_phase_flags(self):
        for state in (0,1,16,25|2,25|4): self.assertFalse(m.phase_ok(state))
        for state in (9,25): self.assertTrue(m.phase_ok(state))

    def test_velocity_fit_outlier_and_geometry(self):
        rng=np.random.default_rng(42)
        H=rng.normal(size=(10,3));H/=np.linalg.norm(H,axis=1)[:,None]
        v=np.array([2.,-1.,.3]);y=H@v+3
        y[2]+=20
        rows=[(str(i),[*h,1.],z,.1) for i,(h,z) in enumerate(zip(H,y))]
        r,why=m.velocity_fit(rows,.05,1)
        self.assertIsNone(why);self.assertEqual(r.count,9);np.testing.assert_allclose(r.velocity,v,atol=1e-10)
        self.assertEqual(m.velocity_fit(rows[:4],.05,1)[1],'insufficient_satellites')
        self.assertEqual(m.velocity_fit([(str(i),[1.,0.,0.,1.],0.,.1) for i in range(6)],.05,1)[1],'poor_geometry')

    def test_tdcp_and_doppler_synthetic_orbit(self):
        t=2400*g.WEEK+360000
        x=g.ecef(53,-6,20);enu=g.enu_matrix(x);vel=np.array([1.3,-.6,.1]);x1=x+enu.T@vel
        ep=make_ephemerides(t,x)
        nav=SimpleNamespace(select=lambda sat,tx:next(e for e in ep if e.sat==sat),alpha=None,beta=None)
        a={};b={}
        for i,e in enumerate(ep):
            for ts,xx,clock,res in [(t,x,3.,a),(t+1,x1,4.,b)]:
                c=fake_code(e,nav,ts,xx,0)
                pos,p,key=g.satellite(c,nav);cm=p-c.p
                rho,grad,_,_=g.geometry(pos,xx)
                phase=rho-cm+1000*i+clock
                o=m.Observation(c,pos,cm,key,phase,.03,None,None)
                # Independent finite difference of moving receiver geometry and clock.
                _,sc=e.state(c.tx);tc=c.tx-sc
                p0,c0=e.state(tc-.25);p1,c1=e.state(tc+.25)
                rate=(g.geometry(p1,xx+enu.T@vel*.25)[0]-g.geometry(p0,xx-enu.T@vel*.25)[0]-g.C*(c1-c0))/.5+1.
                res[e.sat]=replace(o,rate=rate,rate_sigma=.05)
        r,why=m.tdcp(a,b,x,enu,1.,math.radians(10))
        self.assertIsNone(why);np.testing.assert_allclose(r.velocity,vel,atol=.003)
        r,why=m.doppler(b,nav,x1,enu,math.radians(10))
        self.assertIsNone(why);np.testing.assert_allclose(r.velocity,vel,atol=.003)
        # Ephemeris change or phase unavailable cannot be differenced.
        b={sat:replace(o,key=('changed',)) for sat,o in b.items()}
        self.assertEqual(m.tdcp(a,b,x,enu,1.,math.radians(10))[1],'insufficient_satellites')

    def test_tridiagonal_matches_dense(self):
        d=[3.,4.,3.,5.];o=[-.5,-1.,-.7];b=np.arange(8).reshape(4,2)
        A=np.diag(d)+np.diag(o,1)+np.diag(o,-1)
        x,v=m.tridiagonal(d,o,b)
        np.testing.assert_allclose(x,np.linalg.solve(A,b))
        np.testing.assert_allclose(v,np.diag(np.linalg.inv(A)))

    def test_smoothing_no_anchor_no_bridge_no_extrapolation(self):
        def row(i,anchor=None,edge=True,clock=1):
            return dict(id=i,utc=i*10**9,mono=i*10**9,clock=clock,anchor=None if anchor is None else np.array(anchor,dtype=float),
                        anchor_sigma=5.,edge=np.array([1.,0.]) if edge else None,edge_sigma=.05)
        rows=[row(0,[5,3],False),row(1),row(2),row(3,[8,3]),row(4,edge=False),row(5),
              row(6,[100,0],False,2),row(7,clock=2)]
        out,pieces=m.smooth(rows,anchor_interval=1,max_anchor_age=2)
        for i in range(4):np.testing.assert_allclose(out[i][0],[5+i,3],atol=1e-8)
        self.assertIsNone(out[4]);self.assertIsNone(out[5]);self.assertNotEqual(pieces[3],pieces[4])
        np.testing.assert_allclose(out[7][0],[101,0],atol=1e-8)
        self.assertFalse(m.contiguous(rows[5],rows[6]))
        long=[row(0,[0,0],False)]+[row(i) for i in range(1,5)]
        limited,_=m.smooth(long,max_anchor_age=2)
        self.assertIsNotNone(limited[2]);self.assertIsNone(limited[3])
        self.assertFalse(m.contiguous(row(0),dict(row(1),mono=1_100_000_000)))
        self.assertFalse(m.contiguous(row(0),dict(row(1),utc=None)))

    def test_end_to_end_and_position_identity(self):
        t=2400*g.WEEK+360000
        x=g.ecef(53,-6,20);enu=g.enu_matrix(x);ep=make_ephemerides(t,x)
        nav=SimpleNamespace(select=lambda sat,tx:next(e for e in ep if e.sat==sat),alpha=None,beta=None)
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp);zpath=d/'test.zip';result=d/'motion.csv'
            epochs=[];raw=[];positions={}
            for i in range(3):
                ts=t+i;rx=int(ts*g.NS);mono=(10+i)*g.NS
                utc=rx+g.GPS_EPOCH_NS-18*g.NS
                xx=x+enu.T@np.array([i,-i*.25,0.])
                epochs.append(dict(epoch_id=i+1,monotonic_ns=mono,elapsed_realtime_nanos=mono,utc_epoch_ms=utc//1_000_000,
                    time_nanos=mono,full_bias_nanos=mono-rx,bias_nanos=0,leap_second=18,hardware_clock_discontinuity_count=1,quality_flags=''))
                lat,lon,h=g.geodetic(xx)
                positions[i+1]=dict(epoch_id=str(i+1),monotonic_ns=str(mono),utc_epoch_ns=str(utc),clock_discontinuity='1',
                    mode='primary',requested_systems='GECR',standalone_systems='CEGR',standalone_status='ok',standalone_lat_deg=str(lat),standalone_lon_deg=str(lon),standalone_alt_m=str(h),standalone_formal_horizontal_sigma_m='3')
                for j,eph in enumerate(ep):
                    c=fake_code(eph,nav,ts,xx,0);sat,pr,key=g.satellite(c,nav)
                    phase=g.geometry(sat,xx)[0]-(pr-c.p)+j*1000
                    raw.append(dict(epoch_id=i+1,monotonic_ns=mono,constellation='1',carrier_frequency_hz=1575420000,state=16385,
                        cn0_dbhz=45,received_sv_time_uncertainty_ns=5,multipath=0,received_sv_time_ns=(rx-round(c.p/g.C*g.NS))%g.WEEK_NS,
                        time_offset_ns=0,svid=int(eph.sat[1:]),code_type='C',adr_state=25,adr_m=phase,adr_uncertainty_m=.03,
                        pseudorange_rate_mps='',pseudorange_rate_uncertainty_mps=''))
            manifest=dict(schema_version='0.1-alpha',segment_id='s',streams={})
            with zipfile.ZipFile(zpath,'w') as z:
                for name,rows in [('gnss_epochs',epochs),('gnss_measurements',raw)]:
                    rows=[dict(segment_id='s',seq=i+1,**r) for i,r in enumerate(rows)]
                    f=io.StringIO();w=csv.DictWriter(f,rows[0].keys());w.writeheader();w.writerows(rows)
                    z.writestr(name+'.csv',f.getvalue());manifest['streams'][name]={'rows':len(rows)}
                z.writestr('manifest.json',json.dumps(manifest))
            rec=g.Recording(zpath)
            try:
                stats=m.run(rec,nav,positions.copy(),'standalone',result,anchor_interval=1)
                self.assertEqual(stats['tdcp_ok'],2);self.assertEqual(stats['fused_ok'],3)
            finally:rec.close()
            with result.open() as f:r=list(csv.DictReader(f))
            self.assertEqual(r[0]['anchor_model'],'multi_primary_GECR');self.assertEqual(r[0]['anchor_systems'],'CEGR');self.assertEqual(r[0]['tdcp_status'],'clock_or_gap');self.assertEqual(r[1]['edge_source'],'tdcp')
            self.assertAlmostEqual(float(r[2]['edge_e_m']),1,places=2)
            bad={k:dict(v) for k,v in positions.items()};bad[1]['monotonic_ns']='0'
            rec=g.Recording(zpath)
            try:
                with self.assertRaisesRegex(ValueError,'does not match'):
                    m.build_epochs(rec,nav,bad,'standalone',math.radians(10))
            finally:rec.close()

if __name__=='__main__':unittest.main()
