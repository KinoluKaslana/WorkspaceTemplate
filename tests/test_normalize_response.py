#!/usr/bin/env python3
"""Track 2 function-level contract: one generic ``normalize_response``.

Synthetic profiles pin the frozen order from ``TRACK2-CONTRACT.md`` §4:

- select the first present ``response.body`` path before unwrap;
- containers include the chosen value itself and success-path ancestors;
- object/list blocks share one type whitelist (explicit ``type`` first);
- negative status scans every container; positive status only from the
  declared ``response.success`` paths (no synthesized ok/exit code);
- serialized envelopes decode only when declared *and* schema-matched, then
  re-enter the same select/containers/unwrap/status flow;
- unknown/conflicting transport or undeclared shape yields no evidence.

Run: ``python3 -m unittest tests.test_normalize_response -q``
"""
import inspect
import json
import os

os.environ.setdefault("PYTHONUTF8", "1")
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".workspace" / "hooks"))
import clients  # noqa: E402


def profile(body, *, success=(), transports=("structured",),
            serialized=None, unwrap="content_blocks"):
    return {
        "schema": 1,
        "id": "synthetic",
        "description": "synthetic contract profile",
        "tools": {
            "tool": {
                "transport": list(transports),
                "response": {
                    "body": list(body),
                    "success": list(success),
                    "unwrap": unwrap,
                    **({"serialized": serialized} if serialized is not None else {}),
                },
            }
        },
    }


def event(response, *, transport="structured", tool="tool"):
    return {"transport": transport, "tool": tool,
            "tool_input": {}, "response": response}


SERIALIZED = {"envelope": {"any": ["result", "exit_code", "stdout"]}}


class BuiltinProfiles(unittest.TestCase):
    def test_four_profiles_load_and_validate(self):
        profiles = clients.load_all()
        self.assertEqual(sorted(profiles), ["cc", "codex", "dsh", "hermes"])
        for pid, item in profiles.items():
            self.assertEqual(item["id"], pid)
            self.assertEqual(item["schema"], 1)
            self.assertTrue(item["tools"])

    def test_builtin_shapes_are_narrow(self):
        profiles = clients.load_all()
        self.assertEqual(profiles["cc"]["tools"]["Read"]["response"]["body"],
                         ["file.content"])
        self.assertNotIn("content",
                         profiles["cc"]["tools"]["Read"]["response"]["body"])
        dsh_body = profiles["dsh"]["tools"]["read"]["response"]["body"]
        self.assertEqual(dsh_body, ["content", "result.content", "data.content"])
        self.assertNotIn("result", dsh_body)
        self.assertNotIn("data", dsh_body)
        codex = profiles["codex"]["tools"]["Bash"]
        self.assertEqual(codex["transport"], ["plain_text", "structured"])
        self.assertNotIn("serialized", codex["response"])
        self.assertEqual(profiles["hermes"]["tools"]["read_file"]["transport"],
                         ["unknown"])

    def test_normalizer_has_no_client_parameter(self):
        params = list(inspect.signature(clients.normalize_response).parameters)
        self.assertEqual(params, ["profile", "data"])

    def test_hermes_unknown_has_no_evidence(self):
        result = clients.normalize_response(
            clients.load_profile("hermes"),
            event({"content": "x"}, transport="unknown", tool="read_file"))
        self.assertEqual(result["transport"], "unknown")
        self.assertIsNone(result["body"])


