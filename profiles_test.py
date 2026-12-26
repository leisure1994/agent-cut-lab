import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from profiles import CONTRACTS, contract, review, tone_digest

def plan(kind):
    return {"kind":kind,"phase":"preview","fps":"24000/1001","frames":48,
            "project_id":"fixture",
            "segments":[{"id":"s","start":0,"end":48,"purpose":"The scene turns."}]}
def film():
    p = plan("film")
    p.update(phase="delivery",tone={"revision":"7","preview":"asset:stable-v7",
                                     "decision":"Delay the reveal until the reaction."})
    return p
def approval(p):
    return {"project_id":p["project_id"],"approved":True,"tone_sha256":tone_digest(p["tone"])}

class Profiles(unittest.TestCase):
    def test_contracts_independent(self):
        for kind in CONTRACTS:
            with self.subTest(kind=kind):
                c=contract(kind); r=review(plan(kind))
                self.assertTrue(r["ok"])
                self.assertEqual([x["rule"] for x in c["checks"]],[x["rule"] for x in r["advice"]])
                self.assertTrue(all(x["status"]=="unreviewed" for x in r["advice"]))

    def test_valid_evidence_and_override(self):
        p=plan("trailer")
        p.update(evidence=[{"rule":"promise","segment":"s","why":"Reaction sets the expectation."}],
                 overrides=[{"rule":"escalation","why":"Silence undercuts rhythm to avoid selling an action film."}])
        r=review(p); self.assertTrue(r["ok"])
        v={a["rule"]:a for a in r["advice"]}
        self.assertEqual(v["promise"]["status"],"documented")
        self.assertEqual(v["escalation"]["status"],"override")
        self.assertIn("Silence",v["escalation"]["overrides"][0]["why"])

    def test_bad_advice_metadata_does_not_count(self):
        p=plan("advertisement")
        p.update(evidence=[{"rule":"action","segment":"missing","why":"Unknown."}],
                 overrides=[{"rule":"action","why":" "},{"rule":"false-rule","why":"Unknown."}])
        r=review(p); self.assertTrue(r["ok"])
        self.assertEqual(len(r["notes"]),3)
        self.assertTrue(all(x["status"]=="unreviewed" for x in r["advice"]))

    def test_invalid_timing_and_duplicate(self):
        p=plan("voice")
        p["segments"].extend([p["segments"][0],{"id":"y","start":24,"end":49,"purpose":"Beyond export."}])
        self.assertEqual(len(review(p)["errors"]),2)
        for rate in (True,0,241,24.0,"0/1","24000/0","1/240",[],{}):
            q=copy.deepcopy(p); q["fps"]=rate
            self.assertFalse(review(q)["ok"])

    def test_no_forged_embedded_approval_or_creative_override(self):
        p=film();p["approval"]=approval(p)
        p["overrides"]=[{"rule":"viewpoint","why":"Special treatment."}]
        self.assertFalse(review(p)["ok"])

    def test_film_approved_and_stale(self):
        p=film(); r=approval(p)
        self.assertTrue(review(p,r)["ok"])
        cases=[("project_id","other"),("revision","8"),("preview","different"),("decision","Changed direction")]
        for key,v in cases:
            q=copy.deepcopy(p); container=q if key=="project_id" else q["tone"]; container[key]=v
            with self.subTest(key=key):self.assertFalse(review(q,r)["ok"])
        self.assertFalse(review(p,dict(r,approved=1))["ok"])

    def test_real_cli_positive_and_negative(self):
        p=film(); r=approval(p)
        script=Path(__file__).with_name("profiles.py")
        with tempfile.TemporaryDirectory() as d:
            pfile=Path(d)/"plan.json"; afile=Path(d)/"approval.json"
            pfile.write_text(json.dumps(p),encoding="utf-8-sig"); afile.write_text(json.dumps(r),encoding="utf8")
            result=subprocess.run([sys.executable,str(script),"review",str(pfile)],capture_output=True)
            self.assertEqual(result.returncode,2); self.assertFalse(json.loads(result.stdout)["ok"])
            result=subprocess.run([sys.executable,str(script),"review",str(pfile),"--trusted-approval",str(afile)],capture_output=True)
            self.assertEqual(result.returncode,0); self.assertTrue(json.loads(result.stdout)["ok"])
            result=subprocess.run([sys.executable,str(script),"tone-digest",str(pfile)],capture_output=True)
            self.assertEqual(json.loads(result.stdout)["tone_sha256"],r["tone_sha256"])

if __name__=="__main__":
    unittest.main(verbosity=2)

