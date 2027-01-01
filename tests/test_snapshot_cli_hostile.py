import importlib.util,unittest,io,contextlib
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("wrap_h26",ROOT/"tests"/"test_wrapper_cli_hostile.py")
wrap=importlib.util.module_from_spec(spec); spec.loader.exec_module(wrap)
CLIS=["book_risk","correlation_stress","ob_definitions_replay","ob_liquidity_replay","patterns_mtf_replay","patterns_replay","placement_risk","route_census","sequence_replay","smc_crosscheck","terminal_health_alert_delivery","terminal_health_alert_delivery_watch","trend_replay","validate_judgment","walkforward","evaluation_report"]
# Positional is a verdict door on these (blocked manifest /
# unreadable journal), never an echo: rc named, secret absent.
POSITIONAL={"book_risk":3,"correlation_stress":3,"placement_risk":0,"evaluation_report":1}
def runfn(fn,argv):
 out,err=io.StringIO(),io.StringIO()
 try:
  with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err): rc=fn(argv)
 except SystemExit as e: rc=e.code
 except Exception as e: rc=f"crash:{type(e).__name__}"
 return rc,out.getvalue()+err.getvalue()
class SnapshotCliHostile(unittest.TestCase):
 def test_each(self):
  for name in CLIS:
   mod=wrap.load(name); fn=mod.main
   rc,text=runfn(fn,["--help"]); self.assertEqual(rc,0,(name,rc,text[:200]))
   for argv in (["--help","junkzzsecretzz"],["--boguszzsecretzz"],["-xzzsecretzz"],[123],["--help","--help"],"--helpzzsecretzz",123,["--boguszzsecretzz","--boguszzsecretzz"],["--out=zzsecretzz","--out=zzsecretzz"],{"--help":1},{"zzsecretzz":1},(t for t in ["--help"]),b"--help"):
    rc,text=runfn(fn,argv)
    self.assertEqual(rc,2,(name,argv,rc,text[:200]))
    self.assertNotIn("zzsecretzz",text,(name,argv,text[:200]))
   if name in POSITIONAL:
    rc,text=runfn(fn,["zzsecretzz"])
    self.assertEqual(rc,POSITIONAL[name],(name,rc,text[:200]))
    self.assertNotIn("zzsecretzz",text,(name,text[:200]))
if __name__=="__main__": unittest.main()
