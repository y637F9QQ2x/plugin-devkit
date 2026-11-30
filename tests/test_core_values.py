"""Safe value handling: to_plain never runs input code and always terminates."""

from __future__ import annotations

import random

from devkit_helpers import FUZZ_ITERATIONS, random_json

from plugin_devkit.core.values import MAX_SHOWN, Opaque, json_type, quote, show, to_plain


class EvilStr(str):
    def __str__(self) -> str:
        raise RuntimeError("never called")

    def __getitem__(self, item):  # type: ignore[override]
        raise RuntimeError("never called")


class EvilInt(int):
    def __index__(self) -> int:
        raise RuntimeError("never called")


class EvilDict(dict):
    def items(self):  # type: ignore[override]
        raise RuntimeError("never called")

    def __iter__(self):
        raise RuntimeError("never called")


class EvilList(list):
    def __iter__(self):
        raise RuntimeError("never called")


def test_subclasses_become_exact_builtin_types():
    value = EvilDict(name=EvilStr("x"), n=EvilInt(5), items=EvilList([1.5, (2, 3)]))
    plain = to_plain(value)
    assert plain.value == {"name": "x", "n": 5, "items": [1.5, [2, 3]]}
    assert type(plain.value) is dict and type(plain.value["name"]) is str and type(plain.value["n"]) is int
    assert not plain.truncated


class SubFloat(float):
    def __float__(self) -> float:
        raise RuntimeError("never called")


def test_subclassed_keys_and_floats():
    plain = to_plain({EvilStr("k"): SubFloat(1.5), EvilInt(3): 1, SubFloat(2.5): 2, None: 0, True: 1})
    assert plain.value == {"k": 1.5, 3: 1, 2.5: 2, None: 0, True: 1}
    assert [type(key) for key in plain.value] == [str, int, float, type(None), bool]
    assert type(plain.value["k"]) is float


def test_non_json_values_become_opaque():
    plain = to_plain({"set": {1, 2}, "bytes": b"x", (1, 2): "tuple key", "obj": object()})
    assert isinstance(plain.value["set"], Opaque) and plain.value["set"].type_name == "set"
    assert json_type(plain.value["bytes"]) == "bytes"
    keys = list(plain.value)
    assert isinstance(keys[2], Opaque) and keys[2].type_name == "tuple"
    assert repr(plain.value["obj"]) == "<object>"


def test_cycles_and_huge_graphs_are_cut_off():
    cyclic: dict = {}
    cyclic["self"] = cyclic
    cyclic["again"] = cyclic
    plain = to_plain(cyclic, max_depth=10, max_nodes=1000)
    assert plain.truncated
    wide = [[0] * 100 for _ in range(100)]
    assert to_plain(wide, max_nodes=500).truncated
    deep: list = []
    current = deep
    for _ in range(1000):
        current.append([])
        current = current[0]
    assert to_plain(deep).truncated
    assert to_plain(deep, max_depth=10**9).truncated  # the depth is clamped


def test_json_type_names():
    assert [json_type(v) for v in (None, True, 1, 1.5, "s", [], (), {}, b"")] == [
        "null",
        "boolean",
        "integer",
        "number",
        "string",
        "array",
        "array",
        "object",
        "bytes",
    ]
    assert json_type(Opaque("thing")) == "thing"


def test_show_is_short_single_line_and_escaped():
    assert show("a\nb\x00\u202e") == '"a\\nb\\x00\\u202e"'
    assert show("x" * 100) == '"' + "x" * MAX_SHOWN + '..."'
    assert show(True) == "true" and show(None) == "null" and show(3) == "3"
    assert show(1 << 70) == "<integer with 71 bits>"
    assert show(10**5000).startswith("<integer with")
    assert show(float("nan")) == "nan"
    assert show([1, 2]) == "<array of 2 items>" and show((1,)) == "<array of 1 items>"
    assert show({"a": 1}) == "<object with 1 keys>"
    assert show(object()) == "<object>"
    assert show(Opaque("set")) == "<set>"
    assert show(EvilStr("evil")) == '"evil"'
    assert show(EvilInt(7)) == "7"  # the base-class conversion ignores the override
    assert quote("abc", 2) == '"ab..."'
    assert show("\ud800") == '"\\ud800"'


def test_fuzz_to_plain_and_show_never_raise():
    rng = random.Random(42)
    for _ in range(FUZZ_ITERATIONS):
        value = random_json(rng)
        if rng.random() < 0.2:
            value = (value, {1, 2}, b"\x00", EvilList([value]))
        plain = to_plain(value, max_nodes=rng.randrange(1, 300))
        assert isinstance(show(plain.value), str)
        assert isinstance(json_type(plain.value), str)
