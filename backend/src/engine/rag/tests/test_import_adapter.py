from __future__ import annotations

import copy
import unittest

from rag.import_adapter import prepare_import


def doc(text: str) -> dict:
    return {"type": "doc", "content": [
        {"type": "paragraph", "content": [{"type": "text", "text": text}]}
    ]}


def parsed_item(public_id="child-1", parent_id=None):
    return {
        "table_question": {
            "public_id": public_id,
            "parent_id": parent_id,
            "question_type": "mc",
            "content": doc("Solve this equation"),
            "solution": doc("x = 2"),
            "chapter": "Manual chapter",
            "lesson": "Manual lesson",
            "complexity": 3,
        },
        "table_images": [{"id": "fig-1", "storage_path": "images/fig-1.png", "img_type": "graphic"}],
        "table_details": {"target_table": "q_choice_details", "records": [
            {"content": doc("Option A"), "is_correct": True, "order_index": 0},
            {"content": doc("Option B"), "is_correct": False, "order_index": 1},
        ]},
    }


class ImportAdapterTests(unittest.TestCase):
    def test_preview_has_no_hard_draft_count_limit(self):
        items = [parsed_item(public_id=f"draft-{index}") for index in range(1005)]
        entries = prepare_import(items, "Toán", 10)
        self.assertEqual(len(entries), 1005)
        self.assertEqual(entries[0]["draft_id"], "draft-0")
        self.assertEqual(entries[-1]["draft_id"], "draft-1004")

    def test_stable_ids_and_parent_links_are_required(self):
        with self.assertRaises(ValueError):
            prepare_import([parsed_item(public_id=" ")], "Toán", 10)
        with self.assertRaises(ValueError):
            prepare_import([parsed_item(parent_id="missing")], "Toán", 10)
        parent = parsed_item(public_id="parent")
        child = parsed_item(public_id="child", parent_id="parent")
        child["table_question"]["parent_id"] = "parent"
        parent["table_question"]["question_type"] = "st"
        parent["table_question"]["content"] = doc("Shared context")
        entries = prepare_import([parent, child], "Toán", 10)
        self.assertEqual([e["draft_id"] for e in entries], ["parent", "child"])
        self.assertIn("Shared context", entries[1]["query_text"])

    def test_query_hash_tracks_retrieval_inputs_but_ignores_labels_and_gold(self):
        base = parsed_item()
        base_hash = prepare_import([base], "Toán", 10)[0]["query_hash"]

        changed_label = copy.deepcopy(base)
        changed_label["table_question"].update(chapter="Other", lesson="Other", complexity=1)
        self.assertEqual(base_hash, prepare_import([changed_label], "Toán", 10)[0]["query_hash"])

        changed_gold = copy.deepcopy(base)
        changed_gold["table_question"]["solution"] = doc("Different answer")
        changed_gold["table_details"]["records"][0]["is_correct"] = False
        changed_gold["table_details"]["records"][1]["is_correct"] = True
        self.assertEqual(base_hash, prepare_import([changed_gold], "Toán", 10)[0]["query_hash"])

        changed_presentation = copy.deepcopy(base)
        changed_presentation["table_images"][0].update(width=350, img_type="layout", raw_code="<svg>different</svg>")
        self.assertEqual(base_hash, prepare_import([changed_presentation], "Toán", 10)[0]["query_hash"])

        for mutate in (
            lambda item: item["table_question"].update(content=doc("Different question")),
            lambda item: item["table_details"]["records"][0].update(content=doc("Changed option")),
            lambda item: (
                item["table_question"].update(content={"type": "doc", "content": [
                    {"type": "image", "figure_id": "fig-1"},
                ]}),
                item["table_images"][0].update(sha256="changed-image-fingerprint"),
            ),
        ):
            changed = copy.deepcopy(base)
            mutate(changed)
            self.assertNotEqual(base_hash, prepare_import([changed], "Toán", 10)[0]["query_hash"])
        self.assertNotEqual(base_hash, prepare_import([base], "Vật Lí", 10)[0]["query_hash"])

    def test_adapter_does_not_mutate_parsed_preview(self):
        item = parsed_item()
        before = copy.deepcopy(item)
        prepare_import([item], "Toán", 10)
        self.assertEqual(item, before)

    def test_referenced_images_require_visual_review(self):
        image = {"type": "image", "figure_id": "fig-1"}
        image_only = parsed_item(public_id="image-only")
        image_only["table_question"]["content"] = {"type": "doc", "content": [image]}
        text_and_image = parsed_item(public_id="text-image")
        text_and_image["table_question"]["content"] = {
            "type": "doc", "content": [
                {"type": "paragraph", "content": [{"type": "text", "text": "Identify this graph."}]},
                image,
            ],
        }
        entries = prepare_import([image_only, text_and_image], "Toán", 10)
        self.assertEqual([entry["outcome"] for entry in entries], ["unresolved", "unresolved"])
        self.assertEqual([entry["reason"] for entry in entries], ["requires_visual_context"] * 2)

    def test_unreferenced_image_metadata_does_not_override_text_query(self):
        item = parsed_item()
        entry = prepare_import([item], "Toán", 10)[0]
        self.assertEqual(entry["outcome"], "ready")


if __name__ == "__main__":
    unittest.main()
