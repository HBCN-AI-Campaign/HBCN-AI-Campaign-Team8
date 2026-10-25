"""Two approved models, each declared once, so no check validates the other one."""
import re
import unittest
from pathlib import Path

from app.parsing.config import APPROVED_SEMANTIC_MODEL, APPROVED_VISION_MODEL

BACKEND = Path(__file__).resolve().parents[1]


class ModelAuthorityTests(unittest.TestCase):
    def test_approved_model_is_the_documented_one(self):
        # 视觉与语义是两个不同的常量（用户 2026-10-25 口径）：文本生成/字段语义归一化
        # 用 deepseek-v4.1-flash；图像/多模态核实用 qwen3.8-flash。deepseek 不是多模态，
        # 不得用于图像核实。原先只断言单一常量，等于把这两件事混成一件。
        self.assertEqual(APPROVED_SEMANTIC_MODEL, "deepseek-v4.1-flash")
        self.assertEqual(APPROVED_VISION_MODEL, "qwen3.8-flash")
        self.assertNotEqual(APPROVED_VISION_MODEL, APPROVED_SEMANTIC_MODEL)
        example = (BACKEND / ".env.example").read_text(encoding="utf-8")
        declared = re.search(r"(?m)^PARSER_VISION_MODEL=(\S+)", example)
        self.assertIsNotNone(declared, "PARSER_VISION_MODEL must stay declared in .env.example")
        self.assertEqual(declared.group(1), APPROVED_VISION_MODEL)

    def test_smoke_probe_does_not_pin_its_own_model(self):
        source = (BACKEND / "scripts" / "verify_cached_parser_vision.py").read_text(encoding="utf-8")
        self.assertIn("APPROVED_SEMANTIC_MODEL", source)
        self.assertNotIn('vision_model="deepseek-v4.1-flash"', source)
        self.assertNotIn('vision_model="qwen3.8-flash"', source)

    def test_evaluators_read_the_shared_constant(self):
        for name in ("evaluate_text_only.py", "verify_cached_parser_vision.py"):
            source = (BACKEND / "scripts" / name).read_text(encoding="utf-8")
            self.assertNotIn('= "deepseek-v4.1-flash"', source.replace(
                'APPROVED_SEMANTIC_MODEL = "deepseek-v4.1-flash"', ""), name)


if __name__ == "__main__":
    unittest.main()