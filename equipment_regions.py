"""Red-box annotation mapping for fine-grained equipment OCR."""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

from PIL import Image, ImageOps

from equipment_workflow import DEFAULT_DETAIL_REGION, OcrEngine, OcrResult


FIELD_NAMES = (
    "专属标识",
    "强化等级",
    "装备品质",
    "装备部位",
    "主词条与数值",
    "套装名称",
    "副词条1与数值",
    "副词条2与数值",
    "副词条3与数值",
    "副词条4与数值",
)
SHARED_FIELDS = {"强化等级", "装备品质", "装备部位"}
SUB_FIELDS = tuple(f"副词条{index}与数值" for index in range(1, 5))
KNOWN_MUTATION_EFFECT_NAMES = (
    "苦中作乐",
    "强韧",
    "狂热",
    "嚣张",
    "刚毅",
    "非凡之力",
    "霸者的觉醒",
)


@dataclass(frozen=True)
class FineRegion:
    name: str
    left: int
    top: int
    right: int
    bottom: int

    def crop(self, image: Image.Image) -> Image.Image:
        return image.crop((self.left, self.top, self.right + 1, self.bottom + 1))

    def ocr_crop(self, image: Image.Image) -> Image.Image:
        crop = self.crop(image)
        if self.name in {"装备品质", "词条数值"}:
            return ImageOps.autocontrast(crop.convert("L")).convert("RGB")
        return crop


MUTATION_EFFECT_REGION = FineRegion("异化词条效果", 1980, 520, 2700, 1145)


def find_red_bbox(image: Image.Image) -> tuple[int, int, int, int]:
    """Find the solid red annotation rectangle in a marked image."""
    pixels = image.convert("RGB").load()
    xs: list[int] = []
    ys: list[int] = []
    for y in range(image.height):
        for x in range(image.width):
            red, green, blue = pixels[x, y]
            if red > 230 and green < 40 and blue < 40:
                xs.append(x)
                ys.append(y)
    if not xs:
        raise ValueError("No red annotation rectangle found")
    return min(xs), min(ys), max(xs), max(ys)


def load_fine_regions(annotation_root: Path, detail_region=DEFAULT_DETAIL_REGION) -> dict[str, dict[str, FineRegion]]:
    """Load exclusive/general red boxes and map them into full-screen coordinates."""
    result: dict[str, dict[str, FineRegion]] = {"exclusive": {}, "general": {}}
    for profile in result:
        folder = annotation_root / profile
        for image_path in sorted(folder.glob("*.png")):
            field_name = image_path.stem
            if field_name not in FIELD_NAMES:
                continue
            image = Image.open(image_path)
            left, top, right, bottom = find_red_bbox(image)
            scale_x = image.width / (detail_region.right - detail_region.left + 1)
            scale_y = image.height / (detail_region.bottom - detail_region.top + 1)
            result[profile][field_name] = FineRegion(
                field_name,
                detail_region.left + round(left / scale_x),
                detail_region.top + round(top / scale_y),
                detail_region.left + round((right + 1) / scale_x) - 1,
                detail_region.top + round((bottom + 1) / scale_y) - 1,
            )
    missing = {
        "exclusive": set(FIELD_NAMES) - set(result["exclusive"]),
        "general": (set(FIELD_NAMES) - {"专属标识"} - SHARED_FIELDS) - set(result["general"]),
    }
    if missing["exclusive"] or missing["general"]:
        raise ValueError(f"Missing fine OCR regions: {missing}")
    for profile in result:
        for field in SHARED_FIELDS:
            if field not in result[profile]:
                result[profile][field] = result["exclusive"][field]
    return result


def extract_numeric_value(text: str) -> float | None:
    if "解锁" in text:
        return -1
    matches = re.findall(r"[+-]?\d+(?:\.\d+)?", text.replace(",", ""))
    if not matches:
        return None
    # The first numeric component is the item's base stat. Compound OCR such
    # as "攻击加成66%+5%" contains a trailing conditional bonus that must not
    # replace the base value used for matching and optimization.
    value = float(matches[0])
    return int(value) if value.is_integer() else value


def _effect_name_clean_text(value: object) -> str:
    text = re.sub(r"[\s\u3000]+", "", str(value or ""))
    return re.sub(r"[^\u3400-\u4dbf\u4e00-\u9fffA-Za-z0-9·]", "", text)


def extract_team_exclusive_name(probe_text: object) -> str | None:
    """Extract the name before the 专属 badge from the top detail panel."""
    for line in re.split(r"[\r\n]+", str(probe_text or "")):
        if "专属" in line:
            before, after = line.split("专属", 1)
            candidates = (before, after)
        else:
            candidates = (line,)
        for candidate in candidates:
            cleaned = _effect_name_clean_text(candidate)
            if cleaned and not cleaned.isdigit():
                return cleaned
    return None


