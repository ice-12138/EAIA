import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

from equipment_regions import (
    FIELD_NAMES,
    SHARED_FIELDS,
    FineEquipmentRecognizer,
    align_exclusive_item_title,
    extract_mutation_effect_name,
    extract_numeric_value,
    extract_team_exclusive_name,
    find_red_bbox,
    load_fine_regions,
)
from equipment_workflow import OcrResult


class FakeOcr:
    def recognize(self, path):
        return OcrResult("专属" if "probe" in path.name else "攻击 +16")


def write_annotation(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", (200, 300), "black")
    ImageDraw.Draw(image).rectangle((20, 30, 160, 80), fill="red")
    image.save(path)


class EquipmentRegionTests(unittest.TestCase):
    def test_find_red_bbox(self):
        image = Image.new("RGB", (100, 100), "black")
        ImageDraw.Draw(image).rectangle((10, 20, 80, 40), fill="red")
        self.assertEqual(find_red_bbox(image), (10, 20, 80, 40))

    def test_numeric_value_and_unlock_marker(self):
        self.assertEqual(extract_numeric_value("攻击加成 +16%"), 16)
        self.assertEqual(extract_numeric_value("暴击伤害 +16解锁"), -1)
        self.assertIsNone(extract_numeric_value("没有数值"))
        self.assertEqual(extract_numeric_value("攻击加成66%+5%"), 66)
        self.assertEqual(extract_numeric_value("攻击1056+55"), 1056)
        self.assertEqual(extract_numeric_value("攻击加成66%+3.6%"), 66)

    def test_effect_names_from_exclusive_and_scrolled_panels(self):
        self.assertEqual(extract_team_exclusive_name("守望者小队~\n专属"), "守望者小队")
        self.assertEqual(extract_team_exclusive_name("专属\n魔君菲尼亚斯"), "魔君菲尼亚斯")
        self.assertEqual(
            align_exclusive_item_title("上古·守望者队的戒指", "守望者小队"),
            "上古·守望者小队的戒指",
        )
        self.assertEqual(
            align_exclusive_item_title("上古·魔君菲尼亚斯的胸甲", "魔君菲尼亚斯"),
            "上古·魔君菲尼亚斯的胸甲",
        )
        scrolled_text = (
            "异化神话级装备\n异化·烈焰长啸手镯\n暴击伤害+50%，持续20秒\n"
            "苦中作乐\n若自身未处于阵营小队，则基础属性提升5%"
        )
        self.assertEqual(extract_mutation_effect_name(scrolled_text), "苦中作乐")
        self.assertEqual(
            extract_mutation_effect_name("霸者的觉醒\n上阵60秒后，基础属性提升3%"),
            "霸者的觉醒",
        )
        self.assertEqual(
            extract_mutation_effect_name("苦中作东\n若自身未处于阵营小队，则基础属性提升5%"),
            "苦中作乐",
        )
        self.assertEqual(
            extract_mutation_effect_name("风起云涌\n战斗开始时攻击力提升10%"),
            "风起云涌",
        )

    def test_recover_mutation_effect_name_from_scrolled_screenshot(self):
        class EffectPanelOcr:
            def __init__(self):
                self.paths = []

            def recognize(self, path):
                self.paths.append(path)
                return OcrResult("苦中作乐\n若自身未处于阵营小队，则基础属性提升5%", 0.98)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            screenshot = root / "scrolled.png"
            Image.new("RGB", (2720, 1260), "black").save(screenshot)
            ocr = EffectPanelOcr()
            recognizer = FineEquipmentRecognizer(ocr, {}, root / "out")
            record = {
                "item_id": "r1c1",
                "quality": {"raw_text": "异化神话级装备"},
                "slot": {"raw_text": "异化·烈焰长啸手镯"},
                "set_name": {"raw_text": "烈焰长啸套装"},
                "mutation_effect_name": None,
            }
            recognizer.recover_mutation_effect_name(screenshot, record)
            self.assertEqual(record["mutation_effect_name"], "苦中作乐")
            self.assertEqual(len(ocr.paths), 1)
            self.assertTrue(ocr.paths[0].name.endswith("_mutation_effect.png"))

    def test_stat_value_and_set_heading_when_exclusive_panel_is_scrolled(self):
        class ScrolledPanelOcr:
            def recognize(self, path):
                if "probe" in path.name:
                    return OcrResult("噩梦议会\n专属")
                if path.name.endswith("副词条2与数值.png"):
                    return OcrResult("攻击速度")
                if path.name.endswith("词条数值.png"):
                    return OcrResult("66")
                if path.name.endswith("套装名称.png"):
                    return OcrResult("烈焰长啸套装" if "_top_" in path.name else "普攻有5%的概率触发额外伤害")
                return OcrResult("")

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for profile in ("exclusive", "general"):
                for name in FIELD_NAMES:
                    write_annotation(root / profile / f"{name}.png")
            screenshot = root / "screen.png"
            Image.new("RGB", (2720, 1260)).save(screenshot)
            recognizer = FineEquipmentRecognizer(ScrolledPanelOcr(), load_fine_regions(root), root / "out")
            result = recognizer.recognize(screenshot, "item")
            self.assertEqual(result["set_name"]["raw_text"], "")
            self.assertEqual(result["sub_attributes"][1]["value"], 66)
            recognizer.recover_set_name(screenshot, result)
            self.assertEqual(result["set_name"]["raw_text"], "烈焰长啸套装")
            self.assertEqual(result["sub_attributes"][1]["value"], 66)

    def test_load_regions_and_recognize_four_subattribute_slots(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "annotations"
            for field_name in FIELD_NAMES:
                write_annotation(root / "exclusive" / f"{field_name}.png")
            for field_name in set(FIELD_NAMES) - {"专属标识"} - SHARED_FIELDS:
                write_annotation(root / "general" / f"{field_name}.png")

            regions = load_fine_regions(root)
            self.assertIn("专属标识", regions["exclusive"])
            self.assertIn("主词条与数值", regions["general"])

            temp = Path(directory) / "runtime"
            temp.mkdir()
            screenshot = temp / "screen.jpeg"
            Image.new("RGB", (2720, 1260), "black").save(screenshot)
            result = FineEquipmentRecognizer(FakeOcr(), regions, temp / "out").recognize(screenshot, "r1c1")
            self.assertEqual(result["profile"], "exclusive")
            self.assertEqual(result["enhancement_level"]["value"], 16)
            self.assertIn("team_exclusive_name", result)
            self.assertIsNone(result["mutation_effect_name"])
            self.assertEqual(len(result["sub_attributes"]), 4)


if __name__ == "__main__":
    unittest.main()