class SelectionOrder(unittest.TestCase):
    def test_dsh_selected_path_requires_text_ancestors(self):
        config = clients.load_profile("dsh")
        cases = (
            ({"type": "resource", "content": "root"}, "content", None),
            ({"result": {"type": "image", "content": "middle"},
              "data": {"content": "later"}}, "result.content", None),
            ({"data": {"type": None, "content": "leaf"}}, "data.content", None),
            ({"result": {"type": "custom", "content": "middle"}}, "result.content", None),
            ({"content": "root", "result": {"type": "resource", "content": "later"}},
             "content", "root"),
            ({"result": {"content": "middle"}}, "result.content", "middle"),
            ({"data": {"type": "output_text", "content": "leaf"}},
             "data.content", "leaf"),
        )
        for raw, path, expected in cases:
            with self.subTest(raw=raw):
                result = clients.normalize_response(config, event(raw, tool="read"))
                self.assertEqual(result["chosen_path"], path)
                self.assertEqual(result["body"], expected)
                if expected is None:
                    self.assertTrue(result["unresolved"])

    def test_profile_order_wins_over_content_preference(self):
        raw = {"content": "first", "text": "second"}
        self.assertEqual(clients.normalize_response(
            profile(["content", "text"]), event(raw))["body"], "first")
        self.assertEqual(clients.normalize_response(
            profile(["text", "content"]), event(raw))["body"], "second")

    def test_selection_happens_before_unwrap(self):
        raw = {"content": {"type": "text", "text": "from-content"},
               "text": "from-text"}
        result = clients.normalize_response(
            profile(["content", "text"]), event(raw))
        self.assertEqual(result["chosen_path"], "content")
        self.assertEqual(result["body"], "from-content")

    def test_missing_body_is_unresolved(self):
        result = clients.normalize_response(
            profile(["result.content"]), event({"other": "x"}))
        self.assertIsNone(result["body"])
        self.assertIn("未命中", result["unresolved"])


class Containers(unittest.TestCase):
    def test_chosen_dict_is_a_container(self):
        raw = {"result": {"content": {"type": "text", "text": "ok",
                                      "truncated": True}}}
        result = clients.normalize_response(profile(["result.content"]), event(raw))
        self.assertTrue(result["truncated"])
        self.assertIsNone(result["body"])

    def test_ancestor_failure_rejects(self):
        raw = {"result": {"content": "ok", "is_error": True}}
        result = clients.normalize_response(profile(["result.content"]), event(raw))
        self.assertTrue(result["failed"])
        self.assertIsNone(result["body"])

    def test_root_failure_rejects(self):
        raw = {"isError": True, "result": {"content": "ok"}}
        result = clients.normalize_response(profile(["result.content"]), event(raw))
        self.assertTrue(result["failed"])
        self.assertIsNone(result["body"])

    def test_block_failure_rejects(self):
        raw = {"content": [{"type": "text", "text": "ok", "truncated": True}]}
        result = clients.normalize_response(profile(["content"]), event(raw))
        self.assertTrue(result["truncated"])
        self.assertIsNone(result["body"])

    def test_success_ancestor_grants_positive(self):
        raw = {"result": {"content": "ok", "exit_code": 0}}
        result = clients.normalize_response(
            profile(["result.content"], success=["result.exit_code"]), event(raw))
        self.assertIs(result["ok"], True)
        self.assertEqual(result["body"], "ok")


class BlockTypes(unittest.TestCase):
    def test_text_block_types_join(self):
        raw = {"content": [{"type": "text", "text": "a"},
                           {"type": "input_text", "text": "b"},
                           {"type": "output_text", "text": "c"}]}
        result = clients.normalize_response(profile(["content"]), event(raw))
        self.assertEqual(result["body"], "abc")

    def test_nested_typeless_content_recurses(self):
        raw = {"content": {"content": [{"type": "text", "text": "nested"}]}}
        result = clients.normalize_response(profile(["content"]), event(raw))
        self.assertEqual(result["body"], "nested")

    def test_typeless_object_prefers_content_over_text(self):
        raw = {"content": {"content": "from-content", "text": "from-text"}}
        result = clients.normalize_response(profile(["content"]), event(raw))
        self.assertEqual(result["body"], "from-content")

    def test_explicit_null_type_rejected(self):
        raw = {"content": [{"type": None, "text": "x"}]}
        result = clients.normalize_response(profile(["content"]), event(raw))
        self.assertIsNone(result["body"])
        self.assertIn("null", result["unresolved"])

    def test_resource_and_image_rejected_before_recursion(self):
        for block_type in ("resource", "image"):
            with self.subTest(block_type=block_type):
                raw = {"content": [{"type": block_type,
                                    "content": [{"type": "text", "text": "x"}]}]}
                result = clients.normalize_response(profile(["content"]), event(raw))
                self.assertIsNone(result["body"])
                self.assertIn("非文本块", result["unresolved"])

    def test_unknown_type_rejected(self):
        raw = {"content": [{"type": "mystery", "text": "x"}]}
        result = clients.normalize_response(profile(["content"]), event(raw))
        self.assertIsNone(result["body"])

    def test_empty_and_non_text_rejected(self):
        for raw in ({"content": ""},
                    {"content": []},
                    {"content": [{"type": "text", "text": ""}]},
                    {"content": [1]}):
            with self.subTest(raw=raw):
                result = clients.normalize_response(profile(["content"]), event(raw))
                self.assertIsNone(result["body"], result)


