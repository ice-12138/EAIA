import unittest

from equipment_rules import GameRules


class GameRulesAttackSpeedTests(unittest.TestCase):
    def test_white_panel_baseline_keeps_base_interval(self):
        rules = GameRules()
        self.assertAlmostEqual(
            rules.attack_interval(2.6, 100.0, base_attack_speed=100.0),
            2.6,
            places=9,
        )

    def test_only_delta_from_white_panel_changes_interval(self):
        rules = GameRules()
        self.assertAlmostEqual(
            rules.attack_interval(2.6, 140.0, base_attack_speed=100.0),
            2.6 / 1.1,
            places=9,
        )

    def test_legacy_bonus_point_call_remains_compatible(self):
        rules = GameRules()
        self.assertAlmostEqual(
            rules.attack_interval(2.6, 40.0),
            2.6 / 1.1,
            places=9,
        )

    def test_published_breakpoint_applies_at_total_speed(self):
        rules = GameRules()
        before = rules.attack_interval(2.6, 285.0, base_attack_speed=100.0)
        at_node = rules.attack_interval(2.6, 286.0, base_attack_speed=100.0)
        self.assertGreater(before, 1.6)
        self.assertAlmostEqual(at_node, 1.6, places=9)
        self.assertAlmostEqual(
            rules.attack_interval(2.6, 330.0, base_attack_speed=100.0), 1.5, places=9
        )
        self.assertAlmostEqual(
            rules.attack_interval(2.6, 555.0, base_attack_speed=100.0), 1.2, places=9
        )

    def test_hero_specific_breakpoint_table_overrides_base_interval_default(self):
        rules = GameRules()
        thresholds = [(404.0, 1.9857), (528.0, 1.7722)]
        self.assertAlmostEqual(
            rules.attack_interval(
                3.5, 404.0, base_attack_speed=100.0, thresholds=thresholds
            ),
            1.9857,
            places=9,
        )
        self.assertAlmostEqual(
            rules.attack_interval(
                3.5, 528.0, base_attack_speed=100.0, thresholds=thresholds
            ),
            1.7722,
            places=9,
        )


if __name__ == "__main__":
    unittest.main()
