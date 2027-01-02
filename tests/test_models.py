"""The code around the three ranking models, run on a tiny model made here.

What the real files answer is checked by `make smoke`, which has them.
"""

import json

import pytest

from dss import config, models

WORDS = ["[PAD]", "[UNK]", "[CLS]", "[SEP]", "raft", "elects", "a", "leader"]


@pytest.fixture
def tiny(tmp_path, monkeypatch):
    """Answers with the sum of the token ids, so order, padding and cutting all show in the number."""
    from onnx import TensorProto as T
    from onnx import helper as h
    from onnx import save

    one = [{"SpecialToken": {"id": "[CLS]", "type_id": 0}}, {"Sequence": {"id": "A", "type_id": 0}},
           {"SpecialToken": {"id": "[SEP]", "type_id": 0}}]
    two = [{"Sequence": {"id": "B", "type_id": 1}}, {"SpecialToken": {"id": "[SEP]", "type_id": 1}}]
    special = {w: {"id": w, "ids": [WORDS.index(w)], "tokens": [w]} for w in ("[CLS]", "[SEP]")}
    (tmp_path / "tiny").mkdir()
    (tmp_path / "tiny/tokenizer.json").write_text(json.dumps({
        "version": "1.0", "truncation": None, "added_tokens": [], "normalizer": {"type": "Lowercase"},
        "padding": {"strategy": {"Fixed": 64}, "direction": "Right", "pad_to_multiple_of": None,
                    "pad_id": 0, "pad_type_id": 0, "pad_token": "[PAD]"},
        "pre_tokenizer": {"type": "Whitespace"}, "decoder": None,
        "post_processor": {"type": "TemplateProcessing", "single": one, "pair": one + two, "special_tokens": special},
        "model": {"type": "WordLevel", "vocab": {w: i for i, w in enumerate(WORDS)}, "unk_token": "[UNK]"},
    }))
    graph = h.make_graph(
        [h.make_node("Add", ["input_ids", "token_type_ids"], ["both"]),
         h.make_node("Mul", ["both", "attention_mask"], ["seen"]),
         h.make_node("ReduceSum", ["seen", "axis"], ["sum"], keepdims=1),
         h.make_node("Cast", ["sum"], ["y"], to=T.FLOAT)],
        "tiny", [h.make_tensor_value_info(n, T.INT64, ["b", "n"]) for n in ("input_ids", "attention_mask", "token_type_ids")],
        [h.make_tensor_value_info("y", T.FLOAT, ["b", 1])], [h.make_tensor("axis", T.INT64, [1], [1])])
    save(h.make_model(graph, opset_imports=[h.make_opsetid("", 17)], ir_version=10), str(tmp_path / "tiny/model.onnx"))
    monkeypatch.setattr(config, "MODELS", tmp_path)
    models._net.cache_clear()
    yield
    models._net.cache_clear()


def test_a_model_answers_each_text_in_order(tiny):
    net = models._net("tiny", 320)
    texts = ["raft elects a leader", "raft", "a leader"] * 9  # more than one batch, lengths mixed
    assert [float(y[0]) for y in net(texts)] == [27, 9, 18] * 9


def test_a_pair_is_told_apart_and_long_text_is_cut(tiny):
    net = models._net("tiny", 320)
    assert float(net([("raft", "leader")])[0][0]) == 2 + 4 + 3 + (7 + 1) + (3 + 1)
    assert float(net(["raft " * 1000])[0][0]) == 2 + 318 * 4 + 3


def test_a_damaged_model_file_falls_back_to_words(tiny, tmp_path):
    (tmp_path / "tiny/model.onnx").write_bytes(b"not a model")
    assert models._net("tiny", 320) is None
