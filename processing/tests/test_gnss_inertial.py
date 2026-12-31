import math
import csv
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
import numpy as np
import gnss_inertial as m
from srl_process import NS

class InertialTests(unittest.TestCase):
    def test_quaternion_and_declination(self):
        q=np.array([[math.sqrt(.5),0,0,math.sqrt(.5)]])
        np.testing.assert_allclose(m.rotate(q,np.array([[1.,0,0]])),[[0,1,0]],atol=1e-12)
        np.testing.assert_allclose(m.to_true(np.array([[0.,1,0]]),90),[[1,0,0]],atol=1e-12)
        np.testing.assert_allclose(m.to_true(np.array([[0.,1,0]]),-90),[[-1,0,0]],atol=1e-12)

    def test_integer_interpolation_sign_and_gap(self):
        base=1_700_000_000_000_000_000
        t=np.array([base,base+50_000_000,base+250_000_000],dtype=np.int64)
        q=np.array([[1.,0,0,0],[-1.,0,0,0],[1.,0,0,0]])
        out=m.interpolate(t,q,[base-1,base+25_000_000,base+50_000_000,base+100_000_000,base+250_000_001],True)
        np.testing.assert_allclose(out[1],[1,0,0,0])
        np.testing.assert_allclose(out[2],[-1,0,0,0])
        self.assertTrue(np.isnan(out[[0,3,4]]).all())
        v=np.array([[0.,0],[np.nan,np.nan],[0,0]])
        self.assertTrue(np.isnan(m.interpolate(t,v,[base+25_000_000])).all())

    def test_gyro_gate_checks_rotation_direction(self):
        t=np.arange(21,dtype=np.int64)*20_000_000
        theta=t/NS
        q=np.column_stack((np.cos(theta/2),np.zeros((len(t),2)),np.sin(theta/2)))
        gyro=np.tile([0.,0.,1.],(len(t),1))
        self.assertTrue(m.attitude_gyro_check(t,q,t,gyro).all())
        self.assertFalse(m.attitude_gyro_check(t,q,t,-gyro).any())
        q[10]=-q[10]  # quaternion sign is not a physical rotation
        self.assertTrue(m.attitude_gyro_check(t,q,t,gyro).all())

    def test_integral_piecewise_linear(self):
        t=np.array([0,NS//2,NS],dtype=np.int64)
        sec=t/NS
        v,p=m.integrate(t,np.column_stack((2*sec, np.ones(3)*3)))
        np.testing.assert_allclose(v,np.column_stack((sec**2,3*sec)))
        np.testing.assert_allclose(p,np.column_stack((sec**3/3,1.5*sec**2)))

    def test_edge_rejects_bad_sensor_or_dropout(self):
        t=np.arange(51,dtype=np.int64)*20_000_000
        a=np.tile([1.,0,0,0,0,.2],(len(t),1))
        grid=np.arange(11,dtype=np.int64)*100_000_000
        e=m.edge_imu(t,a,0,NS,grid)
        np.testing.assert_allclose(e['dv'],[1,0]);np.testing.assert_allclose(e['dp'],[.5,0])
        good=(t<350_000_000)|(t>550_000_000)
        self.assertIsNone(m.edge_imu(t[good],a[good],0,NS,grid))
        a[25]=np.nan
        self.assertIsNone(m.edge_imu(t,a,0,NS,grid))

    def test_curve_matches_endpoints_and_derivative(self):
        t=np.linspace(0,1,1001);v=np.column_stack((t*t,t));p=np.column_stack((t**3/3,t*t/2))
        p0=np.array([2.,3.]);p1=np.array([3.,5.]);v0=np.array([.5,1.]);v1=np.array([1.5,2.])
        pp,vv=m.curve(p0,p1,v0,v1,1,t,v,p)
        np.testing.assert_allclose(pp[[0,-1]],[p0,p1],atol=1e-10)
        np.testing.assert_allclose(vv[[0,-1]],[v0,v1],atol=1e-10)
        np.testing.assert_allclose((pp[2:]-pp[:-2])/.002,vv[1:-1],atol=2e-6)

    def test_velocity_fit_known_acceleration_and_no_double_count(self):
        rows=[dict(doppler=np.array([i,0.]),doppler_sigma=.3,edge=np.array([i-.5,0.]),edge_sigma=.15,edge_source='tdcp') for i in range(4)]
        edges=[dict(dt=1.,imu=dict(dv=np.array([1.,0]),dp=np.array([.5,0])),bias=np.zeros(2)) for _ in range(3)]
        expected=np.array([[i,0.] for i in range(4)])
        for use in (True,False):np.testing.assert_allclose(m.fit_velocities(rows,edges,use),expected,atol=1e-12)
        for r in rows:r.update(edge=np.array([100.,100.]),edge_source='doppler_trapezoid')
        np.testing.assert_allclose(m.fit_velocities(rows,edges,False),expected,atol=1e-12)
        for r in rows:r['doppler']=None
        self.assertIsNone(m.fit_velocities(rows,edges,True))

    def test_end_to_end_and_strict_heading_fallback(self):
        from srl_process import GPS_EPOCH_NS
        start=1_700_000_000*NS
        epochs=[];rows=[]
        for i in range(3):
            mono=(10+i)*NS;utc=start+i*NS;rx=utc-GPS_EPOCH_NS+18*NS
            epochs.append(dict(epoch_id=i+1,monotonic_ns=mono,elapsed_realtime_nanos=mono,
                utc_epoch_ms=utc//1_000_000,time_nanos=mono,full_bias_nanos=mono-rx,bias_nanos=0,
                leap_second=18,hardware_clock_discontinuity_count=1,quality_flags=''))
            rows.append(dict(epoch_id=i+1,monotonic_ns=mono,utc_epoch_ns=utc,clock_discontinuity=1,piece_id=1,
                fused_status='smoothed',fused_lat_deg=0,fused_lon_deg=i/111319.49,doppler_status='ok',
                doppler_ve_mps=1,doppler_vn_mps=0,doppler_sigma_mps=.3,
                edge_e_m=1 if i else '',edge_n_m=0 if i else '',edge_sigma_m=.15 if i else '',
                edge_source='tdcp' if i else 'none',anchor_source='standalone',anchor_model='multi_primary_GECR'))
        base=[dict(monotonic_ns=t,quality_flags='',sensor_accuracy='3') for t in range(10*NS,12*NS+1,20_000_000)]
        streams={'gnss_epochs':[{k:str(v) for k,v in r.items()} for r in epochs],
                 'attitude':[dict(r,q_w=1,q_x=0,q_y=0,q_z=0,heading_accuracy_rad='',native_reference_frame='android_rotation_vector_magnetic_ENU') for r in base],
                 'gravity':[dict(r,x=0,y=0,z=9.81) for r in base],
                 'linear_accel':[dict(r,x=0,y=0,z=0) for r in base],
                 'gyro':[dict(r,x=0,y=0,z=0,variant='calibrated_api') for r in base]}
        rec=SimpleNamespace(manifest={'raw_coordinate_frame':'Android device axes'},rows=lambda n:iter(streams[n]))
        with tempfile.TemporaryDirectory() as d:
            src=Path(d)/'motion.csv'
            def write():
                with src.open('w') as f:
                    w=csv.DictWriter(f,rows[0].keys());w.writeheader();w.writerows(rows)
            write()
            for allow in (False,True):
                out=Path(d)/f'{allow}.csv'
                info=m.run(rec,src,out,0,allow)
                self.assertEqual(info['rows'],20)
                self.assertEqual(info['imu_ok'] if allow else info['imu_sensor_quality_or_gap'],2)
                with out.open() as f:z=list(csv.DictReader(f))
                self.assertEqual(int(z[0]['utc_epoch_ns']),start);self.assertEqual(z[0]['anchor_model'],'multi_primary_GECR')
                self.assertEqual(z[0]['motion_status'],'imu_aided' if allow else 'gnss_local_fallback')
                np.testing.assert_allclose([float(r['speed_mps']) for r in z],1.,atol=1e-6)
            rows[1]['monotonic_ns']=0;write()
            with self.assertRaisesRegex(ValueError,'does not match'):
                m.load_motion(rec,src)

    def test_no_bridge(self):
        a=dict(id=1,mono=0,utc=10*NS,clock=1,piece='1',ll=np.array([0.,0.]),edge=None)
        b=dict(id=2,mono=NS,utc=11*NS,clock=1,piece='1',ll=np.array([0.,0.]),edge=np.zeros(2),edge_sigma=.1)
        self.assertTrue(m.connected(a,b))
        for change in (dict(clock=2),dict(id=4),dict(piece='2'),dict(ll=None),dict(edge=None),dict(mono=NS*3)):
            self.assertFalse(m.connected(a,dict(b,**change)))

if __name__=='__main__':unittest.main()
