from unittest import TestCase

from agent.energyplus.catalog import ModelError, read_json
from agent.research.glazing_design import CATALOG, representative_products


class GlazingDesignTest(TestCase):
    def test_product_tuples_stay_intact_and_control_is_separate(self):
        products = read_json(CATALOG)["products"]
        control = dict(shgc=0.5, u_factor=4.4, visible_transmittance=0.6)
        rows = products + [dict(control, id="original"), dict(products[0], id="alias")]
        selected = representative_products(control, rows, 10, 0.50)
        self.assertEqual({r["id"] for r in selected}, {"lowe-clear", "lowe-gray", "clear"})
        self.assertTrue(all(r in products for r in selected))
        self.assertEqual(representative_products(control, products, 2, 0.50), selected[:2])
        with self.assertRaises(ModelError):
            representative_products(control, products, 1, 0.90)
        with self.assertRaises(ModelError):
            representative_products(control, [dict(products[0], shgc=float("nan"))], 1, 0.50)
