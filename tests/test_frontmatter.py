from cps_harness import frontmatter


def test_round_trip_keeps_meta_and_body():
    text = "---\nname: x\ntools: [Read]\n---\nBody line.\n"
    meta, body = frontmatter.split(text)
    assert meta == {"name": "x", "tools": ["Read"]}
    assert body == "Body line.\n"
    assert frontmatter.split(frontmatter.join(meta, body)) == (meta, body)


def test_text_without_frontmatter_is_all_body():
    assert frontmatter.split("# Title\n") == ({}, "# Title\n")