class DshAncestorTypes(unittest.TestCase):
    """reviewer-1 v2 MF（自 fixer-1 移植）：dsh 选中路径不得跨过显式非文本祖先。"""

    BODY = "1: line 1"

    @classmethod
    def setUpClass(cls):
        cls.rule = clients.load_profile("dsh")

    def normalize(self, response):
        return clients.normalize_response(
            self.rule, event(response, tool="read"))

    def test_root_resource_ancestor_rejected(self):
        result = self.normalize({"type": "resource", "content": self.BODY})
        self.assertIsNone(result["body"], result)
        self.assertIn("祖先", result["unresolved"])

    def test_result_image_ancestor_rejected(self):
        result = self.normalize(
            {"result": {"type": "image", "content": self.BODY}})
        self.assertIsNone(result["body"], result)
        self.assertIn("祖先", result["unresolved"])

    def test_data_null_ancestor_rejected(self):
        result = self.normalize(
            {"data": {"type": None, "content": self.BODY}})
        self.assertIsNone(result["body"], result)
        self.assertIn("null", result["unresolved"])

    def test_unknown_ancestor_type_rejected(self):
        result = self.normalize(
            {"result": {"type": "mystery", "content": self.BODY}})
        self.assertIsNone(result["body"], result)
        self.assertIn("非文本祖先", result["unresolved"])

    def test_text_typed_ancestor_allowed(self):
        result = self.normalize({"type": "text", "content": self.BODY})
        self.assertEqual(result["body"], self.BODY, result)

    def test_typeless_ancestor_allowed(self):
        result = self.normalize({"result": {"content": self.BODY}})
        self.assertEqual(result["body"], self.BODY, result)

    def test_normal_sources_still_pass(self):
        for response in (
            {"content": self.BODY},
            {"result": {"content": self.BODY}},
            {"data": {"content": self.BODY}},
        ):
            with self.subTest(response=response):
                result = self.normalize(response)
                self.assertEqual(result["body"], self.BODY, result)

    def test_selected_value_resource_still_rejected(self):
        result = self.normalize(
            {"content": {"type": "resource", "content": self.BODY}})
        self.assertIsNone(result["body"], result)
        self.assertIn("非文本块", result["unresolved"])

    def test_selected_array_resource_still_rejected(self):
        result = self.normalize(
            {"content": [{"type": "resource", "content": self.BODY}]})
        self.assertIsNone(result["body"], result)
        self.assertIn("非文本块", result["unresolved"])

    def test_first_candidate_rejection_does_not_fall_through(self):
        result = self.normalize({
            "type": "resource", "content": "root body",
            "result": {"content": "result body"},
        })
        self.assertEqual(result["chosen_path"], "content", result)
        self.assertIsNone(result["body"], result)


class StatusRules(unittest.TestCase):
    def test_negative_fields_reject(self):
        cases = [
            {"content": "ok", "is_error": True},
            {"content": "ok", "isError": True},
            {"content": "ok", "interrupted": True},
            {"content": "ok", "truncated": True},
            {"content": "ok", "success": False},
            {"content": "ok", "error": "boom"},
            {"content": "ok", "exit_code": 1},
            {"content": "ok", "exitCode": "0"},
        ]
        for raw in cases:
            with self.subTest(raw=raw):
                result = clients.normalize_response(profile(["content"]), event(raw))
                self.assertTrue(result["failed"], result)
                self.assertIsNone(result["body"])

    def test_exit_zero_is_not_synthesized_as_ok(self):
        result = clients.normalize_response(
            profile(["content"]), event({"content": "ok", "exit_code": 0}))
        self.assertIsNone(result["ok"])
        self.assertEqual(result["body"], "ok")
        self.assertEqual(result["exit_code"], 0)

    def test_declared_exit_zero_is_positive(self):
        result = clients.normalize_response(
            profile(["content"], success=["exit_code"]),
            event({"content": "ok", "exit_code": 0}))
        self.assertIs(result["ok"], True)

    def test_declared_positive_missing_stays_none(self):
        result = clients.normalize_response(
            profile(["content"], success=["exit_code"]), event({"content": "ok"}))
        self.assertIsNone(result["ok"])
        self.assertEqual(result["body"], "ok")

    def test_declared_success_true_is_positive(self):
        result = clients.normalize_response(
            profile(["content"], success=["success"]),
            event({"content": "ok", "success": True}))
        self.assertIs(result["ok"], True)

    def test_declared_positive_not_met_is_failure(self):
        result = clients.normalize_response(
            profile(["content"], success=["status"]),
            event({"content": "ok", "status": "bad"}))
        self.assertTrue(result["failed"])
        self.assertIsNone(result["body"])


