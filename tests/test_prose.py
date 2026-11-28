from canvas_mcp._prose import excerpt, prose


def test_links_lists_and_headings_survive():
    html = (
        "<h2>Week&nbsp;1</h2><p>Read <a href='/courses/101/files/501'>the slides</a>"
        " first.</p><ul><li>One</li><li>Two<ul><li>Nested</li></ul></li></ul>"
    )
    assert prose(html) == (
        "Week 1\n\nRead the slides (/courses/101/files/501) first.\n\n"
        "- One\n- Two\n  - Nested"
    )


def test_table_rows_stay_on_one_line():
    html = (
        "<table><tr><th>Date</th><th>Topic</th></tr>"
        "<tr><td>Dec 3</td><td>Exam <b>review</b></td></tr></table>"
    )
    assert prose(html) == "Date | Topic\nDec 3 | Exam review"


def test_scripts_and_styles_are_dropped():
    html = "<style>p{color:red}</style><p>Kept</p><script>alert('x')</script>"
    assert prose(html) == "Kept"


def test_images_keep_their_description_and_nothing_becomes_empty():
    assert prose('<p><img src="x.png" alt="Figure 1"></p>') == "[image: Figure 1]"
    assert prose(None) == ""


def test_excerpt_reports_what_is_left():
    assert excerpt("abcdefghij", 0, 4) == ("abcd", 6)
    assert excerpt("abcdefghij", 8, 4) == ("ij", 0)
