import unittest
from datetime import datetime
from zoneinfo import ZoneInfo
from PIL import Image
from intraday_reports import create_opening_report_image, create_closing_report_image, _is_opening, _performance, _price

NY=ZoneInfo("America/New_York")
class PortraitReportTests(unittest.TestCase):
    def setUp(self):
        self.rows=[
            {"symbol":"AAPL","signal":"STRONG BUY","signal_at":datetime(2026,12,7,9,35,tzinfo=NY),"entry_price":100,"target_price":103,"stop_loss":98,"last_price":102,"status":"ACTIVE"},
            {"symbol":"MSFT","signal":"BUY","signal_at":datetime(2026,12,7,11,5,tzinfo=NY),"entry_price":200,"target_price":206,"stop_loss":196,"last_price":204,"status":"ACTIVE"},
            {"symbol":"TSLA","signal":"BUY","signal_at":datetime(2026,12,7,12,0,tzinfo=NY),"entry_price":300,"target_price":309,"stop_loss":294,"last_price":294,"exit_price":294,"realized_return_pct":-2,"status":"STOP_HIT"}]
    def test_opening_cutoff(self):
        self.assertTrue(_is_opening(self.rows[0])); self.assertFalse(_is_opening(self.rows[1]))
    def test_realized_stop_percent(self):
        self.assertAlmostEqual(_performance(self.rows[2]),-2)
    def test_blocked_recommendation_has_no_performance_value(self):
        blocked={"entry_price":100,"last_price":110,"status":"ACTIVE","risk_approved":False}
        self.assertIsNone(_performance(blocked))
    def test_approved_recommendation_keeps_performance_value(self):
        approved={"entry_price":100,"last_price":110,"status":"ACTIVE","risk_approved":True}
        self.assertAlmostEqual(_performance(approved),10.0)
    def test_currency_format_has_no_escape_character(self):
        self.assertEqual(_price(12.34), "$12.34")
    def test_opening_portrait(self):
        img=Image.open(create_opening_report_image("2026-12-07",self.rows)); self.assertLess(img.width,img.height)
    def test_closing_portrait(self):
        img=Image.open(create_closing_report_image("2026-12-07",self.rows)); self.assertLess(img.width,img.height)
if __name__=="__main__": unittest.main()
