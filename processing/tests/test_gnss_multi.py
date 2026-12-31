import math
from collections import defaultdict
import unittest
from dataclasses import replace
from types import SimpleNamespace
import numpy as np
import gnss_multi as m
import gnss_differential as g
from srl_process import NS

class MultiTests(unittest.TestCase):
    def test_native_time_systems_rollover_and_flags(self):
        # Near GPST week/day boundary, transmit time can be in previous period.
        rx=2451*g.WEEK_NS+40_000_000;flight=70_000_000
        e={'bias_nanos':'0','leap_second':'18'}
        for const,sys,freq,state,delta,period in [('1','G',m.F1,16385,0,g.WEEK_NS),
            ('6','E',m.F1,19456,0,g.WEEK_NS),('6','E',m.F5,81925,0,g.WEEK_NS),
            ('5','C',m.F2I,16385,-14*NS,g.WEEK_NS),('3','R',1602e6,32769,(10800-18)*NS,86400*NS)]:
            row=dict(constellation=const,carrier_frequency_hz=str(freq),state=str(state),
                received_sv_time_nanos='',received_sv_time_ns=str((rx+delta-flight)%period),
                received_sv_time_uncertainty_ns='5',time_offset_ns='0',cn0_dbhz='45',
                multipath='0',svid='12')
            s,why=m.phone_signal(e,row,rx)
            self.assertIsNone(why);self.assertEqual(s.sat,sys+'12')
            self.assertAlmostEqual(s.p,flight/NS*g.C,places=5)
            self.assertAlmostEqual(s.tx,(rx-flight)/NS,places=6)
            bad,why=m.phone_signal(e,dict(row,state=str(state|16)),rx)
            self.assertIsNone(bad);self.assertEqual(why,'unresolved_code_time')
            bad,why=m.phone_signal(e,dict(row,code_type='X'),rx)
            self.assertIsNone(bad);self.assertEqual(why,'unsupported_tracking_code')
        self.assertIsNone(m.signal_type('5',m.F1))  # B1C not B1I

    def test_kepler_native_toe_and_clock(self):
        t=2451*g.WEEK+1000.
        e=m.Kepler('E01',t,t,1000,1,1e-4,2e-12,0,0,0,0,0,0,0,math.sqrt(29600000),
                   0,1.,0,.95,0,.2,-5e-9,0,1e-9,258)
        pos,clock=e.state(t)
        lam=1-7.2921151467e-5*1000
        x=29600000*math.cos(.2);y=29600000*math.sin(.2)
        np.testing.assert_allclose(pos,[x*math.cos(lam)-y*math.cos(.95)*math.sin(lam),
                                        x*math.sin(lam)+y*math.cos(.95)*math.cos(lam),y*math.sin(.95)],atol=1e-7)
        self.assertAlmostEqual(clock,1e-4)
        b=replace(e,sat='C11',toc=t+14,toe=t+14,source=0)
        np.testing.assert_allclose(b.state(t+14)[0],pos,atol=.2)

    def test_navigation_parser_galileo_and_beidou_time(self):
        nav=m.Navigation.__new__(m.Navigation);nav.by_sat=defaultdict(list);nav.leap=18
        # A RINEX GAL week is GPS-aligned; BDS week is relative to BDT origin.
        def block(sat,week,toe,source,sqrt_a,bgd,bgd2):
            def fields(v):return ''.join(' '*19 if x is None else f'{x:19.12E}'.replace('E','D') for x in v)
            return [sat+' 2026 12 30  22 00 00'.replace('  22',' 22')+fields([1e-4,0.,0.]),
                    *['    '+fields(v) for v in [[1,0,0,0],[0,.01,0,sqrt_a],[toe,0,1,0],[.95,0,.2,-5e-9],
                        [0,source,week,None],[1,0,bgd,bgd2],[toe,None,None,None]]]]
        toc=g.gps_seconds([2026,12,30,22,0,0])
        week=int(toc//g.WEEK);toe=toc%g.WEEK
        nav.add(block('E01',week,toe,258,5440,2e-9,3e-9))
        nav.add(block('E01',week,toe,517,5440,4e-9,5e-9))
        nav.add(block('C12',week-1356,toe,None,5280,6e-9,7e-9))
        self.assertEqual(len(nav.by_sat['E01']),2)
        self.assertAlmostEqual(nav.by_sat['C12'][0].toc,toc+14)
        self.assertAlmostEqual(nav.by_sat['C12'][0].toe,toc+14)
        signal=m.Signal('E01','C5Q',m.F5,2e7,2.,toc,toc-.07,False)
        self.assertEqual(nav.select(signal).source,258)
        nav.by_sat['E01']=[e for e in nav.by_sat['E01'] if e.source==517]
        self.assertIsNone(nav.select(signal))
        self.assertEqual(nav.select(replace(signal,sig='C1C',freq=m.F1)).bgd,5e-9)
        nav.add(block('C01',week-1356,toe,None,6493,6e-9,7e-9))
        self.assertNotIn('C01',nav.by_sat)  # GEO/IGSO excluded

    def test_glonass_orbit_and_channel(self):
        e=m.Glo('R01',10000.,1e-4,1e-12,-4,(25e6,1e6,2e6,100.,3000.,1000.),(0.,0.,0.))
        p,c=e.state(e.toc)
        np.testing.assert_allclose(p,e.initial[:3],atol=1e-8);self.assertEqual(c,e.af0)
        # Interpolated midpoint vs independent shorter RK4 integration.
        y=np.array(e.initial);h=1.
        for _ in range(15):
            a=m.glo_derivative(y,np.zeros(3));b=m.glo_derivative(y+h*a/2,np.zeros(3))
            f=m.glo_derivative(y+h*b/2,np.zeros(3));d=m.glo_derivative(y+h*f,np.zeros(3))
            y+=h*(a+2*b+2*f+d)/6
        np.testing.assert_allclose(e.state(e.toc+15)[0],y[:3],atol=.01)
        nav=m.Navigation.__new__(m.Navigation);nav.by_sat={'R01':[e]}
        s=m.Signal('R01','C1C',1602e6-4*562500,2e7,2,10010,10009.93,False)
        self.assertIsNotNone(nav.select(s));self.assertIsNone(nav.select(replace(s,freq=1602e6)))
        self.assertIsNone(nav.select(replace(s,tx=10901)))

    def test_dual_no_double_count_and_gps_l5_requires_ref(self):
        obs={}
        for sys in 'GE':
            for j in (1,2,3):
                sat=f'{sys}{j:02d}';key=(sat,1)
                for sig,f,p in [('C1C',m.F1,20e6+4),('C5Q',m.F5,20e6+4*(m.F1/m.F5)**2)]:
                    obs[sat,sig]=m.Obs(sat,sys+sig[1],p,2.,10.,np.array([2e7,0.,0.]),key,f,False)
        single=m.select_observations(obs)
        self.assertEqual(len(single),6);self.assertTrue(all(o.freq==m.F1 for o in single))
        standalone=m.select_observations(obs,True)
        self.assertEqual(sum(o.freq==0 for o in standalone),3)
        corr={k:(0.,o.key) for k,o in obs.items()}
        dual=m.select_observations(obs,True,corr)
        self.assertEqual(len(dual),6)
        for o in dual:self.assertAlmostEqual(o.p,20e6,places=6)
        # Require same ephemeris and bracket correction for each signal.
        for sat in ['G02','G03']:corr[sat,'C5Q']=(0.,('wrong',))
        out=m.select_observations(obs,True,corr)
        self.assertFalse(any(o.group=='GIF' for o in out))

    def test_independent_constellation_clocks_and_position(self):
        nav=SimpleNamespace(alpha=None,beta=None);x=g.ecef(53.,-6.,40);enu=g.enu_matrix(x)
        obs=[]
        for j,(az,el) in enumerate([(0,40),(60,35),(120,70),(180,32),(240,55),(300,25),
                                     (20,65),(80,25),(140,45),(200,75),(260,35),(320,45)]):
            a,b=np.radians([az,el]);line=enu.T@np.array([math.cos(b)*math.sin(a),math.cos(b)*math.cos(a),math.sin(b)])
            pos=x+line*22e6;rho,_,e,z=g.geometry(pos,x)
            sys='G' if j<6 else 'E';bias=100 if sys=='G' else -170
            p=rho+m.atmosphere(nav,x,1e9,e,z,m.F1)+bias
            obs.append(m.Obs(f'{sys}{j+1:02d}',sys+'1',p,2.,1e9,pos,('key',j),m.F1,False))
        s,why=m.solve(obs,nav,x+np.array([25.,-40.,15.]),math.radians(10))
        self.assertIsNone(why);np.testing.assert_allclose(s['x'],x,atol=.005)
        self.assertEqual(s['groups'],['E1','G1'])
        self.assertEqual(s['n'],12)
        s,why=m.solve(obs[:4],nav,x,math.radians(10))
        self.assertIsNone(s);self.assertEqual(why,'insufficient_independent_observations')

    def test_reference_interpolation_requires_matching_keys_and_no_break(self):
        ref=m.Reference.__new__(m.Reference);ref.times=[10.,15.];ref.breaks=[]
        ref.residuals=lambda t,el:{('G01','C1C'):(t,('a',)),('E01','C1C'):(t,(t,))}
        c,span=ref.corrections(12.,.1)
        self.assertEqual(span,5.)
        self.assertEqual(c,{('G01','C1C'):(12.,('a',))})
        self.assertEqual(ref.corrections(9.,.1),({},None))
        ref.breaks=[11.];self.assertEqual(ref.corrections(12.,.1),({},None))

if __name__=='__main__':unittest.main()
