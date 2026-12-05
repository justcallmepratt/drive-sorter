import contextlib, csv, io, json, os, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import drive_tool as d


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = d.main(list(argv))
    return rc, out.getvalue(), err.getvalue()


def f(i, name, path, md5=None, size=10, mime="application/pdf", mod="2026-01-01", **kw):
    return dict(id=str(i), name=name, path=path, md5Checksum=md5, size=size, mimeType=mime, modifiedTime=mod, **kw)


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.inv = os.path.join(self.d, "inv.jsonl")

    def write(self, rows):
        with open(self.inv, "w") as fh:
            fh.write("\n".join(json.dumps(r) for r in rows))

    def test_stem(self):
        self.assertEqual(d.stem("Copy of Report final v2 (1).docx"), ("report", "docx"))
        self.assertEqual(d.stem("Report.docx"), ("report", "docx"))
        self.assertEqual(d.stem("notes_2024-05-01.txt"), ("notes", "txt"))
        self.assertNotEqual(d.stem("Chapter 1.pdf")[0], d.stem("Chapter 12.pdf")[0])

    def test_dupes(self):
        self.write([
            f(1, "a.pdf", "70_School/CS", "m1"), f(2, "a (1).pdf", "99_Inbox", "m1"),           # exact; keep the filed one
            f(3, "a.pdf", "x", "m1", size=11),                                                    # same hash, other size: not exact
            f(4, "Essay.docx", "70_School", "m2", mod="2026-01-01"), f(5, "Essay final.docx", "70_School", "m3", mod="2026-02-01"),
            f(6, "Budget", "10_Finance", mime="application/vnd.google-apps.spreadsheet"),
            f(7, "Budget", "90_Archive", mime="application/vnd.google-apps.spreadsheet"),
            f(8, "empty", "x", "m9", size=0), f(9, "empty2", "y", "m9", size=0),                  # zero-byte files never cluster
        ])
        out = os.path.join(self.d, "dupes.csv")
        self.assertEqual(run("dupes", self.inv, "--out", out, "--inbox", "99_Inbox")[0], 0)
        rows = list(csv.DictReader(open(out)))
        exact = [r for r in rows if r["Kind"] == "exact"]
        self.assertEqual([(r["File id"], r["Suggested"]) for r in exact], [("1", "KEEP"), ("2", "review copy")])
        versions = [r for r in rows if r["Kind"] == "versions"]
        self.assertEqual([r["File id"] for r in versions], ["5", "4"])                           # newest version first
        self.assertEqual({r["Confidence"] for r in rows if r["Kind"] == "same-name-google-file"}, {"possible"})
        self.assertNotIn("8", [r["File id"] for r in rows])

    def test_folder_overlap(self):
        rows = [f(i, f"p{i}.jpg", "Photos/2019", f"h{i}") for i in range(6)] + \
               [f(10 + i, f"p{i}.jpg", "Backup/Phone", f"h{i}") for i in range(6)] + [f(30, "extra.jpg", "Backup/Phone", "hx")]
        ov = d.folder_overlap(rows)
        self.assertEqual(len(ov), 1)
        self.assertEqual((ov[0]["kind"], ov[0]["smaller"], ov[0]["larger"]), ("SUBSET", "Photos/2019", "Backup/Phone"))

    def test_classify_protects_sensitive_and_unmovable(self):
        rules = os.path.join(self.d, "rules.json")
        run("classify", "--rules", rules, "--init")
        self.write([
            f(1, "IMG_001.jpg", "99_Inbox", mime="image/jpeg"),
            f(2, "2025 W-2.pdf", "99_Inbox"),                                  # matches a rule but is sensitive
            f(3, "mystery.bin", "99_Inbox/Scans", mime="application/octet-stream"),
            f(4, "IMG_002.jpg", "99_Inbox", mime="image/jpeg", canMove=False),
            f(5, "IMG_003.jpg", "60_Reference", mime="image/jpeg"),           # not in an inbox folder: untouched
            f(6, "Hidden valley.jpg", "99_Inbox", mime="image/jpeg"),         # 'id' inside a word is not sensitive
        ])
        out = os.path.join(self.d, "plan.csv")
        self.assertEqual(run("classify", self.inv, "--rules", rules, "--out", out)[0], 0)
        rows = {r["File id"]: r for r in csv.DictReader(open(out))}
        self.assertEqual(rows["1"]["Decision"], "move (rule)")
        self.assertEqual(rows["6"]["Decision"], "move (rule)")
        self.assertIn("sensitive", rows["2"]["Reason"]); self.assertEqual(rows["2"]["To folder"], "")
        self.assertIn("no rule", rows["3"]["Reason"])
        self.assertIn("cannot move", rows["4"]["Reason"])
        self.assertNotIn("5", rows)

    def test_journal_and_undo(self):
        j = os.path.join(self.d, "j.jsonl")
        for st in ("planned", "done"):
            run("log", j, "--run", "r1", "--file", "A", "--name", "a.pdf", "--src", "99_Inbox", "--src-id", "F0", "--dst", "70_School", "--status", st)
        run("log", j, "--run", "r1", "--file", "B", "--name", "b.pdf", "--src", "99_Inbox", "--dst", "70_School/New", "--status", "planned", "--created-folder")
        rc, out, _ = run("summary", j, "--run", "r1")
        self.assertIn("planned but never confirmed", out)
        rc, out, _ = run("undo", j, "--run", "r1")
        plan = json.loads(out)
        self.assertEqual([m["file"] for m in plan["moves"]], ["A"])
        self.assertEqual(plan["moves"][0]["move_back_to_id"], "F0")
        self.assertEqual(plan["folders_created_by_run"], ["70_School/New"])


if __name__ == "__main__":
    unittest.main()