def align_exclusive_item_title(title: object, team_name: object) -> str:
    """Repair a one-glyph OCR loss in an exclusive title using the known team name."""
    raw = str(title or "").strip()
    team = _effect_name_clean_text(team_name)
    if not raw or not team or "·" not in raw or "的" not in raw:
        return raw
    prefix, body = raw.split("·", 1)
    middle, suffix = body.split("的", 1)
    if SequenceMatcher(None, middle, team).ratio() < 0.8:
        return raw
    return f"{prefix}·{team}的{suffix}"


def extract_mutation_effect_name(
    text: object,
    *,
    set_name: object = "",
    equipment_name: object = "",
    quality_name: object = "",
) -> str | None:
    """Extract a fixed mutation-effect name from scrolled detail-panel OCR."""
    lines = []
    for raw in re.split(r"[\r\n]+", str(text or "")):
        compact = re.sub(r"[\s\u3000]+", "", raw).strip("，。；：、·|_-~～")
        if compact:
            lines.append(compact)
    if not lines:
        return None

    joined = "".join(lines)
    for known in KNOWN_MUTATION_EFFECT_NAMES:
        if known in joined:
            return known

    best_name = None
    best_score = 0.0
    for line in lines:
        cleaned = _effect_name_clean_text(line)
        if not cleaned or len(cleaned) > 12 or not re.fullmatch(r"[\u3400-\u4dbf\u4e00-\u9fff·]+", cleaned):
            continue
        for known in KNOWN_MUTATION_EFFECT_NAMES:
            score = SequenceMatcher(None, cleaned, known).ratio()
            if score > best_score:
                best_score = score
                best_name = known
    if best_name is not None and best_score >= 0.75:
        return best_name

    excluded = {
        _effect_name_clean_text(value)
        for value in (set_name, equipment_name, quality_name)
        if _effect_name_clean_text(value)
    }
    excluded.update({value.removesuffix("套装") for value in tuple(excluded)})
    excluded.update({"专属", "宝石强化", "卸下", "强化等级", "装备品质", "装备部位"})
    blocked_terms = (
        "套装",
        "装备",
        "专属",
        "强化",
        "宝石",
        "卸下",
        "攻击",
        "生命",
        "防御",
        "暴击",
        "速度",
        "怒气",
        "治疗",
        "伤害",
        "属性",
        "效果",
        "技能",
    )

    for index, candidate in enumerate(lines[:-1]):
        cleaned = _effect_name_clean_text(candidate)
        if not 2 <= len(cleaned) <= 10:
            continue
        if cleaned in excluded or not re.fullmatch(r"[\u3400-\u4dbf\u4e00-\u9fff·]+", cleaned):
            continue
        if any(term in cleaned for term in blocked_terms) or re.search(r"\d", candidate):
            continue
        following = lines[index + 1]
        if len(following) >= 5 and re.search(r"[\u3400-\u4dbf\u4e00-\u9fff]", following):
            return cleaned
    return None


