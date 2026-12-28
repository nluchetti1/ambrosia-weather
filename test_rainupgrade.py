import unittest, numpy as np
from datetime import datetime,timezone,timedelta
from zoneinfo import ZoneInfo
from rainblend import windows,totals,fit,guidance
from rainfeeds import track

class RainUpgrade(unittest.TestCase):
    def test_dst(self):
        for d,h in [('2026-03-08',23),('2026-11-01',25)]:
            a,b,_=windows(d,ZoneInfo('America/New_York'),datetime.now(timezone.utc))
            self.assertEqual((b-a).total_seconds(),3600*h)
    def test_partial(self):
        t=datetime(2026,12,27,23,30,tzinfo=timezone.utc)
        end=t+timedelta(minutes=30)
        total=totals({'time':['2026-12-28T00:00']},t,end)
        self.assertEqual(total([1]),.5)
        self.assertIsNone(total([None]))
        self.assertIsNone(total([]))
    def test_motion(self):
        a=np.zeros((101,101))
        a[45:56,39:42]=2
        self.assertEqual(track(a,np.roll(a,5,axis=1),35,10)['eta'],8)
        self.assertNotIn('eta',track(a,a,35,30))
    def test_skill(self):
        now=datetime.now(timezone.utc)
        rows={i:dict(group='KNYC_next',prob={'EPS':.2,'GEFS':.9,'HRRR':.8},wet={'HRRR':1},y=1) for i in range(10)}
        e=dict(station='KNYC',lead=1,mm={'HRRR':1},models={'EPS':[0,44,0],'GEFS':[1,31,0]})
        fit(e,rows,now,timezone.utc)
        w=e['blend']['weights']
        self.assertGreater(w['GEFS'],w['EPS'])
        self.assertGreater(w['HRRR'],0)
        self.assertAlmostEqual(sum(w.values()),1)
        e['lead']=0
        fit(e,rows,now,timezone.utc)
        self.assertEqual(e['blend']['days'],0)
        self.assertAlmostEqual(e['blend']['p'],1/62)
