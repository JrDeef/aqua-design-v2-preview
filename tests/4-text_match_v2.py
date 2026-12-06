#!/usr/bin/env python3
"""Text-match comparison v2.

Two separate verdicts per pair, never mixed:
  1. RAW    - byte-for-byte / line-for-line comparison of the two files, no normalisation at all.
              The word EXACT is printed only when the raw files are identical.
  2. NORMALISED - a declared, printed normalisation is applied to both sides, then the full texts are
              compared in order with difflib; missing / extra / differing lines are listed.

Normalisation applied (declared, nothing else):
  - remove ARABIC TATWEEL U+0640
  - remove harakat U+0610..U+061A, U+064B..U+065F, U+0670
  - collapse runs of whitespace to one space, strip line ends
"""
import difflib
import hashlib
import sys
import unicodedata

def read(path):
    with open(path, "rb") as f:
        raw = f.read()
    return raw

def sha(b):
    return hashlib.sha256(b).hexdigest()

def norm_line(s):
    s = s.replace("\u0640", "")
    out = []
    for ch in s:
        cp = ord(ch)
        if 0x0610 <= cp <= 0x061A or 0x064B <= cp <= 0x065F or cp == 0x0670:
            continue
        out.append(ch)
    s = "".join(out)
    return " ".join(s.split())

def compare(name, truth_path, extracted_path):
    tb = read(truth_path)
    eb = read(extracted_path)
    print("=" * 78)
    print("PAIR: %s" % name)
    print("  truth     : %s  bytes=%d sha256=%s" % (truth_path, len(tb), sha(tb)))
    print("  extracted : %s  bytes=%d sha256=%s" % (extracted_path, len(eb), sha(eb)))

    # ---------- verdict 1: RAW ----------
    print("-- VERDICT 1: RAW (no normalisation) --")
    raw_equal = tb == eb
    print("  identical_bytes : %s" % ("YES" if raw_equal else "NO"))
    if raw_equal:
        print("  VERDICT: EXACT (raw files are byte-identical)")
    else:
        print("  VERDICT: NOT EXACT (raw files differ; this is the honest literal result)")
    tl = tb.decode("utf-8", "replace").split("\n")
    el = eb.decode("utf-8", "replace").split("\n")
    if tl and tl[-1] == "": tl = tl[:-1]
    if el and el[-1] == "": el = el[:-1]
    print("  raw_lines truth=%d extracted=%d" % (len(tl), len(el)))
    same_pos = sum(1 for a, b in zip(tl, el) if a == b)
    print("  raw_lines_identical_at_same_position : %d" % same_pos)
    diff = list(difflib.unified_diff(tl, el, fromfile="truth", tofile="extracted", lineterm="", n=0))
    if diff:
        print("  raw_unified_diff (first 40 lines):")
        for line in diff[:40]:
            print("   " + line)
        print("  raw_diff_lines_total : %d" % len(diff))

    # ---------- verdict 2: NORMALISED ----------
    print("-- VERDICT 2: NORMALISED (tatweel + harakat removed, whitespace collapsed) --")
    tn = [norm_line(x) for x in tl]
    en = [norm_line(x) for x in el]
    tn = [x for x in tn if x]
    en = [x for x in en if x]
    print("  normalised_lines truth=%d extracted=%d" % (len(tn), len(en)))
    sm = difflib.SequenceMatcher(a=tn, b=en, autojunk=False)
    equal = sum(b.size for b in sm.get_matching_blocks())
    print("  normalised_lines_matched_in_order : %d" % equal)
    missing = []
    extra = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag in ("replace", "delete"):
            missing.extend(tn[i1:i2])
        if tag in ("replace", "insert"):
            extra.extend(en[j1:j2])
    print("  missing_from_extracted (%d):" % len(missing))
    for line in missing[:20]:
        print("    - " + line)
    print("  extra_in_extracted (%d):" % len(extra))
    for line in extra[:20]:
        print("    + " + line)
    verdict = "IDENTICAL AFTER DECLARED NORMALISATION" if tn == en else "DIFFERENT AFTER DECLARED NORMALISATION"
    print("  VERDICT: %s" % verdict)
    print()
    return raw_equal, tn == en

if __name__ == "__main__":
    pairs = []
    args = sys.argv[1:]
    for i in range(0, len(args), 3):
        pairs.append((args[i], args[i + 1], args[i + 2]))
    for name, t, e in pairs:
        compare(name, t, e)
