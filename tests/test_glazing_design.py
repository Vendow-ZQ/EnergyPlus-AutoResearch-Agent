from unittest import TestCase

from agent.energyplus.catalog import ModelError, read_json
from agent.research.glazing_design import CATALOG, representative_products


class GlazingDesignTest(TestCase):
    def test_typical_uses_a_real_central_combination_without_duplicate_weight(self):
        control = dict(shgc=0.7, u_factor=4.4, visible_transmittance=0.6)
        products = [dict(control, shgc=s, id=str(s)) for s in (0.2, 0.4, 0.6)]
        products += [dict(products[0], id=f"alias-{i}") for i in range(5)]
        self.assertEqual(representative_products(control, products, 1, 0.5, "typical"), [products[1]])
        self.assertEqual(representative_products(control, products, 1, 0.5), [products[0]])
        with self.assertRaises(ModelError):
            representative_products(control, products, 1, 0.5, "unknown")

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

    def test_summer_family_medoids(self):
        from agent.research.glazing_design import SUMMER, family_representatives
        catalog = read_json(SUMMER)
        rows = catalog["products"]
        self.assertEqual({r["manufacturer"] for r in rows}, set(catalog["source"]))
        self.assertEqual(len({r["id"] for r in rows}), len(rows))
        control = dict(shgc=0.5, u_factor=4.4, visible_transmittance=0.6)
        selected = family_representatives(control, rows, 0.45)
        self.assertEqual(len(selected), 4)
        self.assertEqual({r["family"] for r in selected}, {r["family"] for r in rows})
        self.assertTrue(all(r in rows and r["visible_transmittance"] >= .45 for r in selected))
        self.assertEqual(family_representatives(control, rows, .75), [rows[0]])
        with self.assertRaises(ModelError):
            family_representatives(control, rows, .99)

    def test_real_strata_and_empty_intervals(self):
        from agent.research.glazing_design import stratified_products
        from agent.energyplus.glazing import WINTER
        import json
        products = json.loads(WINTER.read_text())
        selected, coverage = stratified_products(products, 6)
        self.assertEqual(selected, stratified_products(products[::-1], 6)[0])
        self.assertEqual([p["shgc"] for p in selected], [.25,.32,.39,.49,.58,.70])
        self.assertEqual(coverage["u_factor"]["available"], 3)
        self.assertEqual(coverage["visible_transmittance"]["occupied"], 5)
        self.assertTrue(all(p in products for p in selected))
        with self.assertRaisesRegex(ModelError, "Empty SHGC"):
            stratified_products(products, 12)