class SerializedEnvelopes(unittest.TestCase):
    rule = profile(["result.content"], success=["result.exit_code"],
                   transports=["serialized_envelope"], serialized=SERIALIZED)

    def test_matching_envelope_decodes(self):
        raw = '{"result": {"content": {"type": "text", "text": "hello"}, "exit_code": 0}}'
        result = clients.normalize_response(self.rule,
                                            event(raw, transport="serialized_envelope"))
        self.assertEqual(result["body"], "hello")
        self.assertEqual(result["chosen_path"], "result.content")
        self.assertIs(result["ok"], True)

    def test_decoded_truncation_rejects(self):
        raw = '{"result": {"content": "hello", "truncated": true}}'
        result = clients.normalize_response(self.rule,
                                            event(raw, transport="serialized_envelope"))
        self.assertTrue(result["truncated"])
        self.assertIsNone(result["body"])

    def test_root_envelope_required_matches(self):
        # 二次缝合（自 fixer-1 移植，语法相容）：无点的根层路径与点路径同文法，
        # 仅当它是裸根键时匹配（带点的字面根键不等价于嵌套路径）。
        item = profile(["result.content"],
                       transports=["serialized_envelope"],
                       serialized={"envelope": {"required": ["result"]}})
        result = clients.normalize_response(
            item, event('{"result": {"content": "hello"}}',
                        transport="serialized_envelope"))
        self.assertEqual(result["body"], "hello")
        self.assertIsNone(result["unresolved"], result)

    def test_duplicate_json_members_rejected(self):
        # Track 2 缝合（自 fixer-2）：序列化包络严格解码，重复成员不得静默取后值。
        raw = ('{"result": {"content": "hello", "exit_code": 0}, '
               '"result": {"content": "evil", "exit_code": 0}}')
        result = clients.normalize_response(self.rule,
                                            event(raw, transport="serialized_envelope"))
        self.assertIsNone(result["body"])
        self.assertTrue(result["unresolved"])

    def test_nan_constant_rejected(self):
        # Track 2 缝合（自 fixer-2）：NaN/Infinity 不是合法 JSON 值，不得进包络。
        # 用「有效正文 + 一个 NaN 旁支成员」：宽松解码会记 body=hello，
        # 严格解码整串拒绝 → 不匹配包络 schema。
        raw = '{"result": {"content": "hello", "exit_code": 0}, "x": NaN}'
        result = clients.normalize_response(self.rule,
                                            event(raw, transport="serialized_envelope"))
        self.assertIsNone(result["body"])
        self.assertTrue(result["unresolved"])

    def test_decoded_block_types_rechecked(self):
        raw = ('{"result": {"content": {"type": "resource", '
               '"content": [{"type": "text", "text": "x"}]}}}')
        result = clients.normalize_response(self.rule,
                                            event(raw, transport="serialized_envelope"))
        self.assertIsNone(result["body"])
        self.assertIn("非文本块", result["unresolved"])

    def test_non_envelope_json_is_not_a_body(self):
        result = clients.normalize_response(self.rule,
                                            event('{"a": 1}',
                                                  transport="serialized_envelope"))
        self.assertIsNone(result["body"])
        self.assertIn("不匹配", result["unresolved"])

    def test_invalid_json_is_unresolved(self):
        result = clients.normalize_response(self.rule,
                                            event("not json",
                                                  transport="serialized_envelope"))
        self.assertIsNone(result["body"])

    def test_text_block_carrier_supported(self):
        payload = '{"result": {"content": "hello", "exit_code": 0}}'
        carrier = [{"type": "text", "text": payload}]
        result = clients.normalize_response(self.rule,
                                            event(carrier, transport="serialized_envelope"))
        self.assertEqual(result["body"], "hello")

    def test_outer_carrier_status_is_scanned_with_decoded_status(self):
        payload = '{"result": {"content": "hello", "exit_code": 0}}'
        for flag, value in (("truncated", True), ("is_error", True),
                            ("success", False), ("exit_code", 7)):
            for level in ("wrapper", "block", "sibling"):
                with self.subTest(flag=flag, level=level):
                    block = {"type": "text", "text": payload}
                    sibling = {"type": "text", "text": "diagnostic"}
                    wrapper = {"content": [block, sibling]}
                    source = {"wrapper": wrapper, "block": block, "sibling": sibling}[level]
                    source[flag] = value
                    result = clients.normalize_response(
                        self.rule, event([wrapper], transport="serialized_envelope"))
                    self.assertIsNone(result["body"])
                    self.assertIs(result["ok"], False)
                    self.assertTrue(result["failed"])
                    self.assertEqual(result["truncated"], flag == "truncated")
                    for obj in (wrapper, block, sibling):
                        self.assertTrue(any(item is obj for item in result["containers"]))

    def test_outer_success_does_not_supply_decoded_positive_status(self):
        payload = '{"result": {"content": "hello"}}'
        block = {"type": "text", "text": payload, "success": True, "exit_code": 0}
        result = clients.normalize_response(
            self.rule, event([block], transport="serialized_envelope"))
        self.assertEqual(result["body"], "hello")
        self.assertIsNone(result["ok"])
        self.assertTrue(any(item is block for item in result["containers"]))

    def test_non_text_carrier_rejected(self):
        carrier = [{"type": "resource", "resource": {}}]
        result = clients.normalize_response(self.rule,
                                            event(carrier, transport="serialized_envelope"))
        self.assertIsNone(result["body"])

    def test_ambiguous_envelopes_rejected(self):
        first = '{"result": {"content": "a"}}'
        second = '{"result": {"content": "b"}}'
        carrier = [{"type": "text", "text": first},
                   {"type": "text", "text": second}]
        result = clients.normalize_response(self.rule,
                                            event(carrier, transport="serialized_envelope"))
        self.assertIsNone(result["body"])
        self.assertIn("歧义", result["unresolved"])

    def test_profile_without_declaration_rejects(self):
        undeclared = profile(["result.content"],
                             transports=["serialized_envelope"])
        result = clients.normalize_response(
            undeclared, event('{"result": {"content": "x"}}',
                              transport="serialized_envelope"))
        self.assertIsNone(result["body"])

    def test_builtin_codex_rejects_serialized_transport(self):
        result = clients.normalize_response(
            clients.load_profile("codex"),
            event('{"exit_code": 0, "stdout": "x"}',
                  transport="serialized_envelope", tool="Bash"))
        self.assertEqual(result["transport"], "unknown")
        self.assertIsNone(result["body"])


