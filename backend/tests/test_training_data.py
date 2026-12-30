import json
from pathlib import Path

from app.agents.extraction import ExtractedInfo


def test_training_examples_match_extraction_schema():
    path = Path(__file__).resolve().parents[2] / "data/training/detail_extraction.jsonl"
    examples = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert len(examples) == 10
    assert len({example["input"] for example in examples}) == 10
    for example in examples:
        assert example["input"].strip()
        assert set(example["output"]).issubset(ExtractedInfo.model_fields)
        ExtractedInfo.model_validate(example["output"])
