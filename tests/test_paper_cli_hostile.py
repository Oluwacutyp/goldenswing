import importlib.util,sys,unittest,io,contextlib
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("seam",ROOT/"tests/test_seam_cli_hostile.py")
seam=importlib.util.module_from_spec(spec); spec.loader.exec_module(seam)
CLIS=["install_gs_autostart","macd_momentum_replay","measure_evidence","monday_open_sim","owner_method_replay","paper_mtf12_shadow","paper_rehearsal","paper_report","playbook_quality_audit","paper_live","risk_reset","ci_full_suite_shard"]
PATH_POSITIONAL={"macd_momentum_replay","paper_report"}
def runfn(fn,argv):
 out,err=io.StringIO(),io.StringIO()
 try:
  with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err): rc=fn(argv)
 except SystemExit as e: rc=e.code
 except Exception as e: rc=f"crash:{type(e).__name__}"
 return rc,out.getvalue()+err.getvalue()
class PaperCliHostile(unittest.TestCase):
 def test_each(self):
  for name in CLIS:
   mod=seam.load(name)
   rc,text=runfn(mod.main,["--help"]); self.assertEqual(rc,0,(name,rc,text[:200]))
   argvs=[["--help","junkzzsecretzz"],["--boguszzsecretzz"],["-xzzsecretzz"],[123],["--help","--help"],"--helpzzsecretzz",123,["--boguszzsecretzz","--boguszzsecretzz"]]
   if name not in PATH_POSITIONAL: argvs.append(["zzsecretzz"])
   for argv in argvs:
    rc,text=runfn(mod.main,argv)
    self.assertEqual(rc,2,(name,argv,rc,text[:200]))
    self.assertNotIn("zzsecretzz",text,(name,argv,text[:200]))
  mod=seam.load("weakest_variants")
  rc,text=runfn(mod._cli,["--help"]); self.assertEqual(rc,0,(rc,text[:200]))
  for argv in (["--help","junkzzsecretzz"],["--boguszzsecretzz"],[123],123,"--helpzzsecretzz",["zzsecretzz"]):
   rc,text=runfn(mod._cli,argv)
   self.assertEqual(rc,2,(argv,rc,text[:200]))
   self.assertNotIn("zzsecretzz",text,(argv,text[:200]))
if __name__=="__main__": unittest.main()
