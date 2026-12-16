def test_ago_reads_like_a_person_would_say_it():
    from dayfile.web.present import ago

    now = "2026-11-12T12:00:00Z"
    cases = {
        "2026-11-12T11:59:40Z": "just now",
        "2026-11-12T11:40:00Z": "20 min ago",
        "2026-11-12T09:00:00Z": "3 h ago",
        "2026-11-11T09:00:00Z": "yesterday",
        "2026-11-07T09:00:00Z": "5 d ago",
        "2026-09-01T09:00:00Z": "2026-09-01",
    }
    for stored, shown in cases.items():
        assert ago(stored, now) == shown
    assert ago("not a time", now) == "not a time"


def html(text):
    """Render Markdown without the line breaks between blocks."""
    from dayfile.web.present import markdown

    return str(markdown(text)).replace("\n", "")


def test_markdown_renders_the_usual_blocks():
    out = html("# T\n\nA **b** and *i* ~~s~~ `c<d>`\n\n- x\n- y\n\n1. p\n\n2. q\n\n> quote\n\n---")
    assert "<h3>T</h3>" in out and "<strong>b</strong>" in out and "<em>i</em>" in out
    assert "<s>s</s>" in out and "<code>c&lt;d&gt;</code>" in out
    assert "<ul><li>x</li><li>y</li></ul>" in out and out.count("<ol>") == 1
    assert "<blockquote><p>quote</p></blockquote>" in out and "<hr" in out
    assert html("```\nraw <b>\n```") == "<pre><code>raw &lt;b&gt;</code></pre>"
    assert html("one\ntwo") == "<p>one<br />two</p>"
    assert html("## Two") == "<h4>Two</h4>" and html("###### Six") == "<h6>Six</h6>"
    assert html("#nospace") == "<p>#nospace</p>"
    assert html("") == "" and html(None) == ""


def test_markdown_renders_what_the_old_renderer_got_wrong():
    assert html("- a\n  - b\n- c") == "<ul><li>a<ul><li>b</li></ul></li><li>c</li></ul>"
    assert html("- a\n  more\n- b") == "<ul><li>a<br />more</li><li>b</li></ul>"
    assert 'href="https://x.example/A_(b)"' in html("[w](https://x.example/A_(b))")
    assert "><code>x</code></a>" in html("[`x`](https://x.example)")


def test_markdown_leaves_plain_text_alone():
    assert html("Thanks\n--\nSam") == "<p>Thanks<br />--<br />Sam</p>"
    assert "<pre" not in html("    indented")
    assert "[x]: https://x.example" in html("[x]: https://x.example")


def test_markdown_cannot_add_markup_or_unsafe_links():
    out = html("<script>alert(1)</script> <img src=x onerror=y>\n\n<div onclick=x>\n\n<b>")
    assert not any(tag in out for tag in ("<script", "<img", "<div", "<b>"))
    assert "&lt;script&gt;" in out
    assert "<img" not in html("![a](https://x.example/track.png)")
    good = html('[ok](https://x.example/?a=1&b=2 "t")')
    assert 'href="https://x.example/?a=1&amp;b=2"' in good
    assert 'rel="noopener noreferrer nofollow"' in good
    assert 'rel="noopener' in html("<https://x.example>")
    for bad in (
        "[x](javascript:alert(1))",
        "[x](JaVaScRiPt:alert(1))",
        "[x](javascript&#58;alert(1))",
        "[x](data:text/html,hi)",
        "[x](vbscript:a)",
        "[x](file:///etc/passwd)",
        "[x](//evil.example)",
        "[x](/log)",
        "<javascript:alert(1)>",
    ):
        assert "<a " not in html(bad), bad
    assert 'onclick="' not in html('```" onclick="x\na\n```')


def test_markdown_renders_tables_with_bold_and_links():
    out = html(
        "Intro\n\n| Name | Oct | Mid |\n|---|---:|:-:|\n"
        "| **All** | [src](https://x.example/) | a\\|b |\n| short |\n\nafter"
    )
    assert '<div class="table-wrap"' in out and out.endswith("</table></div><p>after</p>")
    assert '<th>Name</th><th class="ta-right">Oct</th><th class="ta-center">Mid</th>' in out
    assert "<td><strong>All</strong></td>" in out and "style=" not in out
    assert '<td class="ta-right"><a href="https://x.example/" rel=' in out
    assert '<td class="ta-center">a|b</td>' in out and "<td>short</td>" in out
    assert "<table>" in html("Intro\n| a | b |\n|---|---|\n| 1 | 2 |")


