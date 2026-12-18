"""md_inline escapes every Markdown structure. Moved from tests/unit/test_codex_review4_batch_b.py."""

from __future__ import annotations

import pytest

STRUCTURAL_INPUTS = [
    "---", "----------", "- - -", "***", "* * *", "___", "_ _ _", "===", "=", "-", "--", "+", "+ item", "- item",
    "* item", "1. item", "1) item", "12. item", "# heading", "###### h6", "> quote", ">quote", "| a | b |",
    "|---|---|", ":---:", "<div>x</div>", "<!-- c -->", "<script>alert(1)</script>", "```", "~~~", "    code",
    "\tcode", "[ref]: http://x", "![img](http://x)", "[l](javascript:alert(1))", "Term\n: definition",
    "line1\n---", "line1\n===", "\n\n---\n\n", "a\n\n- b", "-5 degrees", "+1 vote", "=== title ===",
    "---\ntitle: x\n---", "<https://example.com>", "&amp; &lt;", "\\", "\\---",
]


class TestNo14_MarkdownSafeEscapesEveryStructure:
    @pytest.mark.parametrize("text", STRUCTURAL_INPUTS)
    def test_a_line_rendered_after_other_text_stays_a_plain_paragraph(self, text):
        import markdown_it
        from toolkit.safemd.markdown_safe import md_inline
        out = md_inline(text)
        assert "\n" not in out
        tokens = markdown_it.MarkdownIt("commonmark").enable("table").parse("**Source:** x\n" + out + "\n")
        kinds = {t.type for t in tokens}
        assert kinds <= {"paragraph_open", "paragraph_close", "inline"}, (text, out, sorted(kinds))
        inline = [t for t in tokens if t.type == "inline"][0]
        assert all(c.type in ("text", "softbreak", "strong_open", "strong_close", "code_inline", "entity", "text_special")
                   for c in inline.children), (text, out, [c.type for c in inline.children])

    @pytest.mark.parametrize("text", STRUCTURAL_INPUTS)
    def test_the_line_alone_is_a_plain_paragraph_too(self, text):
        import markdown_it
        from toolkit.safemd.markdown_safe import md_inline
        out = md_inline(text)
        kinds = {t.type for t in markdown_it.MarkdownIt("commonmark").enable("table").parse(out + "\n")}
        assert kinds <= {"paragraph_open", "paragraph_close", "inline"}, (text, out, sorted(kinds))

    @pytest.mark.parametrize("text", STRUCTURAL_INPUTS)
    def test_without_a_renderer_no_line_starts_a_block(self, text):
        import re
        from toolkit.safemd.markdown_safe import md_inline
        out = md_inline(text)
        for pattern in (r"^\s{0,3}([-+*]|\d+[.)])(\s|$)", r"^\s{0,3}(=+|-+)\s*$", r"^\s{0,3}([-*_]\s*){3,}$",
                        r"^\s{0,3}#", r"^\s{0,3}>", r"^\s{0,3}(```|~~~)", r"^\s{0,3}<", r"^\s{0,3}\|",
                        r"^\s{0,3}\[[^\]]*\]:", r"^ {4}", r"^\s{0,3}:"):
            assert not re.match(pattern, out), (text, out, pattern)

    def test_the_visible_text_survives(self):
        from toolkit.safemd.markdown_safe import md_inline
        assert md_inline("-5 degrees").replace("\\", "") == "-5 degrees"
        assert md_inline("Plain title") == "Plain title"
