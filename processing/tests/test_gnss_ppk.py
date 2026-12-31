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
try:
    import gnss_ppk as p
except ModuleNotFoundError as e:
    if e.name == "scipy":
        raise unittest.SkipTest("Optional PPK tests require requirements-ppk.txt") from e
    raise
import gnss_multi as multi
import gnss_differential as g
from test_gnss_differential import make_ephemerides, fake_code, hdr, record
from srl_process import NS,GPS_EPOCH_NS

class PPKTests(unittest.TestCase):
    def test_reference_lli_boc(self):
        for lli in ('','0'):self.assertTrue(p.lli_ok('G',lli))
        self.assertTrue(p.lli_ok('E','4'))
        for sys in ('G','E'):
            for lli in ('1','2','3','5','6','7','9'):
                self.assertFalse(p.lli_ok(sys,lli))
        self.assertFalse(p.lli_ok('G','4'))

    def test_phase_atmosphere_sign(self):
        x=g.ecef(53,-6,20);nav=SimpleNamespace(alpha=[1e-8,0,0,0],beta=[100000,0,0,0])
        code=multi.atmosphere(nav,x,1e9,.9,.5,multi.F1)
        trop=multi.atmosphere(nav,x,1e9,.9,.5,0.)
        phase=p.phase_atmosphere(nav,x,1e9,.9,.5)
        self.assertGreater(code,trop);self.assertLess(phase,trop)
        self.assertAlmostEqual(code+phase,2*trop)

    def test_reference_no_bridge_arc_ephemeris_or_outside(self):
        ref=p.PhaseReference.__new__(p.PhaseReference);ref.times=[10.,15.,20.,30.]
        ref.epochs={10.:{'G01':p.BaseValue(2.,1,('a',))},
                    15.:{'G01':p.BaseValue(7.,1,('a',))},
                    20.:{'G01':p.BaseValue(8.,2,('a',))},
                    30.:{'G01':p.BaseValue(18.,2,('a',))}}
        v,span=ref.at('G01',12.,('a',));self.assertEqual(span,5)
        self.assertEqual(v.residual,4.);self.assertEqual(v.arc,1)
        for t,k in [(9,('a',)),(16,('a',)),(25,('a',)),(31,('a',)),(12,('b',))]:
            self.assertEqual(ref.at('G01',t,k),(None,None))

    def test_float_joint_ambiguities_and_clock_gauges(self):
        rng=np.random.default_rng(42);grads=rng.normal(size=(12,3));grads/=np.linalg.norm(grads,axis=1)[:,None]
        rows=[];truth=[]
        for i in range(60):
            # Zero-mean oscillating code error, phase-only model has fractional
            # satellite ambiguities and different common clocks for G/E.
            d=np.array([5*math.sin(2*math.pi*i/10),4*math.cos(2*math.pi*i/10),6*(-1)**i]);truth.append(d)
            obs=[]
            for j,grad in enumerate(grads):
                sys='G' if j<6 else 'E';arc=j+1+(100 if j==3 and i>=30 else 0)
                y=grad@d+0.137*arc+(i*.3 if sys=='G' else -i*.7)
                obs.append(p.Phase(f'{sys}{j+1:02d}',arc,y,grad,.05))
            rows.append(dict(obs=obs,anchor_sigma=5.))
        work=p.filter_observations(rows,10);self.assertEqual(len(work),60)
        sol,res,gauges=p.solve_float(rows,work);self.assertEqual(gauges,2)
        err=np.array([sol[i]-truth[i] for i in range(len(rows))])
        self.assertLess(np.max(np.linalg.norm(err,axis=1)),.03)
        self.assertLess(max(abs(v) for x in res.values() for _,v in x),.01)

    def test_prune_short_and_weak_geometry(self):
        rows=[dict(obs=[p.Phase('G01',1,0.,np.ones(3),.1),p.Phase('E01',2,0.,np.ones(3),.1)],anchor_sigma=5) for i in range(20)]
        self.assertEqual(p.filter_observations(rows),{})
        self.assertEqual(p.solve_float(rows,{}),({},{},0))

    def test_end_to_end_reference_rover_float_and_identity(self):
        t=2400*g.WEEK+360000;base=g.ecef(53,-6,30);enu=g.enu_matrix(base)
        ep=make_ephemerides(t,base)
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp);navpath=d/'nav.rnx';refpath=d/'base.rnx';phone=d/'phone.zip';out=d/'float.csv'
            navpath.write_text(hdr('     3.04           N: GNSS NAV DATA    G','RINEX VERSION / TYPE')+hdr('','END OF HEADER')+''.join(record(e) for e in ep))
            nav=multi.Navigation([navpath]);date=g.GPS_START+g.dt.timedelta(seconds=t)
            reftext=hdr('     3.04           OBSERVATION DATA    G','RINEX VERSION / TYPE')+hdr('G    2 C1C L1C','SYS / # / OBS TYPES')+hdr(''.join(f'{v:14.4f}' for v in base),'APPROX POSITION XYZ')+hdr(f'{date.year:6d}{date.month:6d}{date.day:6d}{date.hour:6d}{date.minute:6d}{float(date.second):13.7f}     GPS','TIME OF FIRST OBS')+hdr('','END OF HEADER')
            def carrier(c,x,bias):
                sat,corrected,_=g.satellite(c,nav.gps)
                rho,_,el,az=g.geometry(sat,x)
                return rho-(corrected-c.p)+p.phase_atmosphere(nav,x,c.t,el,az)+bias
            for i in range(0,51,5):
                dt=date+g.dt.timedelta(seconds=i);reftext+=f'> {dt:%Y %m %d %H %M} {float(dt.second):10.7f}  0 {len(ep):2d}\n'
                for j,e in enumerate(ep):
                    c=fake_code(e,nav.gps,t+i,base,40.+i*.25)
                    ph=carrier(c,base,40.+i*.25+100*j+.31)
                    # Explicit base loss-of-lock for one satellite; no bridging.
                    lli='1' if j==0 and i==20 else '0'
                    if j==0 and i>=20:ph+=p.WAVELENGTH*4
                    reftext+=f'{c.sat}{c.p:14.3f}  {ph/p.WAVELENGTH:14.3f}{lli} \n'
            refpath.write_text(reftext)
            ref=p.PhaseReference(refpath,nav,base)
            key=ep[0].key
            self.assertEqual(ref.at('G01',t+17,key),(None,None))
            self.assertEqual(ref.at('G01',t+22,key),(None,None))
            self.assertIsNotNone(ref.at('G01',t+27,key)[0])
            epochs=[];raw=[];positions={};truth={}
            for i in range(50):
                ts=t+i;rx=round(ts*NS);mono=(10+i)*NS;utc=rx+GPS_EPOCH_NS-18*NS
                x=base+enu.T@np.array([800.+i*.7,500.+i*.15,2.])
                truth[i+1]=x
                code=x+enu.T@np.array([5*math.sin(2*math.pi*i/10),4*math.cos(2*math.pi*i/10),3*(-1)**i])
                lat,lon,h=g.geodetic(code)
                epochs.append(dict(epoch_id=i+1,monotonic_ns=mono,elapsed_realtime_nanos=mono,utc_epoch_ms=utc//1_000_000,
                    time_nanos=mono,full_bias_nanos=mono-rx,bias_nanos=0,leap_second=18,hardware_clock_discontinuity_count=1,quality_flags=''))
                positions[i+1]=dict(epoch_id=str(i+1),monotonic_ns=str(mono),utc_epoch_ns=str(utc),clock_discontinuity='1',
                    standalone_status='ok' if i!=25 else 'missing',standalone_lat_deg=str(lat),standalone_lon_deg=str(lon),
                    standalone_alt_m=str(h),standalone_formal_horizontal_sigma_m='3')
                for j,e in enumerate(ep):
                    c=fake_code(e,nav.gps,ts,x,100.+i*.4)
                    ph=carrier(c,x,100.+i*.4+700*j+.123)
                    state=25
                    if j==1 and i==15:state|=4
                    if j==1 and i>=15:ph+=p.WAVELENGTH*3
                    raw.append(dict(epoch_id=i+1,monotonic_ns=mono,constellation='1',carrier_frequency_hz=1575420000,state=16385,
                       cn0_dbhz=45,received_sv_time_uncertainty_ns=5,multipath=0,received_sv_time_ns=(rx-round(c.p/g.C*NS))%g.WEEK_NS,
                       time_offset_ns=0,svid=int(e.sat[1:]),code_type='C',adr_state=state,adr_m=ph,adr_uncertainty_m=.03,
                       pseudorange_rate_mps='',pseudorange_rate_uncertainty_mps=''))
            manifest=dict(schema_version='0.1-alpha',segment_id='s',streams={})
            with zipfile.ZipFile(phone,'w') as z:
                for name,rows in [('gnss_epochs',epochs),('gnss_measurements',raw)]:
                    a=[dict(segment_id='s',seq=j+1,**r) for j,r in enumerate(rows)]
                    f=io.StringIO();w=csv.DictWriter(f,a[0].keys());w.writeheader();w.writerows(a)
                    z.writestr(name+'.csv',f.getvalue());manifest['streams'][name]={'rows':len(rows)}
                z.writestr('manifest.json',json.dumps(manifest))
            rec=p.Recording(phone)
            try:stats=p.run(rec,nav,ref,positions,'standalone',out,systems='G')
            finally:rec.close()
            self.assertGreaterEqual(stats['float_ok'],45)
            self.assertEqual(stats['no_valid_code_anchor'],1)
            with out.open() as f:z=list(csv.DictReader(f))
            err=[]
            for row in z:
                if row['status']=='float_ok':
                    xyz=g.ecef(*[float(row['float_'+k]) for k in ('lat_deg','lon_deg','alt_m')])
                    err.append(np.linalg.norm(xyz-truth[int(row['epoch_id'])]))
            # Missing anchor splits the ambiguity network; 3D absolute bias
            # remains code-limited even with noise-free carrier observations.
            code_error=[np.linalg.norm(g.ecef(*[float(row['code_'+k]) for k in ('lat_deg','lon_deg','alt_m')])-truth[int(row['epoch_id'])])
                        for row in z if row['status']=='float_ok']
            self.assertLess(np.median(err),1.)
            self.assertLess(np.median(err),.2*np.median(code_error))
            print(f'Synthetic moving-rover median 3D error: code {np.median(code_error):.3f} m; float {np.median(err):.3f} m (not field accuracy)')
            self.assertEqual(z[25]['float_lat_deg'],'')
            self.assertTrue(all(r['ambiguity_mode']=='float_only' for r in z))
            bad={k:dict(v) for k,v in positions.items()};bad[1]['monotonic_ns']='0'
            rec=p.Recording(phone)
            try:
                with self.assertRaisesRegex(ValueError,'does not match'):
                    p.phase_data(rec,nav,ref,bad,'standalone','G',math.radians(10),30)
            finally:rec.close()

if __name__=='__main__':unittest.main()