class FineEquipmentRecognizer:
    def __init__(self, ocr: OcrEngine, regions: dict[str, dict[str, FineRegion]], output_dir: Path, *, save_debug_crops: bool = True):
        self.ocr = ocr
        self.regions = regions
        self.output_dir = output_dir
        self.save_debug_crops = save_debug_crops

    def _recognize_field(self, image: Image.Image, region: FineRegion, stem: str) -> OcrResult:
        return self._recognize_fields(image, [region], stem)[0]

    def _recognize_fields(
        self, image: Image.Image, regions: list[FineRegion], stem: str
    ) -> list[OcrResult]:
        recognize_images = getattr(self.ocr, "recognize_images", None)
        if not self.save_debug_crops and callable(recognize_images):
            return recognize_images([region.ocr_crop(image) for region in regions])
        self.output_dir.mkdir(parents=True, exist_ok=True)
        paths = []
        for region in regions:
            path = self.output_dir / f"{stem}_{region.name}.png"
            region.ocr_crop(image).save(path)
            paths.append(path)
        recognize_many = getattr(self.ocr, "recognize_many", None)
        if callable(recognize_many):
            return recognize_many(paths)
        return [self.ocr.recognize(path) for path in paths]

    def recognize(self, screenshot: Path, item_id: str) -> dict:
        with Image.open(screenshot) as source:
            image = source.convert("RGB")
        probe = self._recognize_exclusive_probe(image, f"{item_id}_probe")
        is_exclusive = "专属" in probe.text
        profile = "exclusive" if is_exclusive else "general"
        selected = self.regions[profile]

        field_regions = [
            selected["强化等级"], selected["装备品质"], selected["装备部位"], selected["主词条与数值"],
            selected["套装名称"], *[selected[field_name] for field_name in SUB_FIELDS],
        ]
        field_results = self._recognize_fields(image, field_regions, item_id)
        field_values = {
            region.name: ocr_result
            for region, ocr_result in zip(field_regions, field_results)
        }
        team_exclusive_name = extract_team_exclusive_name(probe.text) if is_exclusive else None
        if team_exclusive_name:
            slot_result = field_values["装备部位"]
            aligned_title = align_exclusive_item_title(slot_result.text, team_exclusive_name)
            if aligned_title != slot_result.text:
                field_values["装备部位"] = OcrResult(aligned_title, slot_result.confidence)
        set_name = field_values["套装名称"]
        if is_exclusive and not self._is_set_heading(set_name.text):
            # A scrolled panel can show effect text in the heading's region.
            field_values["套装名称"] = OcrResult("")
        for name in ("主词条与数值", *SUB_FIELDS):
            recognized = field_values[name]
            if not recognized.text.strip() or extract_numeric_value(recognized.text) is not None:
                continue
            region = selected[name]
            value_region = FineRegion("词条数值", region.right - 118, region.top, region.right + 8, region.bottom + 4)
            number = self._recognize_field(image, value_region, f"{item_id}_{name}")
            if re.fullmatch(r"\s*\+?\s*\d+(?:,\d{3})*(?:\.\d+)?[％%]?(?:\s*解锁)?\s*", number.text):
                field_values[name] = OcrResult(f"{recognized.text}\n{number.text}", recognized.confidence)
        result = {
            "item_id": item_id,
            "profile": profile,
            "is_exclusive": is_exclusive,
            "exclusive_probe_text": probe.text,
            "team_exclusive_name": team_exclusive_name,
            "mutation_effect_name": None,
            "enhancement_level": self._field_value_from_result(
                selected["强化等级"], field_values["强化等级"]
            ),
            "quality": self._field_value_from_result(selected["装备品质"], field_values["装备品质"]),
            "slot": self._field_value_from_result(selected["装备部位"], field_values["装备部位"]),
            "primary": self._field_value_from_result(selected["主词条与数值"], field_values["主词条与数值"]),
            "set_name": self._field_value_from_result(selected["套装名称"], field_values["套装名称"]),
            "sub_attributes": [],
            "fully_unlocked": True,
        }
        for index, field_name in enumerate(SUB_FIELDS, 1):
            field = self._field_value_from_result(selected[field_name], field_values[field_name])
            if field["raw_text"].strip() == "":
                field["value"] = None
            if field["value"] == -1:
                field["locked"] = True
                result["fully_unlocked"] = False
            field["index"] = index
            result["sub_attributes"].append(field)
        return result

    def _recognize_exclusive_probe(self, image: Image.Image, stem: str) -> OcrResult:
        return self._recognize_field(image, self.regions["exclusive"]["专属标识"], stem)

    @staticmethod
    def _is_set_heading(text: str) -> bool:
        return any(re.fullmatch(r"[\u3400-\u9fff·\s]+套装", line.strip()) for line in text.splitlines())

    def recover_set_name(self, screenshot: Path, record: dict) -> None:
        """Read a second view of the same item without replacing its stat fields."""
        region = self.regions[record["profile"]]["套装名称"]
        with Image.open(screenshot) as source:
            image = source.convert("RGB")
        result = self._recognize_field(image, region, f"{record['item_id']}_top")
        if self._is_set_heading(result.text):
            record["set_name"] = self._field_value_from_result(region, result)

    def _effect_ocr(self) -> OcrEngine | None:
        return self.ocr

    def recover_mutation_effect_name(self, screenshot: Path, record: dict) -> None:
        """Read the scrolled detail panel and keep only the fixed effect name."""
        quality = record.get("quality")
        quality_text = quality.get("raw_text", "") if isinstance(quality, dict) else str(quality or "")
        if "异化" not in quality_text:
            record["mutation_effect_name"] = None
            return
        effect_ocr = self._effect_ocr()
        if effect_ocr is None:
            return
        with Image.open(screenshot) as source:
            image = source.convert("RGB")
        region = MUTATION_EFFECT_REGION
        crop = image.crop((region.left, region.top, region.right + 1, region.bottom + 1))
        self.output_dir.mkdir(parents=True, exist_ok=True)
        path = self.output_dir / f"{record.get('item_id', 'item')}_mutation_effect.png"
        crop.save(path)
        result = effect_ocr.recognize(path)

        def raw_text(field: object) -> str:
            return field.get("raw_text", "") if isinstance(field, dict) else str(field or "")

        record["mutation_effect_name"] = extract_mutation_effect_name(
            result.text,
            set_name=raw_text(record.get("set_name")),
            equipment_name=raw_text(record.get("slot")),
            quality_name=quality_text,
        )

    def _field_value(self, image: Image.Image, region: FineRegion, item_id: str) -> dict:
        ocr_result = self._recognize_field(image, region, item_id)
        return self._field_value_from_result(region, ocr_result)

    @staticmethod
    def _field_value_from_result(region: FineRegion, ocr_result: OcrResult) -> dict:
        return {
            "region": region.name,
            "raw_text": ocr_result.text,
            "confidence": ocr_result.confidence,
            "value": extract_numeric_value(ocr_result.text),
            "locked": "解锁" in ocr_result.text,
        }