def test_markdown_tables_are_escaped_and_only_made_from_real_tables():
    out = html("| <script>x</script> |\n|---|\n| [a](javascript:alert(1)) <img src=x> |")
    assert "<script" not in out and "<img" not in out and "<a " not in out
    assert "&lt;script&gt;" in out and "<table>" in out
    for text in ("a | b", "a | b\nc | d", "| a | b |\n|---|", "```\n|a|\n|-|\n```"):
        assert "<table" not in html(text)


def test_markdown_wide_table_with_short_rows_stays_small():
    text = "|a" * 500 + "|\n" + "|-" * 500 + "|\n" + "|x\n" * 5000
    assert len(html(text)) < 20 * len(text)


def test_markdown_survives_nul_characters():
    assert "\x00" not in html("a\x007\x00b")


def test_markdown_stays_fast_on_hostile_bodies():
    import time

    head = "|a" * 10 + "|\n" + "|-" * 10 + "|\n"
    bodies = ("|a\n", "|a|\n", "a|b\n", "|a|\n|-|\n", head, head + "|x\n" * 9, "[", ">", "*a ")
    for piece in bodies:
        body = (piece * 20000)[:20000]
        started = time.perf_counter()
        html(body)
        assert time.perf_counter() - started < 5, piece


GOOD_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10" width="10" height="10">'
    "<title>T</title><desc>Bars show things.</desc>"
    '<rect width="5" height="5" fill="#257de0"/></svg>'
)


def test_chart_image_accepts_a_small_plain_svg():
    import base64

    from dayfile.web.present import chart_image

    got = chart_image({"chart_svg": GOOD_SVG})
    assert got is not None and got["src"].startswith("data:image/svg+xml;base64,")
    assert base64.b64decode(got["src"].split(",", 1)[1]).decode() == GOOD_SVG
    assert got["alt"] == "Bars show things."
    no_desc = GOOD_SVG.replace("<desc>Bars show things.</desc>", "")
    assert chart_image({"chart_svg": no_desc})["alt"] == "Chart"


def test_chart_image_refuses_anything_that_is_not_a_plain_svg():
    from dayfile.web.present import chart_image

    xml_ns = 'xmlns="http://www.w3.org/2000/svg"'
    bad = [
        GOOD_SVG.replace("<rect", "<script>alert(1)</script><rect"),
        GOOD_SVG.replace("<svg ", '<svg onload="alert(1)" '),
        GOOD_SVG.replace("<rect", '<image href="https://example.com/x.png"/><rect'),
        GOOD_SVG.replace("<rect", '<use href="#a"/><rect'),
        GOOD_SVG.replace("<rect", "<foreignObject><p>x</p></foreignObject><rect"),
        GOOD_SVG.replace("<rect", "<style>rect{fill:red}</style><rect"),
        GOOD_SVG.replace('fill="#257de0"', 'fill="url(https://example.com/x)"'),
        GOOD_SVG.replace('fill="#257de0"', 'fill="javascript:alert(1)"'),
        f'<!DOCTYPE svg [<!ENTITY a "aaaa">]><svg {xml_ns}><title>&a;</title></svg>',
        f'<?xml version="1.0"?><svg {xml_ns}/>',
        GOOD_SVG.replace(xml_ns, ""),
        GOOD_SVG.replace("</svg>", ""),
        GOOD_SVG.replace("</svg>", "<!--" + "x" * 40_000 + "--></svg>"),
        GOOD_SVG.replace("<rect", "<rect\x00"),
        "<div>not an svg</div>",
        "",
        5,
    ]
    for svg in bad:
        assert chart_image({"chart_svg": svg}) is None, svg[:80]
    for payload in (None, [], "x", {}, {"chart_svg": None}, {"other": GOOD_SVG}):
        assert chart_image(payload) is None