class TransportRules(unittest.TestCase):
    def test_unknown_transport_has_no_evidence(self):
        result = clients.normalize_response(
            profile(["content"]), event({"content": "x"}, transport="unknown"))
        self.assertEqual(result["transport"], "unknown")
        self.assertIsNone(result["body"])

    def test_transport_conflict_is_unknown(self):
        result = clients.normalize_response(
            profile(["content"], transports=["plain_text"]),
            event({"content": "x"}, transport="structured"))
        self.assertEqual(result["transport"], "unknown")
        self.assertIsNone(result["body"])

    def test_unmapped_tool_is_unknown(self):
        result = clients.normalize_response(
            profile(["content"]), event({"content": "x"}, tool="other"))
        self.assertEqual(result["transport"], "unknown")
        self.assertIsNone(result["body"])

    def test_plain_text_returns_raw_and_no_status(self):
        result = clients.normalize_response(
            profile(["content"], transports=["plain_text"]),
            event('{"exit_code": 0, "stdout": "x"}', transport="plain_text"))
        self.assertEqual(result["body"], '{"exit_code": 0, "stdout": "x"}')
        self.assertIsNone(result["ok"])
        self.assertEqual(result["transport"], "plain_text")

    def test_plain_text_requires_string(self):
        result = clients.normalize_response(
            profile(["content"], transports=["plain_text"]),
            event({"content": "x"}, transport="plain_text"))
        self.assertIsNone(result["body"])

    def test_structured_requires_dict(self):
        result = clients.normalize_response(
            profile(["content"]), event("x"))
        self.assertIsNone(result["body"])


