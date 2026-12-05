import unittest
from unittest.mock import patch

import foresight


class ForecastCalibrationTests(unittest.TestCase):
    def test_fit_and_calibration_exclude_every_test_partition(self):
        with patch.object(foresight, "_make_examples", wraps=foresight._make_examples) as build:
            fitted = foresight._train()
        fitting_calls = [call.args for call in build.call_args_list]
        self.assertEqual(
            [families for families, _seeds, _count in fitting_calls],
            [
                foresight.TRAIN_FAMILIES,
                foresight.VALIDATION_FAMILIES,
                tuple(foresight.CALIBRATION_PROFILES),
            ],
        )
        test_families = set(foresight.TEST_FAMILIES) | set(foresight.INDEPENDENT_TEST_PROFILES)
        test_seeds = set(foresight.TEST_SEEDS) | set(foresight.INDEPENDENT_TEST_SEEDS)
        for families, seeds, _count in fitting_calls:
            self.assertTrue(test_families.isdisjoint(families))
            self.assertTrue(test_seeds.isdisjoint(seeds))
        self.assertEqual(fitted["calibration"]["trajectories"], 240)

    def test_batched_forecasts_match_single_and_bound_service_health(self):
        scenarios = [
            foresight._stress_scenario(seed, "load_variation", index)
            for index, seed in enumerate(foresight.CALIBRATION_SEEDS[:2])
        ]
        expected = [foresight.predict(scenario) for scenario in scenarios]
        model = foresight.engine()["model"]
        with patch.object(model, "predict", wraps=model.predict) as forest_predict:
            actual = foresight.predict_many(scenarios)
        forest_predict.assert_called_once()
        self.assertEqual(actual, expected)
        for forecast in actual:
            self.assertTrue(forecast["uncertainty"]["residual_risk_advisory_only"])
            for horizon in forecast["horizons"].values():
                for service in horizon["services"].values():
                    self.assertGreaterEqual(service["lower_90"], 0)
                    self.assertLessEqual(service["upper_90"], 1)
                    self.assertLessEqual(service["lower_90"], service["predicted"])
                    self.assertLessEqual(service["predicted"], service["upper_90"])


if __name__ == "__main__":
    unittest.main()
