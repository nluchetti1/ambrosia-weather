import math, unittest
from forecast import bounds,series_id,probability,validate
from signals import adjust

class Tests(unittest.TestCase):
    def test_series(self):
        self.assertEqual(series_id("NY","low"),"KXLOWTNYC")
        self.assertEqual(series_id("DAL","high"),"KXHIGHTDAL")
    def test_ranges(self):
        ms=[dict(strike_type='less',cap_strike=46),dict(strike_type='between',floor_strike=46,cap_strike=47),dict(strike_type='greater',floor_strike=47)]
        for m in ms:m.update(rules_primary='Maximum temperature CLINYC Fahrenheit Weather Company')
        validate(ms,'KNYC')
        self.assertEqual(bounds(ms[1]),(46,47))
        with self.assertRaises(ValueError):validate(ms,'KPHL')
        with self.assertRaises(ValueError):validate(ms[:1]+ms[2:],'KNYC')
        for k in ['low','high']:
            w=dict(peaks=dict(GFS=47),sigma=1.2,**{k:47})
            self.assertAlmostEqual(sum(probability(w,*bounds(m)) for m in ms),1)
            self.assertAlmostEqual(probability(w,46,47),probability(w,46,math.inf)-probability(w,48,math.inf))
    def test_signal(self):
        self.assertEqual(adjust({},10,"high",6),0)
        self.assertEqual(adjust(dict(trend=30),10,"high",6),1.5)

class RainTests(unittest.TestCase):
    def test_midnight(self):
        import rain
        from datetime import datetime,timedelta
        from zoneinfo import ZoneInfo
        h={'time':[(datetime(2026,12,27,5)+timedelta(hours=i)).isoformat() for i in range(25)]}
        for k in range(10):h['precipitation'+str(k)]=[5]+[0]*23+[.3 if k<4 else 0]
        self.assertEqual(rain.totals(h,ZoneInfo('America/New_York'))['2026-12-27'][:2],[4,10])

class QuickTest(unittest.TestCase):
    def test_signed_tenths(self):
        from signals import metar_temperature
        self.assertEqual(metar_temperature('KMDW 272005Z AUTO RMK T00701010 MADISHF','MDW'),(44.6,30.2))
        self.assertEqual(metar_temperature('KMDW 272005Z AUTO RMK T1002 MADISHF','MDW'),(31.64,None))
        self.assertEqual(metar_temperature('KMDW 272005Z AUTO RMK T00700010','ORD'),(None,None))

class Observed(unittest.TestCase):
    def test_extremes(self):
        from datetime import datetime,timedelta,timezone
        from signals import six_hour
        d=datetime(2026,12,27,tzinfo=timezone.utc)
        env={}
        p={'rawMessage':'KABC RMK AO2 10155 21020'}
        six_hour(p,d+timedelta(hours=5),d,d+timedelta(hours=8),env)
        self.assertFalse(env)
        six_hour(p,d+timedelta(hours=7),d,d+timedelta(hours=8),env)
        self.assertEqual(env,dict(six_high=59.9,six_low=28.4))
    def test_conditioned(self):
        for kind,sign in [('high',1),('low',-1)]:
            w=dict(kind=kind,weights={'A':1},groups={'A':[75]},baseline=[],
                   constraint=dict(observed=75,paths={'A':[75-sign*10]},err=.55,sd=2))
            def binprob(a,b):return probability(w,a,b)[0]
            self.assertGreater(binprob(74,76),.98)
            w['constraint']['paths']['A']=[75+sign*9]
            self.assertLess(binprob(74,76),.01)
            self.assertAlmostEqual(binprob(-math.inf,73)+binprob(74,76)+binprob(77,math.inf),1)
