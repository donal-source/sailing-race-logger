import csv, io, json, math, tempfile, unittest, zipfile
from pathlib import Path
import numpy as np
try:
    import gnss_relative as r
except ModuleNotFoundError as e:
    if e.name=='scipy': raise unittest.SkipTest('Optional SciPy required') from e
    raise
import gnss_differential as g
import gnss_multi as multi
from test_gnss_differential import make_ephemerides, fake_code, hdr, record
from srl_process import NS,GPS_EPOCH_NS

class RelativeTests(unittest.TestCase):
    def test_exact_integer_time_matching(self):
        def rows(times):return [dict(utc=t,seed=np.zeros(3)) for t in times]
        t=1798728508000000000
        self.assertEqual(r.match_epochs(rows([t,t+NS,t+2*NS]),rows([t+1000,t+NS+3_000_000,t+2*NS])),{0:0,2:2})
        self.assertEqual(r.match_epochs(rows([t]),rows([t-1000,t+1000])),{})
        self.assertEqual(r.match_epochs(rows([t,t+1000]),rows([t+900])),{1:0})

    def test_two_moving_phones_synthetic_variable_baseline(self):
        t=2400*g.WEEK+360000; origin=g.ecef(53,-6,30); enu=g.enu_matrix(origin)
        ep=make_ephemerides(t,origin)
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp);navpath=d/'nav.rnx'
            navpath.write_text(hdr('     3.04           N: GNSS NAV DATA    G','RINEX VERSION / TYPE')+hdr('','END OF HEADER')+''.join(record(e) for e in ep))
            nav=multi.Navigation([navpath]);truth={}
            def make_phone(which):
                epochs=[];raw=[];pos={};path=d/f'{which}.zip'
                for i in range(60):
                    rx=round((t+i)*NS);utc=rx+GPS_EPOCH_NS-18*NS;mono=(i+10+which*1000)*NS
                    x=origin+enu.T@np.array([i*.8,i*.3,0.])
                    baseline=np.array([2+i*.13,6-i*.12,.3*math.sin(i/9)])
                    if which:x=x+enu.T@baseline
                    truth[i+1]=baseline
                    seed=x+enu.T@np.array([3*math.sin(i),4*math.cos(i),2*math.sin(i*.1)])
                    lat,lon,h=g.geodetic(seed)
                    epochs.append(dict(epoch_id=i+1,monotonic_ns=mono,elapsed_realtime_nanos=mono,utc_epoch_ms=utc//1_000_000,time_nanos=mono,full_bias_nanos=mono-rx,bias_nanos=0,leap_second=18,hardware_clock_discontinuity_count=1,quality_flags=''))
                    pos[i+1]=dict(epoch_id=str(i+1),monotonic_ns=str(mono),utc_epoch_ns=str(utc),clock_discontinuity='1',standalone_status='missing' if which and i==30 else 'ok',standalone_lat_deg=str(lat),standalone_lon_deg=str(lon),standalone_alt_m=str(h),standalone_formal_horizontal_sigma_m='3')
                    for j,e in enumerate(ep):
                        clock=100+which*1000+i*.6
                        # Shared satellite-specific code bias cancels; receiver noise is zero mean.
                        c=fake_code(e,nav.gps,t+i,x,clock+12*math.sin(j)+which*2*math.sin(i*2+j))
                        sat,corrected,_=g.satellite(c,nav.gps)
                        rho,_,el,az=g.geometry(sat,x)
                        phase=rho-(corrected-c.p)+r.ppk.phase_atmosphere(nav,x,t+i,el,az)+clock+700*j+which*(j*.137+.41)
                        state=25
                        if which and j==1:
                            if i==12:state|=4
                            if i>=12:phase+=r.ppk.WAVELENGTH*3
                        raw.append(dict(epoch_id=i+1,monotonic_ns=mono,constellation='1',carrier_frequency_hz=1575420000,state=16385,cn0_dbhz=45,received_sv_time_uncertainty_ns=5,multipath=0,received_sv_time_ns=(rx-round(c.p/g.C*NS))%g.WEEK_NS,time_offset_ns=0,svid=int(e.sat[1:]),code_type='C',adr_state=state,adr_m=phase,adr_uncertainty_m=.03,pseudorange_rate_mps='',pseudorange_rate_uncertainty_mps=''))
                seg=f's{which}';manifest=dict(schema_version='0.1-alpha',segment_id=seg,streams={})
                with zipfile.ZipFile(path,'w') as z:
                    for name,rows in [('gnss_epochs',epochs),('gnss_measurements',raw)]:
                        data=[dict(segment_id=seg,seq=j+1,**row) for j,row in enumerate(rows)]
                        f=io.StringIO();w=csv.DictWriter(f,data[0]);w.writeheader();w.writerows(data)
                        z.writestr(name+'.csv',f.getvalue());manifest['streams'][name]={'rows':len(data)}
                    z.writestr('manifest.json',json.dumps(manifest))
                return r.Recording(path),pos
            a,ap=make_phone(0);b,bp=make_phone(1);out=d/'relative.csv'
            try:
                stats=r.run(a,b,nav,ap,bp,out,'G')
                with self.assertRaisesRegex(ValueError,'distinct'):r.run(a,a,nav,ap,ap,d/'bad.csv','G')
                bad={k:dict(v) for k,v in bp.items()};bad[1]['monotonic_ns']='0'
                with self.assertRaisesRegex(ValueError,'does not match'):r.run(a,b,nav,ap,bad,d/'bad.csv','G')
            finally:a.close();b.close()
            self.assertGreaterEqual(stats['float_ok'],55)
            with out.open() as f:rows=list(csv.DictReader(f))
            self.assertEqual(rows[30]['status'],'unmatched_epoch')
            self.assertEqual(rows[30]['float_e_m'],'')
            errs=[]
            for row in rows:
                if row['status']=='float_ok':
                    xyz=np.array([float(row[f'float_{k}_m']) for k in 'enu'])
                    errs.append(np.linalg.norm(xyz-truth[int(row['a_epoch_id'])]))
            self.assertLess(np.median(errs),.5)
            self.assertLess(np.max(errs),1.)
            print('Synthetic varying relative baseline median/max 3D error (m):',np.median(errs),np.max(errs))
if __name__=='__main__':unittest.main()
