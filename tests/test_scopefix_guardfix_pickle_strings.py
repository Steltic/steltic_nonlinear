"""guardfix (2026-12-12, user fix authority via Admin): the offload privacy guard scans the decoded strings inside a
pickle (opcode stream, never unpickled) instead of the raw bytes as one latin-1 text. Ex8: the aggregation upload of
nlrha/records/r1.pkl was blocked because a framing byte 0xA9 ("©" in latin-1) preceded the tool's own hinge note
"MINOR (y) axis: Mpcey = ... (AISC"."""
import pickle
import pickletools

import pytest

from offload_fakes.helpers import neutral_kill_switch, no_network  # noqa: F401
from snl.offload import privacy as PV

NOTE = "MINOR (y) axis: Mpcey = 6096 k-in (AISC 360-22 H1 interaction, tool note)"


def _pickle_with_a9_framing():
    """A record-like pickle whose binary framing carries byte 0xA9 right before the hinge-note string: the note is
    BINUNICODE (length 0x14a = 330 bytes) and the preceding BINPUT memo index is 0xA9."""
    obj = {"padding": list(range(200)), "note": NOTE + " " * (330 - len(NOTE))}
    data = pickle.dumps(obj, protocol=4)
    # rebuild with an explicit memo index 0xA9 before the note: find the BINUNICODE of the note
    i = data.index(NOTE.encode())
    assert data[i - 5:i - 4] == b"X"                                # BINUNICODE opcode, 4-byte length
    framed = data[:i - 5] + b"q\xa9" + data[i - 5:]                  # BINPUT 0xA9 -- a valid opcode, then the string
    return framed


def test_binary_framing_byte_a9_next_to_tool_note_passes(tmp_path):
    data = _pickle_with_a9_framing()
    assert b"q\xa9X" in data                                          # 0xA9 framing byte right before the note string
    # the earlier whole-bytes scan would have blocked it
    assert PV._scan_text(data.decode("latin-1"), []) is not None
    list(pickletools.genops(data))                                    # a valid opcode stream
    p = tmp_path / "r1.pkl"; p.write_bytes(data)
    out, info = PV.prepare_file(p, "nlrha/records/r1.pkl")
    assert out == data and "not unpickled" in info["scan"]


@pytest.mark.parametrize("payload, why", [
    ({"note": "Copyright 2022 American Institute of Steel Construction, all rights reserved"}, "copyright"),
    ({"note": "© AISC 2022"}, "copyright"),
    ({"x": "single-user licence -- no further reproduction"}, "licence"),
    ({"hit": '{"corpus": "specification", "section": "F2"}'}, "specification-labelled"),
    ({"verbatim": "cell text"}, "verbatim"),
    ({"blob": "Copyright 2022 American Society of Civil Engineers".encode("latin-1")}, "copyright"),   # text in a bytes object
])
def test_real_text_inside_pickle_strings_is_blocked(tmp_path, payload, why):
    p = tmp_path / "r2.pkl"; p.write_bytes(pickle.dumps(payload, protocol=4))
    with pytest.raises(PV.PrivacyBlocked, match=why):
        PV.prepare_file(p, "nlrha/records/r2.pkl")


def test_denylist_applies_to_pickle_strings(tmp_path):
    import re
    p = tmp_path / "r3.pkl"; p.write_bytes(pickle.dumps({"n": "project codename Falcon"}, protocol=4))
    with pytest.raises(PV.PrivacyBlocked, match="offload_denylist"):
        PV.prepare_file(p, "nlrha/records/r3.pkl", [re.compile("falcon", re.I)])


def test_unparseable_pickle_is_blocked(tmp_path):
    p = tmp_path / "r4.pkl"; p.write_bytes(pickle.dumps({"a": "b" * 50}, protocol=4)[:-20])
    with pytest.raises(PV.PrivacyBlocked, match="cannot be parsed"):
        PV.prepare_file(p, "nlrha/records/r4.pkl")


@pytest.mark.parametrize("rel, content, blocked", [
    ("note.md", "Copyright 2022 American Institute of Steel Construction".encode(), True),
    ("note.txt", ("x \xa9 2022 AISC").encode("utf-8"), True),                 # a real © in text: still blocked
    ("readme.md", NOTE.encode(), False),
    ("cfg.py", b"# design notes\nFy = 50\n", False),
])
def test_text_files_unchanged(tmp_path, rel, content, blocked):
    p = tmp_path / rel; p.write_bytes(content)
    if blocked:
        with pytest.raises(PV.PrivacyBlocked, match="copyright"):
            PV.prepare_file(p, rel)
    else:
        assert PV.prepare_file(p, rel)[0] == content