class ProfileValidation(unittest.TestCase):
    def base(self):
        return profile(["content"])

    def test_unknown_field_rejected(self):
        item = self.base()
        item["nope"] = 1
        with self.assertRaises(clients.ProfileError):
            clients.validate_profile(item)

    def test_unknown_transport_rejected(self):
        item = self.base()
        item["tools"]["tool"]["transport"] = ["magic"]
        with self.assertRaises(clients.ProfileError):
            clients.validate_profile(item)

    def test_unknown_unwrap_rejected(self):
        item = self.base()
        item["tools"]["tool"]["response"]["unwrap"] = "regex"
        with self.assertRaises(clients.ProfileError):
            clients.validate_profile(item)

    def test_bad_dotted_path_rejected(self):
        item = profile(["result..content"])
        with self.assertRaises(clients.ProfileError):
            clients.validate_profile(item)

    def test_id_mismatch_rejected(self):
        with tempfile.TemporaryDirectory(prefix="r6a-profile-") as tmp:
            item = self.base()
            item["id"] = "other"
            (Path(tmp) / "cc.json").write_bytes(json.dumps(item).encode("utf-8"))
            with self.assertRaises(clients.ProfileError):
                clients.load_profile("cc", tmp)

    def test_load_rejects_ambiguous_or_nonstandard_json(self):
        text = json.dumps(self.base())
        candidates = (
            text.replace('"body":', '"body": ["invalid..path"], "body":'),
            text.replace('"schema": 1', '"schema": 3, "schema": 1'),
            text.replace('"description":', '"description": NaN, "description":'),
        )
        with tempfile.TemporaryDirectory(prefix="r6a-profile-") as tmp:
            path = Path(tmp) / "synthetic.json"
            for document in candidates:
                with self.subTest(document=document):
                    path.write_bytes(document.encode("utf-8"))
                    with self.assertRaises(clients.ProfileError):
                        clients.load_profile("synthetic", tmp)

    def test_envelope_required_and_any_use_the_same_dotted_paths_as_body(self):
        item = profile(["result.content"], transports=["serialized_envelope"],
                       serialized={"envelope": {"required": ["result.content"],
                                                "any": ["meta.version", "meta.legacy"]}})
        with tempfile.TemporaryDirectory(prefix="r6a-profile-") as tmp:
            (Path(tmp) / "synthetic.json").write_bytes(json.dumps(item).encode("utf-8"))
            loaded = clients.load_profile("synthetic", tmp)
        for raw, expected in (
                ({"result": {"content": "hello"}, "meta": {"version": 1}}, "hello"),
                ({"result": {"content": "hello"}, "meta": {"legacy": None}}, "hello"),
                ({"result": {"content": "hello"}, "meta.version": 1}, None),
                ({"result.content": "decoy", "result": {}, "meta": {"version": 1}}, None),
                ({"result": {"content": "hello"}, "meta": {"other": 1}}, None)):
            with self.subTest(raw=raw):
                result = clients.normalize_response(
                    loaded, event(json.dumps(raw), transport="serialized_envelope"))
                self.assertEqual(result["body"], expected)

    def test_malformed_or_duplicate_envelope_paths_rejected(self):
        for paths in (["result..content"], ["result.content", "result.content"]):
            for field in ("required", "any"):
                with self.subTest(field=field, paths=paths):
                    item = profile(["result.content"], transports=["serialized_envelope"],
                                   serialized={"envelope": {field: paths}})
                    with self.assertRaises(clients.ProfileError):
                        clients.validate_profile(item)

    def test_schema_version_requires_exact_integer(self):
        for version in (True, 1.0):
            with self.subTest(version=version), self.assertRaises(clients.ProfileError):
                clients.validate_profile({**self.base(), "schema": version})

    def test_duplicated_transport_and_unreachable_serialized_rule_rejected(self):
        items = (
            profile(["content"], transports=["structured", "structured"]),
            profile(["content"], serialized=SERIALIZED),
            profile(["content"], transports=["serialized_envelope"]),
        )
        for item in items:
            with self.subTest(item=item), self.assertRaises(clients.ProfileError):
                clients.validate_profile(item)


if __name__ == "__main__":
    unittest.main(verbosity=2)
