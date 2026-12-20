"""Focused regressions for nonsemantic LaTeX presentation cleanup."""
from __future__ import annotations

import unittest
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn

from doctree.read.tex import BadSource, UnknownCommand, read_field, read_tex_block, read_tex_file
from doctree.read.tex_presentation import UnsupportedPresentation
from doctree.schema import validate
from doctree.write.docx import add_blocks
from doctree.write.html import block_html


ROOT = Path(__file__).resolve().parents[5]


def walk(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from walk(child)


def nodes(value, kind):
    return [node for node in walk(value) if node.get("type") == kind]


def visible_text(value):
    return "".join(node.get("text", "") for node in nodes(value, "text"))


def nested_tables(value):
    return [table for table in nodes(value, "table") if any(
        child.get("type") == "table"
        for cell in table.get("rows", [])
        for row_cell in cell
        for child in walk(row_cell.get("content", []))
    )]


class TexPresentationTests(unittest.TestCase):
    def test_centered_figure_and_spaced_figure_row(self):
        from doctree.read.tex import read_field

        fig = r"\begin{tikzpicture}\draw (0,0)--(1,1);\end{tikzpicture}"
        tree, _ = read_field("Before\n\\centerline{\n" + fig + "\n}\nAfter")
        self.assertEqual([n["type"] for n in tree["content"]], ["paragraph", "image", "paragraph"])
        self.assertEqual(tree["content"][2]["content"][0]["text"], "After")
        for sep in ("\\hfil\n", "\\hfill\n"):
            tree, _ = read_field("Text\n\\begin{center}\n" + sep.join([fig]*4) + "\n\\end{center}")
            row = tree["content"][-1]
            self.assertEqual(row["align"], "center")
            self.assertEqual([n["type"] for n in row["content"]], ["image_inline"] * 4)

    def test_hfill_groups_adjacent_minipages_but_caption_text_stays_between_groups(self):
        source = (
            r"\begin{minipage}[t]{.3\textwidth}\centering Left caption"
            r"\end{minipage} % first column" + "\n"
            r"\hfill \begin{minipage}[b]{.7\textwidth}Right caption"
            r"\end{minipage} Intervening caption stays separate. "
            r"\begin{minipage}{.4\linewidth}Third caption\end{minipage}"
            r"\hfill\begin{minipage}{.6\linewidth}Fourth caption\end{minipage}"
        )
        document, _ = read_field(source)

        self.assertEqual([block["type"] for block in document["content"]], [
            "columns", "paragraph", "columns",
        ])
        left_group, caption, right_group = document["content"]
        self.assertEqual([column["width"] for column in left_group["columns"]], [0.3, 0.7])
        self.assertEqual([column["align"] for column in left_group["columns"]], ["center", "left"])
        self.assertEqual([column["valign"] for column in left_group["columns"]], ["top", "bottom"])
        self.assertEqual([column["width"] for column in right_group["columns"]], [0.4, 0.6])
        self.assertEqual(visible_text(left_group), "Left captionRight caption")
        self.assertEqual(visible_text(caption), "Intervening caption stays separate.")
        self.assertEqual(visible_text(right_group), "Third captionFourth caption")
        self.assertEqual(validate(document), [])

        html = block_html(document["content"], figures={})
        self.assertNotIn(r"\hfill", html)
        self.assertIn("Intervening caption stays separate.", html)
        word = Document()
        add_blocks(word, document["content"], figures={})
        self.assertEqual(len(word.tables), 2)
        self.assertIn("Intervening caption stays separate.", "\n".join(p.text for p in word.paragraphs))

        blank_source = (
            r"\begin{minipage}{.5\textwidth}Top\end{minipage}"
            + "\n\n"
            + r"\hfill"
            + "\n\n"
            + r"\begin{minipage}{.5\textwidth}Bottom\end{minipage}"
        )
        blank_doc, _ = read_field(blank_source)
        self.assertEqual([block["type"] for block in blank_doc["content"]], [
            "columns", "paragraph", "columns",
        ])
        self.assertEqual([len(block["columns"]) for block in (blank_doc["content"][0], blank_doc["content"][2])], [1, 1])
        self.assertIn(r"\hfill", visible_text(blank_doc["content"][1]))

        prose_hfill, _ = read_field(r"Before \hfill after")
        self.assertIn(r"\hfill", visible_text(prose_hfill))

        comment_bridge, _ = read_field(
            r"\begin{minipage}{.5\textwidth}A\end{minipage}% comment"
            + "\n"
            + r"\begin{minipage}{.5\textwidth}B\end{minipage}"
        )
        self.assertEqual([block["type"] for block in comment_bridge["content"]], ["columns"])
        self.assertEqual(len(comment_bridge["content"][0]["columns"]), 2)

        blank_bridge, _ = read_field(
            r"\begin{minipage}{.5\textwidth}A\end{minipage}% comment"
            + "\n\n"
            + r"\begin{minipage}{.5\textwidth}B\end{minipage}"
        )
        self.assertEqual(
            [block["type"] for block in blank_bridge["content"]], ["columns", "columns"],
            "a physical blank line separates minipage groups even after a comment",
        )
        self.assertEqual([len(block["columns"]) for block in blank_bridge["content"]], [1, 1])

    def test_nested_marks_escaped_braces_and_text_dots_leave_math_dots_intact(self):
        source = (
            r"{trong xilanh ($p$)} Before {\textbf{bold} tail} "
            r"{Lần đo} {outer {nested {group}}} "
            r"\textbf{bold \textit{nested \{literal\}} tail} \dots ... $x \dots y$"
        )
        document, _ = read_field(source)

        text_nodes = nodes(document, "text")
        self.assertIn("trong xilanh (", visible_text(document))
        self.assertIn(") Before bold tail", visible_text(document))
        self.assertIn("Lần đo", visible_text(document))
        self.assertIn("outer nested group", visible_text(document))
        self.assertIn("bold nested {literal} tail … ...", visible_text(document))
        nested = next(node for node in text_nodes if node.get("marks") == ["bold", "italic"])
        self.assertEqual(nested.get("marks"), ["bold", "italic"])
        bold = next(node for node in text_nodes if node["text"] == "bold")
        self.assertEqual(bold.get("marks"), ["bold"])
        self.assertEqual([node["tex"] for node in nodes(document, "math")], ["p", r"x \dots y"])
        self.assertNotIn(r"\dots", "".join(node["text"] for node in text_nodes))
        self.assertEqual(validate(document), [])

        html = block_html(document["content"], figures={})
        self.assertIn("bold", html)
        self.assertIn("{literal}", html)
        self.assertIn("… ...", html)
        self.assertIn(r"x \dots y", html)

        commented, _ = read_field("Before % comment before formula\n$x+1$ after")
        self.assertEqual([node["tex"] for node in nodes(commented, "math")], ["x+1"])
        self.assertIn("Before", visible_text(commented))
        self.assertIn("after", visible_text(commented))

        grouped_break, _ = read_field(r"{before\\middle $x$ \textbf{bold} tail}")
        grouped_inline = nodes(grouped_break, "paragraph")[0]["content"]
        self.assertEqual(
            [node["type"] for node in grouped_inline],
            ["text", "hard_break", "text", "math", "text", "text"],
        )
        self.assertEqual(visible_text(grouped_break), "beforemiddle bold tail")
        self.assertNotIn("{", visible_text(grouped_break))
        self.assertNotIn("}", visible_text(grouped_break))
        self.assertEqual([node["tex"] for node in nodes(grouped_break, "math")], ["x"])
        self.assertTrue(any(
            node.get("text") == "bold" and node.get("marks") == ["bold"]
            for node in nodes(grouped_break, "text")
        ), "style marks must remain attached after splitting the group at a hard break")

    def test_optional_break_and_table_row_spacing_are_retained_without_text_leakage(self):
        prose, _ = read_field(r"First line\\[-0.5ex]Second line")
        inline = nodes(prose, "paragraph")[0]["content"]
        self.assertEqual([node["type"] for node in inline], ["text", "hard_break", "text"])
        self.assertEqual(inline[1]["spacing_after"]["tex"], "-0.5ex")
        self.assertEqual("".join(node.get("text", "") for node in inline), "First lineSecond line")
        self.assertNotIn("0.5ex", visible_text(prose))

        table_doc, _ = read_field(
            r"\begin{tabular}{cc}A & B \\[-0.5ex] C & D \\\end{tabular}"
        )
        table = nodes(table_doc, "table")[0]
        self.assertEqual(len(table["rows"]), 2)
        self.assertEqual(table["tex_spacing"]["row_gaps"][0]["tex"], "-0.5ex")
        self.assertIsNone(table["tex_spacing"]["row_gaps"][1])
        self.assertEqual(
            [visible_text(cell["content"]) for row in table["rows"] for cell in row],
            ["A", "B", "C", "D"],
        )
        self.assertNotIn("0.5ex", visible_text(table))
        self.assertEqual(validate(table_doc), [])

        with self.assertRaises(BadSource):
            read_field(r"\begin{tabular}{cc}A & B \\[Note] C & D \\\end{tabular}")
        next_row, _ = read_field(
            r"\begin{tabular}{cc}A & B \\" + "\n" + r"[Note] C & D \\\end{tabular}"
        )
        self.assertEqual(
            [visible_text(cell["content"]) for cell in nodes(next_row, "table")[0]["rows"][1]],
            ["[Note] C", "D"],
            "bracket text on the next source line belongs to the next row, not spacing",
        )

    def test_scoped_footnotesize_and_tabcolsep_are_retained_without_swallowing_content(self):
        source = (
            r"Before {\footnotesize small text} after. "
            r"\setlength{\tabcolsep}{4pt} "
            r"keep this. "
            r"\begin{tabular}{cc}A & B \\\end{tabular} Tail."
        )
        document, _ = read_field(source)

        text = visible_text(document)
        self.assertIn("Before", text)
        self.assertIn("small text", text)
        self.assertIn("after.", text)
        self.assertIn("keep this.", text)
        small_text = next(node for node in nodes(document, "text") if "small text" in node["text"])
        self.assertEqual(small_text.get("font_size"), {
            "name": "footnotesize", "profile": "examforge-article12-v1",
        })
        self.assertNotIn(r"\footnotesize", repr(document))
        self.assertNotIn(r"\tabcolsep", repr(document))
        tables = nodes(document, "table")
        self.assertEqual(len(tables), 1)
        self.assertEqual([visible_text(cell["content"]) for cell in tables[0]["rows"][0]], ["A", "B"])
        self.assertIn("Tail.", text)
        self.assertEqual(validate(document), [])

        paragraph_only = {
            "type": "doc",
            "content": [block for block in document["content"] if block["type"] != "table"],
        }
        html = block_html(paragraph_only["content"], figures={})
        self.assertIn("font-size:10pt", html)
        self.assertNotIn(r"\tabcolsep", html)
        word = Document()
        add_blocks(word, paragraph_only["content"], figures={})
        self.assertEqual(len(word.tables), 0)
        self.assertIn("small text", "\n".join(p.text for p in word.paragraphs))

        spacing_only, _ = read_field(
            r"\setlength{\tabcolsep}{4pt}\begin{tabular}{cc}A & B \\\end{tabular}"
        )
        spacing_html = block_html(spacing_only["content"], figures={})
        self.assertIn("padding-left:", spacing_html)
        self.assertIn("padding-right:", spacing_html)
        spacing_word = Document()
        add_blocks(spacing_word, spacing_only["content"], figures={})
        left_margin = spacing_word.tables[0].cell(0, 0)._tc.tcPr.find(qn("w:tcMar")).find(qn("w:left"))
        self.assertEqual(int(left_margin.get(qn("w:w"))), 80)

        with self.assertRaises(BadSource):
            read_field(r"\setlength{\customskip}{3pt} keep this.")

    def test_presentation_groups_unwrap_around_text_and_tables_but_keep_unknown_arguments(self):
        caption, _ = read_field(
            r"\begin{minipage}{.4\textwidth}"
            r"{\footnotesize Hình 1. Caption}"
            r"\end{minipage}"
        )
        caption_text = visible_text(caption)
        self.assertEqual(caption_text, "Hình 1. Caption")
        self.assertFalse(caption_text.startswith(" "))

        paragraph, _ = read_field(r"\par {Lần đo}")
        paragraph_text = visible_text(paragraph)
        self.assertIn("Lần đo", paragraph_text)
        self.assertNotIn("{Lần đo}", paragraph_text)

        grouped_table, _ = read_field(
            r"\centering {\setlength{\tabcolsep}{4pt}"
            r"\begin{tabular}{c}A\\\end{tabular}}"
        )
        self.assertEqual([block["type"] for block in grouped_table["content"]], ["table"])
        table = nodes(grouped_table, "table")[0]
        self.assertEqual(len(table["rows"]), 1)
        self.assertEqual(visible_text(table), "A")
        self.assertEqual(validate(grouped_table), [])

        unknown, _ = read_field(r"\customcmd{argument} \{literal\}")
        self.assertIn(r"\customcmd{argument}", visible_text(unknown))
        self.assertIn("{literal}", visible_text(unknown))

    def test_strict_reader_still_rejects_unrelated_unknown_commands(self):
        with self.assertRaises(UnknownCommand):
            read_tex_block(r"\begin{ex}visible \unknownlayout{keep me}\end{ex}")

    def test_real_018_nested_table_keeps_borderless_outer_layout_and_grid_data_table(self):
        parsed = read_tex_file(str(ROOT / "test_latex" / "018.tex"), strict=False)
        tables = [table for group, _ in parsed for record in group
                  for field in ("content_doc", "solution_doc")
                  for table in nodes(record.get(field, {}), "table")]
        nested = nested_tables({"tables": tables})
        self.assertTrue(nested, "018 fixture should contain a nested layout/data table")
        self.assertTrue(any(
            table.get("borders") == "none"
            and any(child.get("type") == "table" and child.get("borders") == "grid"
                    for cell in table.get("rows", []) for row_cell in cell
                    for child in walk(row_cell.get("content", [])))
            for table in nested
        ), "a borderless outer layout table must not inherit the inner table's grid")


if __name__ == "__main__":
    unittest.main()
