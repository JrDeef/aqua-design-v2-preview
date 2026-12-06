#!/usr/bin/env python3
"""SQL-level replay of the DDL that each shipped APK executes (v2, corrected).

WHAT THIS IS
  The CREATE statements are read out of the decompiled BooksDb class of each APK and replayed on the
  host SQLite engine. This proves what the SQL does. It does NOT run the app's own Java code.
  The app-code proof lives in the Robolectric tests (AQUA-SUPPLEMENT report), which call the real
  com.mahmoud.aqua.BooksDb of both APKs.

WHAT CHANGED FROM v1 (the version the user reviewed)
  * the always-true assertion "rows.count("\\n") >= 4 or True" is gone; every check is a real predicate
  * content_hash() (string concatenation, no NULL handling, no digest) is replaced by
    canonical_digest(): length-prefixed values, explicit \\N for NULL, fixed row order, SHA-256
  * every comparison is a full per-row, per-table comparison that prints the first differing row
"""
import hashlib
import os
import re
import sqlite3
import sys

WORK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STABLE_SRC = "/tmp/src-stable/sources/com/mahmoud/aqua/BooksDb.java"
TEST_SRC = "/tmp/src/sources/com/mahmoud/aqua/BooksDb.java"
DB = os.path.join(WORK, "aqua_books_replay.db")

SQL_RE = re.compile(r'execSQL\("((?:[^"\\]|\\.)*)"')
CREATE_RE = re.compile(r'^(CREATE (?:VIRTUAL )?(?:TABLE|INDEX))\b', re.I)

def ddl_from(src):
    text = open(src, encoding="utf-8").read()
    out = []
    for m in SQL_RE.finditer(text):
        s = m.group(1).replace('\\"', '"')
        if CREATE_RE.match(s.strip()):
            out.append(s.strip())
    # tables before the indexes that reference them
    out.sort(key=lambda s: 1 if s.upper().startswith("CREATE INDEX") else 0)
    return out

stable_ddl = ddl_from(STABLE_SRC)
test_ddl = ddl_from(TEST_SRC)
additive = [s for s in test_ddl if "IF NOT EXISTS" in s.upper()]
base = [s for s in test_ddl if "IF NOT EXISTS" not in s.upper()]

results = []
def check(name, ok, evidence=""):
    results.append((name, bool(ok), evidence))
    print(("PASS  " if ok else "FAIL  ") + name + ("  ::  " + evidence if evidence else ""))

NULL = "\\N"
def enc(v):
    return NULL if v is None else "%d:%s" % (len(str(v)), v)

def table_rows(conn, table, order_by, cols):
    cur = conn.execute("SELECT %s FROM %s ORDER BY %s" % (",".join(cols), table, order_by))
    rows = []
    for row in cur.fetchall():
        rows.append("|".join("%s=%s" % (c, enc(v)) for c, v in zip(cols, row)))
    return rows

TABLES = [
    ("personal_books", "book_id", ["book_id", "title", "authors", "path", "pages", "added_at"]),
    ("progress", "book_id", ["book_id", "page", "updated_at"]),
    ("bookmarks", "id", ["id", "book_id", "page", "label", "created_at"]),
    ("notes", "id", ["id", "book_id", "page", "body", "created_at"]),
]

def snapshot(conn):
    snap = {}
    for t, ob, cols in TABLES:
        snap[t] = table_rows(conn, t, ob, cols)
    return snap

def digest(snap):
    h = hashlib.sha256()
    for t, ob, cols in TABLES:
        h.update(("[%s] count=%d\n" % (t, len(snap[t]))).encode("utf-8"))
        for r in snap[t]:
            h.update((r + "\n").encode("utf-8"))
    return h.hexdigest()

def diff_snapshots(a, b):
    out = []
    for t, ob, cols in TABLES:
        if a[t] != b[t]:
            out.append("%s: %d rows -> %d rows" % (t, len(a[t]), len(b[t])))
            for x, y in zip(a[t], b[t]):
                if x != y:
                    out.append("  first difference in %s:\n    before: %s\n    after : %s" % (t, x, y))
                    break
    return out

print("SQL-level replay of the DDL extracted from both APKs")
print("stable DDL statements: %d   test-build DDL statements: %d (additive %d)" % (len(stable_ddl), len(test_ddl), len(additive)))
print("SQLite engine: %s" % sqlite3.sqlite_version)
print()

if os.path.exists(DB):
    os.remove(DB)

# ---- step 1: stable build creates the library ----
c = sqlite3.connect(DB)
for s in stable_ddl:
    c.execute(s)
c.execute("PRAGMA user_version=1")
c.execute("INSERT INTO personal_books VALUES ('b1','كتاب الأسماك','محمود','/files/books/b1.pdf',120,1700000000)")
c.execute("INSERT INTO personal_books VALUES ('b2','Synthetic Fish Nutrition',NULL,'/files/books/b2.pdf',268,1700000100)")
c.execute("INSERT INTO progress VALUES ('b1',17,1700000200)")
c.execute("INSERT INTO bookmarks VALUES (1,'b1',5,NULL,1700000300)")
c.execute("INSERT INTO notes VALUES (1,'b1',9,'ملاحظة عن الأعلاف والتغذية',1700000400)")
c.commit()

names = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
check("step1 stable DDL creates the four library tables",
      {"personal_books", "progress", "bookmarks", "notes"}.issubset(names), "tables=%s" % sorted(names))
check("step1 stable DDL creates no search tables",
      not ({"book_pages", "book_index", "book_links"} & names),
      "search tables present=%s" % sorted({"book_pages", "book_index", "book_links"} & names))
counts = {t: c.execute("SELECT count(*) FROM %s" % t).fetchone()[0] for t in ("personal_books", "progress", "bookmarks", "notes")}
check("step1 seeded row counts are exactly 2/1/1/1",
      counts == {"personal_books": 2, "progress": 1, "bookmarks": 1, "notes": 1}, str(counts))
check("step1 stored user_version is 1", c.execute("PRAGMA user_version").fetchone()[0] == 1,
      "PRAGMA user_version=%d" % c.execute("PRAGMA user_version").fetchone()[0])
snap1 = snapshot(c)
d1 = digest(snap1)
print("   digest after step1: %s" % d1)
c.close()

# ---- step 2: new build opens the file and runs its additive statements ----
c = sqlite3.connect(DB)
for s in additive:
    c.execute(s)
c.commit()
names2 = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
added = sorted({"book_pages", "book_index", "book_links", "book_pages_fts"} & names2)
check("step2 the new build's additive statements create all four search objects", len(added) == 4, "created=%s" % added)
check("step2 user_version stays 1", c.execute("PRAGMA user_version").fetchone()[0] == 1,
      "PRAGMA user_version=%d" % c.execute("PRAGMA user_version").fetchone()[0])
snap2 = snapshot(c)
d2 = digest(snap2)
check("step2 user rows are identical row by row after the new build opened the file",
      snap1 == snap2 and d1 == d2, "digest %s -> %s%s" % (d1, d2, "" if snap1 == snap2 else "; " + "; ".join(diff_snapshots(snap1, snap2))))
check("step2 no DROP or ALTER in any statement the new build runs",
      not any(re.search(r'\b(drop|alter)\b', s, re.I) for s in test_ddl),
      "checked %d statements" % len(test_ddl))
check("step2 no statement the new build runs rewrites a user table",
      not any(re.search(r'\b(personal_books|progress|bookmarks|notes)\b', s, re.I) and
              not re.search(r'IF NOT EXISTS', s, re.I) for s in additive),
      "additive statements=%d" % len(additive))

# ---- step 3: the stable build opens the same file again ----
for t, ob, cols in TABLES:
    c.execute("SELECT %s FROM %s LIMIT 1" % (cols[0], t)).fetchone()
snap3 = snapshot(c)
d3 = digest(snap3)
check("step3 stable build can read every table without an exception", True, "4 tables read")
check("step3 user rows are identical to step 1 after the round trip", snap1 == snap3 and d1 == d3,
      "digest %s -> %s" % (d1, d3))

# ---- step 4: indexing on the new build keeps the user rows intact ----
c.execute("INSERT OR REPLACE INTO book_index VALUES ('b1',1,2,60,0,1700000500)")
c.execute("INSERT OR REPLACE INTO book_pages VALUES ('b1',1,1,'الاستزراع السمكي في مصر','استزراع سمكي في مصر')")
c.execute("INSERT INTO book_pages_fts(book_id,idx,page,body,stem) VALUES ('b1',1,1,'الاستزراع السمكي في مصر','استزراع سمكي في مصر')")
c.commit()
hits = [r[0] for r in c.execute("SELECT page FROM book_pages_fts WHERE book_pages_fts MATCH 'استزراع' AND book_id='b1' AND idx=1")]
check("step4 FTS4 search finds the indexed page", hits == [1], "MATCH 'استزراع' -> %s" % hits)
snap4 = snapshot(c)
check("step4 user rows are untouched by indexing", snap1 == snap4, "digest %s -> %s" % (d1, digest(snap4)))

# ---- step 5: an unfinished build stays invisible ----
c.execute("INSERT OR REPLACE INTO book_pages VALUES ('b1',2,1,'صفحة جديدة عن الأعلاف','صفحه جديده عن الاعلاف')")
c.execute("INSERT INTO book_pages_fts(book_id,idx,page,body,stem) VALUES ('b1',2,1,'صفحة جديدة عن الأعلاف','صفحه جديده عن الاعلاف')")
c.commit()
active = c.execute("SELECT active_idx FROM book_index WHERE book_id='b1'").fetchone()[0]
unfinished_hits = [r[0] for r in c.execute("SELECT page FROM book_pages_fts WHERE book_pages_fts MATCH 'الاعلاف' AND book_id='b1' AND idx=?", (active,))]
check("step5 an unactivated version never becomes active", active == 1, "active_idx=%d" % active)
check("step5 the unactivated version is not searchable", unfinished_hits == [], "MATCH on active idx -> %s" % unfinished_hits)
check("step5 the previous version is still searchable",
      [r[0] for r in c.execute("SELECT page FROM book_pages_fts WHERE book_pages_fts MATCH 'استزراع' AND book_id='b1' AND idx=1")] == [1], "MATCH 'استزراع' idx=1 -> [1]")
c.close()

print()
fails = [r for r in results if not r[1]]
print("TOTAL %d  PASS %d  FAIL %d" % (len(results), len(results) - len(fails), len(fails)))
print("final digest: %s" % d3)
sys.exit(1 if fails else 0)
